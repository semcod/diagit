from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from diagit.ask_read import _freshness, _read, _text, run
from diagit.cli import main
from diagit.infrastructure.projection import Projection


def test_read_and_recheck(
    fleet: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pytest.importorskip("apifit.ask")
    state = tmp_path / "state"
    assert main(["--state-dir", str(state), "audit", "--root", str(fleet), "--workers", "1"]) == 0
    capsys.readouterr()
    snapshot = (state / "projection.sqlite3").read_bytes()
    repo = fleet / "example" / "demo"
    monkeypatch.chdir(repo)
    assert run("pokaż to repozytorium", state, as_json=True) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["freshness"] == "same_commit"
    assert data["executed"] and data["data"]["repository_id"] == "example/demo"
    assert data["audit"]["source"] == "diagit.audit_projection"
    assert data["audit"]["head"] == data["local_head"]
    assert data["audit"]["completed_at"]
    assert data["recheck_argv"] == [
        "diagit", "--state-dir", str(state), "audit", "--root", str(fleet),
        "--repository=example/demo", "--workers", "1",
    ]
    subprocess.run(["git", "commit", "--allow-empty", "-m", "next"], check=True, capture_output=True)
    assert run("show repository example/demo", state) == 0
    text = capsys.readouterr().out
    assert "Nieaktualny raport" in text
    assert "Ponów audyt poleceniem" in text
    assert run("show summary", state) == 0
    assert "repozytoria: 1" in capsys.readouterr().out
    assert run("pokaż problemy", state, as_json=True) == 0
    assert isinstance(json.loads(capsys.readouterr().out)["data"], list)
    assert run("show repository unknown/test", state, as_json=True) == 4
    assert json.loads(capsys.readouterr().out)["data"] is None
    assert snapshot == (state / "projection.sqlite3").read_bytes()


def test_no_query_for_preview_or_invalid(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    pytest.importorskip("apifit.ask")
    path = tmp_path / "absent"
    with patch("diagit.ask_read.AuditService", side_effect=AssertionError):
        assert run("show summary", path, preview_only=True) == 0
        assert json.loads(capsys.readouterr().out)["executed"] is False
        assert run("pokaż problemy", path, explain=True) == 0
        text = capsys.readouterr().out
        assert "diagit.query.findings" in text and "pomiń --explain" in text
        assert "wszystkich repozytoriów" in text
        assert run("show summary", path, explain=True, preview_only=True) == 0
        assert "pomiń --explain i --preview" in capsys.readouterr().out
        assert run("COMMAND REBUILD", path) == 2
        assert run("show repository --help", path) == 2
        assert run("show summary", path) == 2
    assert not path.exists()


def test_d1_restricted_choices(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pytest.importorskip("apifit.ask")
    request = Mock(return_value="findings")
    monkeypatch.setattr("diagit.ask_read._decision_request", request)
    assert run("co jest do poprawy?", tmp_path, as_json=True, explain=True) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["argv"] == ["diagit", "query", "findings"]
    assert result["source"] == "d1:2b" and not result["executed"]
    assert "pomiń --explain" in result["explanation"]
    assert run("co jest do poprawy?", tmp_path, preview_only=True) == 2
    assert run("co jest do poprawy?", tmp_path, no_fallback=True) == 2
    assert run("co jest do poprawy w example/demo", tmp_path) == 2
    request.assert_called_once()
    request.return_value = "rebuild"
    assert run("co jest do poprawy?", tmp_path) == 2


def test_cloud_decision_request(monkeypatch: pytest.MonkeyPatch) -> None:
    from io import BytesIO
    from typing import Any

    from diagit.ask_read import _decision_request

    monkeypatch.setenv("OQLLM_API_KEY", "test-key")
    monkeypatch.delenv("OQLLM_URL", raising=False)

    class Opener:
        def open(self, request: Any, timeout: float) -> BytesIO:
            assert request.full_url == "https://api.oqllm.com/v1/decide"
            assert request.headers["Authorization"] == "Bearer test-key"
            body = json.loads(request.data)
            assert body["model"] == "d1:2b" and body["offline"] is True
            assert body["state"] == {"request": "co jest do poprawy"}
            assert body["questions"][0]["id"] == "operation"
            assert set(body["questions"][0]["options"]) == {"summary", "findings", "reject"}
            return BytesIO(b'{"model":"d1:2b","answers":{"operation":"summary"}}')

    monkeypatch.setattr("urllib.request.build_opener", lambda *args, **kwargs: Opener())
    options = {"summary": "overview", "findings": "issues", "reject": "unclear"}
    assert _decision_request("co jest do poprawy", options) == "summary"


def test_stale_lock_evidence_is_separate_from_saved_data(
    fleet: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pytest.importorskip("apifit.ask")
    state = tmp_path / "state"
    repo = fleet / "example" / "demo"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    (repo / "pyproject.toml").write_text('[project]\nname="demo"\nversion="1.2.0"\n')
    lock = repo / "uv.lock"
    root = '[[package]]\nname="demo"\nsource={editable="."}\nversion='
    lock.write_text(root + '"1.0"\n')
    assert main(["--state-dir", str(state), "audit", "--root", str(fleet), "--workers", "1"]) == 0
    capsys.readouterr()
    before = (state / "projection.sqlite3").read_bytes()
    subprocess.run(
        ["git", "commit", "--allow-empty", "-m", "next"], cwd=repo, check=True, capture_output=True
    )
    prompt = "pokaż repozytorium example/demo"
    assert run(prompt, state, as_json=True) == 0
    old = json.loads(capsys.readouterr().out)
    assert not old["local_lock_check"]["matches"]
    lock.write_text(root + '"1.2"\n')
    assert run(prompt, state, as_json=True) == 0
    new = json.loads(capsys.readouterr().out)
    assert new["freshness"] == "stale" and new["data"] == old["data"]
    assert new["local_lock_check"] == {"pyproject": "1.2.0", "uv.lock": "1.2", "matches": True}
    assert run(prompt, state) == 0
    text = capsys.readouterr().out
    assert "wersje zgodne" in text and "historycznym raporcie" in text
    assert "SEVERITY_ERROR PYTHON_UV_LOCK_VERSION_DRIFT" not in text
    lock.rename(tmp_path / "outside")
    lock.symlink_to(tmp_path / "outside")
    assert run(prompt, state, as_json=True) == 0
    assert "local_lock_check" not in json.loads(capsys.readouterr().out)
    lock.unlink()
    lock.write_text("invalid TOML")
    assert run(prompt, state) == 0
    assert "SEVERITY_ERROR PYTHON_UV_LOCK_VERSION_DRIFT" in capsys.readouterr().out
    assert before == (state / "projection.sqlite3").read_bytes()


def test_different_checkout_is_not_local_evidence(fleet: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = fleet / "example" / "demo"
    monkeypatch.chdir(repo)
    with patch("diagit.ask_read._lock_check", side_effect=AssertionError):
        assert _freshness("example/demo", {"path": "/elsewhere/example/demo", "head_sha": "old"}) == {
            "freshness": "unknown"
        }


@pytest.mark.parametrize("count", [0, 100, 101])
def test_findings_page(count: int, tmp_path: Path) -> None:
    db = Projection(tmp_path / "projection.sqlite3")
    with db.connection:
        db.connection.execute(
            "INSERT INTO runs (run_id,root,started_at,completed_at) VALUES ('r','root','a','b')"
        )
        db.connection.executemany(
            "INSERT INTO findings (run_id,repository_id,code,severity,message,fingerprint,evidence_json) "
            "VALUES ('r','example/demo','NO_LICENSE',1,'missing',?,'{}')",
            [(str(i),) for i in range(count)],
        )
    db.close()
    plan = {"dsl": '```diagitdsl\nQUERY FINDINGS CODE "*" SEVERITY "*" LIMIT 100 OFFSET 0\n```'}
    page = _read(plan, tmp_path)
    assert len(page["data"]) == min(count, 100)
    assert page["findings_total"] == count
    assert page["findings_next_offset"] == (100 if count > 100 else None)
    text = _text(page)
    assert f"pokazano {min(count, 100)} z {count}" in text
    assert ("example/demo · " in text) == bool(count)
    assert ("--offset 100" in text) == (count > 100)
