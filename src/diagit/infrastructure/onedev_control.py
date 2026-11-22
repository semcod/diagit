"""Adapter to the existing OneDev Agent Doctor/Repair/Validator entry point."""

from __future__ import annotations

import base64
import json
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Protocol, cast
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
DEFAULT_ONEDEV_TIMEOUT = 120
DEFAULT_MAX_STATUS_BYTES = 16 * 1024 * 1024


def resolve_onedev_password_file(
    explicit: Path | None = None,
    *,
    home: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Resolve the OneDev password file from explicit flag, env var, XDG/system paths, or legacy default."""
    if explicit is not None:
        return explicit
    environ = env if env is not None else os.environ
    env_path = (environ.get("ONEDEV_AGENT_PASSWORD_FILE") or "").strip()
    if env_path:
        return Path(env_path).expanduser()
    home_dir = Path(home).expanduser() if home is not None else Path.home()
    candidates = (
        home_dir / ".config" / "onedev-agent" / "admin-password",
        home_dir / ".config" / "onedev-agent" / "onedev-admin-password",
        Path("/etc/onedev-agent/admin-password"),
        Path("secrets/onedev-admin-password"),
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


class OneDevControlError(RuntimeError):
    pass


class OneDevControlProvider(Protocol):
    def submit_repair(
        self,
        repository_id: str,
        task_id: str,
        instruction: str,
        process_envelope: dict[str, object],
        plan_digest: str,
        grant_id: str,
        approved_by: str,
        governance_bindings: dict[str, str],
        authority_grant: dict[str, object],
    ) -> str: ...

    def status(self) -> dict[str, object]: ...


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(
        self, req: object, fp: object, code: int, msg: str, headers: object, newurl: str
    ) -> None:
        return None


class OneDevControlClient:
    def __init__(
        self,
        url: str,
        username: str,
        password_file: Path,
        *,
        timeout: int | None = None,
        max_status_bytes: int | None = None,
    ) -> None:
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or parsed.username or parsed.password or parsed.query:
            raise OneDevControlError("OneDev Agent URL is invalid")
        self.url = url.rstrip("/")
        self.username = username
        self.password_file = password_file
        if timeout is None:
            env_timeout = os.environ.get("DIAGIT_ONEDEV_TIMEOUT")
            timeout = int(env_timeout) if env_timeout and env_timeout.isdigit() else DEFAULT_ONEDEV_TIMEOUT
        if timeout <= 0:
            raise OneDevControlError("OneDev Agent timeout must be positive")
        self.timeout = timeout
        if max_status_bytes is None:
            env_bytes = os.environ.get("DIAGIT_ONEDEV_MAX_BYTES")
            max_status_bytes = int(env_bytes) if env_bytes and env_bytes.isdigit() else DEFAULT_MAX_STATUS_BYTES
        if max_status_bytes <= 0:
            raise OneDevControlError("OneDev Agent max_status_bytes must be positive")
        self.max_status_bytes = max_status_bytes

    def _password(self) -> str:
        try:
            pw = self.password_file.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise OneDevControlError(f"cannot read OneDev password file: {exc}") from exc
        if not pw:
            raise OneDevControlError("OneDev password file is empty")
        return pw

    def _authorize(self, request: Request) -> None:
        auth_header = base64.b64encode(f"{self.username}:{self._password()}".encode()).decode()
        request.add_header("Authorization", f"Basic {auth_header}")

    def status(self) -> dict[str, object]:
        request = Request(f"{self.url}/api/status", method="GET")
        self._authorize(request)
        try:
            with build_opener().open(request, timeout=self.timeout) as response:
                payload = json.loads(response.read(self.max_status_bytes))
        except (HTTPError, OSError, json.JSONDecodeError) as exc:
            raise OneDevControlError(f"cannot read OneDev Agent status: {exc}") from exc
        if not isinstance(payload, dict):
            raise OneDevControlError("OneDev Agent returned an invalid status payload")
        return payload

    def submit_repair(
        self,
        repository_id: str,
        task_id: str,
        instruction: str,
        process_envelope: dict[str, object],
        plan_digest: str,
        grant_id: str,
        approved_by: str,
        governance_bindings: dict[str, str],
        authority_grant: dict[str, object],
    ) -> str:
        if not _REPOSITORY.fullmatch(repository_id):
            raise OneDevControlError(f"invalid repository identity: {repository_id}")
        payload = urlencode(
            {
                "task_id": task_id,
                "instruction": instruction,
                "process_envelope": json.dumps(
                    process_envelope,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                "plan_digest": plan_digest,
                "grant_id": grant_id,
                "approved_by": approved_by,
                "governance_bindings": json.dumps(
                    governance_bindings,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                "authority_grant": json.dumps(
                    authority_grant,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                f"repository:{repository_id}": "on",
            }
        ).encode()
        request = Request(f"{self.url}/tasks/execute", data=payload, method="POST")
        self._authorize(request)
        request.add_header("Content-Type", "application/x-www-form-urlencoded")
        opener = build_opener(_NoRedirect())
        try:
            response = opener.open(request, timeout=self.timeout)
            location = response.headers.get("Location", "")
        except HTTPError as exc:
            if exc.code != 303:
                raise OneDevControlError(f"OneDev Agent rejected repair submission: HTTP {exc.code}") from exc
            location = exc.headers.get("Location", "")
        query = parse_qs(urlsplit(location).query)
        if query.get("error"):
            raise OneDevControlError(query["error"][0])
        request_id = cast(str, query.get("request_id", [""])[0])
        if not request_id:
            raise OneDevControlError("OneDev Agent did not return a request receipt")
        return request_id
