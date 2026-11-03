from __future__ import annotations

from pathlib import Path
from typing import Any, Self, cast

import pytest

from diagit.control_dsl import process_envelope_dict, repair_plan
from diagit.infrastructure.onedev_control import OneDevControlClient, OneDevControlError


class Response:
    def __init__(self, data: bytes = b'{"status": "ok"}') -> None:
        self.headers = {"Location": "/?request_id=web-20260808-test&count=1"}
        self.data = data

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        pass

    def read(self, n: int = -1) -> bytes:
        if n < 0 or n >= len(self.data):
            return self.data
        return self.data[:n]


class Opener:
    def __init__(self, response: Response | None = None) -> None:
        self.request: Any = None
        self.last_timeout: int | None = None
        self.response = response or Response()

    def open(self, request: Any, timeout: int) -> Response:
        self.request = request
        self.last_timeout = timeout
        return self.response


def test_onedev_handoff_uses_form_data_and_file_backed_password(tmp_path: Path, monkeypatch: Any) -> None:
    password = tmp_path / "password"
    password.write_text("secret\n", encoding="utf-8")
    opener = Opener()
    monkeypatch.setattr("diagit.infrastructure.onedev_control.build_opener", lambda *_: opener)
    client = OneDevControlClient("http://127.0.0.1:6612", "operator", password)
    assert client.timeout == 120
    assert client.max_status_bytes == 16 * 1024 * 1024
    plan = repair_plan(repository_id="subactor/core", task_id="repair-code", instruction="Repair invariant")
    request_id = client.submit_repair(
        "subactor/core",
        "repair-code",
        "Repair invariant",
        process_envelope_dict(plan),
        plan.digest,
        "grant-1",
        "human:founder",
        {"operation_id": "repository:repair"},
        {
            "schema": "diagit.authority-grant/v1",
            "grant_id": "grant-1",
            "approved_by": "human:founder",
            "organization": "subactor",
            "plan_digest": plan.digest,
            "expires_at": "2026-08-21T00:00:00+00:00",
            "actions": ["CONTROL_ACTION_SUBMIT_REPAIR"],
        },
    )
    assert request_id == "web-20260808-test"
    assert opener.last_timeout == 120
    assert opener.request.full_url == "http://127.0.0.1:6612/tasks/execute"
    assert b"repository%3Asubactor%2Fcore=on" in opener.request.data
    assert b"Repair+invariant" in opener.request.data
    assert b"process_envelope=" in opener.request.data
    assert b"governance_bindings=" in opener.request.data
    assert b"authority_grant=" in opener.request.data
    assert plan.digest.encode() in opener.request.data


def test_onedev_status_reads_large_payload(tmp_path: Path, monkeypatch: Any) -> None:
    password = tmp_path / "password"
    password.write_text("secret\n", encoding="utf-8")
    # Payload larger than 2 MiB (e.g. 2.5 MiB)
    padding = "a" * (2500 * 1024)
    raw = f'{{"status": "ready", "padding": "{padding}"}}'.encode()
    assert len(raw) > 2 * 1024 * 1024
    opener = Opener(Response(data=raw))
    monkeypatch.setattr("diagit.infrastructure.onedev_control.build_opener", lambda *_: opener)
    client = OneDevControlClient("http://127.0.0.1:6612", "operator", password)
    status = client.status()
    assert opener.last_timeout == 120
    assert status.get("status") == "ready"
    assert len(cast(str, status.get("padding"))) == len(padding)


def test_onedev_timeout_and_bytes_override(tmp_path: Path, monkeypatch: Any) -> None:
    password = tmp_path / "password"
    password.write_text("secret\n", encoding="utf-8")
    monkeypatch.setenv("DIAGIT_ONEDEV_TIMEOUT", "60")
    monkeypatch.setenv("DIAGIT_ONEDEV_MAX_BYTES", "33554432")
    client_env = OneDevControlClient("http://127.0.0.1:6612", "operator", password)
    assert client_env.timeout == 60
    assert client_env.max_status_bytes == 33554432

    client_param = OneDevControlClient("http://127.0.0.1:6612", "operator", password, timeout=45, max_status_bytes=8192)
    assert client_param.timeout == 45
    assert client_param.max_status_bytes == 8192


def test_onedev_client_rejects_non_positive_values(tmp_path: Path) -> None:
    password = tmp_path / "password"
    password.write_text("secret\n", encoding="utf-8")
    with pytest.raises(OneDevControlError, match="timeout must be positive"):
        OneDevControlClient("http://127.0.0.1:6612", "operator", password, timeout=0)
    with pytest.raises(OneDevControlError, match="timeout must be positive"):
        OneDevControlClient("http://127.0.0.1:6612", "operator", password, timeout=-5)
    with pytest.raises(OneDevControlError, match="max_status_bytes must be positive"):
        OneDevControlClient("http://127.0.0.1:6612", "operator", password, max_status_bytes=0)
    with pytest.raises(OneDevControlError, match="max_status_bytes must be positive"):
        OneDevControlClient("http://127.0.0.1:6612", "operator", password, max_status_bytes=-1024)

