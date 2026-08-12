from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from diagit.api import create_api_server


@contextmanager
def running_api(state_dir: Path, allowed_root: Path) -> Iterator[str]:
    server = create_api_server(state_dir, allowed_root, "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def request_json(url: str, *, payload: object | None = None, content_type: str = "application/json") -> object:
    data = None
    if payload is not None:
        data = payload.encode() if isinstance(payload, str) else json.dumps(payload).encode()
    request = Request(url, data=data, headers={"Content-Type": content_type})
    with urlopen(request, timeout=10) as response:
        return json.loads(response.read())


def test_rest_command_query_and_dsl_share_the_projection(fleet: Path, tmp_path: Path) -> None:
    with running_api(tmp_path / "state", fleet) as base:
        health = request_json(f"{base}/health")
        assert isinstance(health, dict) and health["status"] == "ok"
        result = request_json(
            f"{base}/v1/commands/audit",
            payload={"root": str(fleet), "workers": 1},
        )
        assert isinstance(result, dict) and result["repository_count"] == 1
        summary = request_json(f"{base}/v1/queries/summary")
        assert isinstance(summary, dict) and summary["finding_count"] == 1
        dsl_summary = request_json(
            f"{base}/v1/dsl",
            payload="```diagitdsl\nQUERY SUMMARY\n```",
            content_type="text/plain",
        )
        assert dsl_summary == summary
        grammar = request_json(f"{base}/v1/grammar")
        assert isinstance(grammar, dict) and "QUERY SUMMARY" in grammar["grammar"]


def test_rest_rejects_filesystem_escape_and_non_loopback_bind(fleet: Path, tmp_path: Path) -> None:
    with running_api(tmp_path / "state", fleet) as base:
        with pytest.raises(HTTPError) as failure:
            request_json(f"{base}/v1/commands/audit", payload={"root": "/etc"})
        assert failure.value.code == 400
        error = json.loads(failure.value.read())
        assert error["code"] == "DIAGIT-ROOT-ESCAPE"
    with pytest.raises(ValueError, match="loopback"):
        create_api_server(tmp_path / "state", fleet, "0.0.0.0", 8765)


def test_rest_accepts_explicit_layout_and_rejects_unknown_layout(
    fleet: Path, tmp_path: Path
) -> None:
    with running_api(tmp_path / "state", fleet) as base:
        result = request_json(
            f"{base}/v1/commands/audit",
            payload={"root": str(fleet), "workers": 1, "layout": "fleet"},
        )
        assert isinstance(result, dict) and result["repository_count"] == 1
        with pytest.raises(HTTPError) as failure:
            request_json(
                f"{base}/v1/commands/audit",
                payload={"root": str(fleet), "layout": "ambiguous"},
            )
        assert failure.value.code == 400


def test_rest_reports_event_integrity_failure(fleet: Path, tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "events.pb").write_bytes(b"\x01")
    with running_api(state_dir, fleet) as base:
        with pytest.raises(HTTPError) as failure:
            request_json(f"{base}/v1/commands/rebuild", payload={})
        assert failure.value.code == 500
        error = json.loads(failure.value.read())
        assert error["code"] == "DIAGIT-EVENT-INTEGRITY"
