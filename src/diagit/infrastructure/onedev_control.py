"""Adapter to the existing OneDev Agent Doctor/Repair/Validator entry point."""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Protocol, cast
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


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
    def __init__(self, url: str, username: str, password_file: Path) -> None:
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or parsed.username or parsed.password or parsed.query:
            raise OneDevControlError("OneDev Agent URL is invalid")
        self.url = url.rstrip("/")
        self.username = username
        self.password_file = password_file

    def _password(self) -> str:
        try:
            password = self.password_file.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise OneDevControlError(f"cannot read OneDev password file: {exc}") from exc
        if not password:
            raise OneDevControlError("OneDev password file is empty")
        return password

    def _authorize(self, request: Request) -> None:
        token = base64.b64encode(f"{self.username}:{self._password()}".encode()).decode()
        request.add_header("Authorization", f"Basic {token}")

    def status(self) -> dict[str, object]:
        request = Request(f"{self.url}/api/status", method="GET")
        self._authorize(request)
        try:
            with build_opener().open(request, timeout=30) as response:
                payload = json.loads(response.read(2 * 1024 * 1024))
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
            response = opener.open(request, timeout=30)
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
