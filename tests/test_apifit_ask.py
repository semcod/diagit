"""Verify inert CLI and native DSL parity without touching a repository."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from diagit import ask, cli
from diagit.dsl import parse_dsl
from diagit.messages import Findings, FleetSummary, RepositoryReport


def test_optional_dependency(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setitem(sys.modules, "apifit.ask", None)
    assert ask.main(["show summary"]) == 2
    assert "optional ApiFit" in capsys.readouterr().err
    assert cli.main(["grammar"]) == 0


@pytest.mark.parametrize(
    ("prompt", "args", "message"),
    [
        ("pokaż podsumowanie", ["summary"], FleetSummary()),
        ("Show summary?", ["summary"], FleetSummary()),
        ("pokaz problemy", ["findings"], Findings()),
        ("show findings", ["findings"], Findings()),
        ("pokaż repozytorium Org/Repo-1", ["repo", "Org/Repo-1"], RepositoryReport("Org/Repo-1")),
        ("show repository Org/Repo-1?", ["repo", "Org/Repo-1"], RepositoryReport("Org/Repo-1")),
    ],
)
def test_queries(
    prompt: str,
    args: list[str],
    message: object,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("apifit.ask")
    monkeypatch.setattr(cli, "AuditService", Mock(side_effect=AssertionError))
    state = tmp_path / "absent"
    monkeypatch.setenv("DIAGIT_STATE_DIR", str(state))
    assert ask.main([prompt]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["argv"] == ["diagit", "query", *args]
    assert data["operation"] == f"diagit.query.{args[0]}"
    assert data["executed"] is False
    assert not state.exists()

    # Feed the inert CLI arguments through the real dispatch with a fake reader.
    reader = Mock()
    reader.query.return_value = {}
    parsed = cli._parser().parse_args(data["argv"][1:])
    cli._dispatch(reader, parsed)
    reader.query.assert_called_once_with(message)
    assert parse_dsl(data["dsl"]) == message


@pytest.mark.parametrize(
    "prompt",
    [
        "COMMAND REBUILD",
        "show repository --help",
        "show repository missing",
        "show repository A/B extra",
        "show summary; rm",
        "usuń repozytorium A/B",
        "show repository A/B/C",
    ],
)
def test_invalid(prompt: str, capsys: pytest.CaptureFixture[str]) -> None:
    pytest.importorskip("apifit.ask")
    assert ask.main([prompt]) == 2
    assert not capsys.readouterr().out


def test_inconsistent_preview(monkeypatch: pytest.MonkeyPatch) -> None:
    api = Mock()
    api.ask.return_value = {
        "schema": "apifit/ask/v1",
        "operation": "diagit.query.summary",
        "executed": False,
        "argv": ["diagit", "rebuild"],
    }
    monkeypatch.setitem(sys.modules, "apifit.ask", api)
    assert ask.main(["show summary"]) == 2
