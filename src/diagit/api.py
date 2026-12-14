"""Loopback-only REST adapter for Diagit's CQRS command and query messages."""

from __future__ import annotations

import ipaddress
import json
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qs, unquote, urlsplit

from diagit import __version__
from diagit.application.service import AuditService
from diagit.dsl import DslError, dispatch_dsl, grammar_text, parse_dsl, restrict_audit_root
from diagit.infrastructure.event_store import CorruptEventStore
from diagit.messages import (
    AuditFleet,
    Findings,
    FleetSummary,
    RebuildProjection,
    RepositoryReport,
    WindowComparison,
)

_MAX_BODY_BYTES = 65_536


class ApiError(ValueError):
    def __init__(self, status: HTTPStatus, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail


class DiagitApiServer(ThreadingHTTPServer):
    state_dir: Path
    allowed_root: Path
    command_lock: threading.Lock


def _string_tuple(payload: dict[str, Any], name: str) -> tuple[str, ...]:
    value = payload.get(name, [])
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ApiError(
            HTTPStatus.BAD_REQUEST,
            "DIAGIT-REQUEST-INVALID",
            f"{name} must be a string array",
        )
    return tuple(value)


class DiagitApiHandler(BaseHTTPRequestHandler):
    server: DiagitApiServer

    def log_message(self, format: str, *args: object) -> None:
        return

    def _json(self, status: HTTPStatus, payload: object) -> None:
        body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> bytes:
        raw_length = self.headers.get("Content-Length", "")
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise ApiError(
                HTTPStatus.BAD_REQUEST,
                "DIAGIT-REQUEST-INVALID",
                "invalid Content-Length",
            ) from exc
        if not 0 < length <= _MAX_BODY_BYTES:
            raise ApiError(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                "DIAGIT-REQUEST-INVALID",
                "request body is empty or too large",
            )
        return self.rfile.read(length)

    def _service_query(
        self, message: FleetSummary | Findings | RepositoryReport | WindowComparison
    ) -> object:
        service = AuditService(
            self.server.state_dir, read_only=isinstance(message, WindowComparison)
        )
        try:
            result = service.query(message)
        finally:
            service.close()
        if result is None:
            raise ApiError(
                HTTPStatus.NOT_FOUND,
                "DIAGIT-NOT-FOUND",
                "projection record was not found",
            )
        return result

    def _service_command(self, message: AuditFleet | RebuildProjection) -> object:
        with self.server.command_lock:
            service = AuditService(self.server.state_dir)
            try:
                return service.execute(message)
            finally:
                service.close()

    def do_GET(self) -> None:
        try:
            parsed = urlsplit(self.path)
            query = parse_qs(parsed.query, strict_parsing=True)
            if parsed.path == "/health" and not query:
                self._json(HTTPStatus.OK, {"schema": "diagit.health/v1", "status": "ok", "version": __version__})
                return
            if parsed.path == "/v1/grammar" and not query:
                self._json(
                    HTTPStatus.OK,
                    {"schema": "diagit.grammar/v1", "format": "gbnf", "grammar": grammar_text()},
                )
                return
            if parsed.path == "/v1/queries/summary" and not query:
                self._json(HTTPStatus.OK, self._service_query(FleetSummary()))
                return
            if parsed.path == "/v1/queries/findings":
                if set(query) - {"code", "severity", "limit", "offset"}:
                    raise ApiError(
                        HTTPStatus.BAD_REQUEST,
                        "DIAGIT-REQUEST-INVALID",
                        "unsupported findings parameter",
                    )
                message = Findings(
                    code=query.get("code", [None])[0],
                    severity=query.get("severity", [None])[0],
                    limit=int(query.get("limit", ["100"])[0]),
                    offset=int(query.get("offset", ["0"])[0]),
                )
                self._json(HTTPStatus.OK, self._service_query(message))
                return
            if parsed.path == "/v1/queries/window":
                if set(query) - {"since", "until", "repository", "root"}:
                    raise ApiError(
                        HTTPStatus.BAD_REQUEST,
                        "DIAGIT-REQUEST-INVALID",
                        "unsupported window parameter",
                    )
                since_values = query.get("since")
                until_values = query.get("until")
                root_values = query.get("root")
                if not since_values or not until_values or len(since_values) != 1 or len(until_values) != 1:
                    raise ApiError(
                        HTTPStatus.BAD_REQUEST,
                        "DIAGIT-REQUEST-INVALID",
                        "window query requires single since and until parameters",
                    )
                if root_values is not None and len(root_values) != 1:
                    raise ApiError(
                        HTTPStatus.BAD_REQUEST,
                        "DIAGIT-REQUEST-INVALID",
                        "window root parameter must be specified at most once",
                    )
                window_query = WindowComparison(
                    since=since_values[0],
                    until=until_values[0],
                    repositories=tuple(query.get("repository") or ()),
                    root=root_values[0] if root_values else None,
                )
                self._json(HTTPStatus.OK, self._service_query(window_query))
                return
            prefix = "/v1/queries/repositories/"
            if parsed.path.startswith(prefix) and not query:
                repository_id = unquote(parsed.path.removeprefix(prefix))
                if repository_id.count("/") != 1:
                    raise ApiError(
                        HTTPStatus.BAD_REQUEST,
                        "DIAGIT-REQUEST-INVALID",
                        "repository must be owner/name",
                    )
                self._json(HTTPStatus.OK, self._service_query(RepositoryReport(repository_id)))
                return
            raise ApiError(HTTPStatus.NOT_FOUND, "DIAGIT-NOT-FOUND", "endpoint was not found")
        except ApiError as exc:
            self._json(exc.status, {"schema": "diagit.error/v1", "code": exc.code, "detail": exc.detail})
        except DslError as exc:
            self._json(
                HTTPStatus.BAD_REQUEST,
                {"schema": "diagit.error/v1", "code": exc.code, "detail": str(exc)},
            )
        except (UnicodeError, ValueError) as exc:
            self._json(
                HTTPStatus.BAD_REQUEST,
                {
                    "schema": "diagit.error/v1",
                    "code": "DIAGIT-REQUEST-INVALID",
                    "detail": str(exc),
                },
            )

    def do_POST(self) -> None:
        try:
            parsed = urlsplit(self.path)
            if parsed.query:
                raise ApiError(
                    HTTPStatus.BAD_REQUEST,
                    "DIAGIT-REQUEST-INVALID",
                    "POST endpoints do not accept query parameters",
                )
            if parsed.path == "/v1/dsl":
                message = restrict_audit_root(parse_dsl(self._body().decode("utf-8")), self.server.allowed_root)
                if isinstance(message, (AuditFleet, RebuildProjection)):
                    result = self._service_command(message)
                else:
                    service = AuditService(self.server.state_dir)
                    try:
                        result = dispatch_dsl(service, message)
                    finally:
                        service.close()
                if result is None:
                    raise ApiError(
                        HTTPStatus.NOT_FOUND,
                        "DIAGIT-NOT-FOUND",
                        "projection record was not found",
                    )
                self._json(HTTPStatus.OK, result)
                return
            try:
                payload = json.loads(self._body())
            except json.JSONDecodeError as exc:
                raise ApiError(
                    HTTPStatus.BAD_REQUEST,
                    "DIAGIT-REQUEST-INVALID",
                    "request body is not valid JSON",
                ) from exc
            if not isinstance(payload, dict):
                raise ApiError(
                    HTTPStatus.BAD_REQUEST,
                    "DIAGIT-REQUEST-INVALID",
                    "request body must be an object",
                )
            if parsed.path == "/v1/commands/rebuild":
                if payload:
                    raise ApiError(
                        HTTPStatus.BAD_REQUEST,
                        "DIAGIT-REQUEST-INVALID",
                        "rebuild body must be empty",
                    )
                self._json(HTTPStatus.OK, self._service_command(RebuildProjection()))
                return
            if parsed.path == "/v1/commands/audit":
                allowed = {
                    "root",
                    "workers",
                    "organizations",
                    "repositories",
                    "excluded_repositories",
                    "check_registries",
                    "layout",
                }
                if set(payload) - allowed:
                    raise ApiError(
                        HTTPStatus.BAD_REQUEST,
                        "DIAGIT-REQUEST-INVALID",
                        "unsupported audit field",
                    )
                workers = payload.get("workers", 8)
                if isinstance(workers, bool) or not isinstance(workers, int) or not 1 <= workers <= 64:
                    raise ApiError(
                        HTTPStatus.BAD_REQUEST,
                        "DIAGIT-REQUEST-INVALID",
                        "workers must be between 1 and 64",
                    )
                check_registries = payload.get("check_registries", False)
                if not isinstance(check_registries, bool):
                    raise ApiError(
                        HTTPStatus.BAD_REQUEST,
                        "DIAGIT-REQUEST-INVALID",
                        "check_registries must be boolean",
                    )
                raw_root = payload.get("root", str(self.server.allowed_root))
                if not isinstance(raw_root, str):
                    raise ApiError(
                        HTTPStatus.BAD_REQUEST,
                        "DIAGIT-REQUEST-INVALID",
                        "root must be a string",
                    )
                layout = payload.get("layout", "auto")
                if layout not in {"auto", "fleet", "organization"}:
                    raise ApiError(
                        HTTPStatus.BAD_REQUEST,
                        "DIAGIT-REQUEST-INVALID",
                        "layout must be auto, fleet, or organization",
                    )
                message = AuditFleet(
                    root=Path(raw_root),
                    workers=workers,
                    organizations=_string_tuple(payload, "organizations"),
                    repositories=_string_tuple(payload, "repositories"),
                    excluded_repositories=_string_tuple(payload, "excluded_repositories"),
                    check_registries=check_registries,
                    layout=cast(str, layout),
                )
                restricted = restrict_audit_root(message, self.server.allowed_root)
                self._json(HTTPStatus.OK, self._service_command(cast(AuditFleet, restricted)))
                return
            raise ApiError(HTTPStatus.NOT_FOUND, "DIAGIT-NOT-FOUND", "endpoint was not found")
        except ApiError as exc:
            self._json(exc.status, {"schema": "diagit.error/v1", "code": exc.code, "detail": exc.detail})
        except DslError as exc:
            self._json(
                HTTPStatus.BAD_REQUEST,
                {"schema": "diagit.error/v1", "code": exc.code, "detail": str(exc)},
            )
        except CorruptEventStore as exc:
            self._json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"schema": "diagit.error/v1", "code": exc.code, "detail": str(exc)},
            )
        except (UnicodeError, ValueError) as exc:
            self._json(
                HTTPStatus.BAD_REQUEST,
                {
                    "schema": "diagit.error/v1",
                    "code": "DIAGIT-REQUEST-INVALID",
                    "detail": str(exc),
                },
            )


def create_api_server(state_dir: Path, allowed_root: Path, bind: str, port: int) -> DiagitApiServer:
    if bind != "localhost":
        try:
            if not ipaddress.ip_address(bind).is_loopback:
                raise ValueError("REST API bind address must be loopback")
        except ValueError as exc:
            raise ValueError("REST API bind address must be a loopback IP or localhost") from exc
    if not 0 <= port <= 65_535:
        raise ValueError("REST API port must be between 0 and 65535")
    server = DiagitApiServer((bind, port), DiagitApiHandler)
    server.state_dir = state_dir.expanduser().resolve()
    server.allowed_root = allowed_root.expanduser().resolve()
    server.command_lock = threading.Lock()
    return server


def serve_api(state_dir: Path, allowed_root: Path, bind: str, port: int) -> None:
    server = create_api_server(state_dir, allowed_root, bind, port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
