from __future__ import annotations

from pathlib import Path
from typing import Any

from diagit.control_dsl import process_envelope_dict, repair_plan
from diagit.infrastructure.onedev_control import OneDevControlClient


class Response:
    def __init__(self) -> None:
        self.headers = {"Location": "/?request_id=web-20260808-test&count=1"}


class Opener:
    def __init__(self) -> None:
        self.request: Any = None

    def open(self, request: Any, timeout: int) -> Response:
        self.request = request
        assert timeout == 30
        return Response()


def test_onedev_handoff_uses_form_data_and_file_backed_password(tmp_path: Path, monkeypatch: Any) -> None:
    password = tmp_path / "password"
    password.write_text("secret\n", encoding="utf-8")
    opener = Opener()
    monkeypatch.setattr("diagit.infrastructure.onedev_control.build_opener", lambda *_: opener)
    client = OneDevControlClient("http://127.0.0.1:6612", "operator", password)
    plan = repair_plan(repository_id="subactor/core", task_id="repair-code", instruction="Repair invariant")
    request_id = client.submit_repair(
        "subactor/core",
        "repair-code",
        "Repair invariant",
        process_envelope_dict(plan),
        plan.digest,
        "grant-1",
        "human:founder",
    )
    assert request_id == "web-20260808-test"
    assert opener.request.full_url == "http://127.0.0.1:6612/tasks/execute"
    assert b"repository%3Asubactor%2Fcore=on" in opener.request.data
    assert b"Repair+invariant" in opener.request.data
    assert b"process_envelope=" in opener.request.data
    assert plan.digest.encode() in opener.request.data
