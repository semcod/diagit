from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from diagit.ask_read import run
from diagit.cli import main

pytest.importorskip("apifit.ask")


def test_read_and_recheck(
    fleet: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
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
    subprocess.run(["git", "commit", "--allow-empty", "-m", "next"], check=True, capture_output=True)
    assert run("show repository example/demo", state) == 0
    assert "Nieaktualny raport" in capsys.readouterr().out
    assert run("show summary", state) == 0
    assert "repozytoria: 1" in capsys.readouterr().out
    assert run("pokaż problemy", state, as_json=True) == 0
    assert isinstance(json.loads(capsys.readouterr().out)["data"], list)
    assert run("show repository unknown/test", state, as_json=True) == 4
    assert json.loads(capsys.readouterr().out)["data"] is None
    assert snapshot == (state / "projection.sqlite3").read_bytes()


def test_no_query_for_preview_or_invalid(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "absent"
    with patch("diagit.ask_read.AuditService", side_effect=AssertionError):
        assert run("show summary", path, preview_only=True) == 0
        assert json.loads(capsys.readouterr().out)["executed"] is False
        assert run("pokaż problemy", path, explain=True) == 0
        assert "diagit.query.findings" in capsys.readouterr().out
        assert run("COMMAND REBUILD", path) == 2
        assert run("show repository --help", path) == 2
        assert run("show summary", path) == 2
    assert not path.exists()


def test_d1_restricted_choices(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    decision = pytest.importorskip("apifit.decision")
    request = Mock(
        return_value={
            "model": "d1:2b",
            "answers": {
                "operation": {
                    "type": "choice",
                    "choice": "findings",
                    "confidence": 1.0,
                    "probabilities": {"findings": 1, "summary": 0, "reject": 0},
                }
            },
        }
    )
    monkeypatch.setattr(decision, "_request", request)
    assert run("co jest do poprawy?", tmp_path, as_json=True, explain=True) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["argv"] == ["diagit", "query", "findings"]
    assert result["source"] == "d1:2b" and not result["executed"]
    assert run("co jest do poprawy?", tmp_path, preview_only=True) == 2
    assert run("co jest do poprawy?", tmp_path, no_fallback=True) == 2
    assert run("co jest do poprawy w example/demo", tmp_path) == 2
    request.assert_called_once()
    request.return_value = {"model": "d1:2b", "choice": "rebuild"}
    assert run("co jest do poprawy?", tmp_path) == 2
