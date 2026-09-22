from __future__ import annotations

import json
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from diagit.cli import main


def test_audit_cli_default_output(fleet: Path, tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    stream = StringIO()
    with patch("sys.stdout", stream):
        exit_code = main(["--state-dir", str(state_dir), "audit", "--root", str(fleet), "--workers", "1"])
    assert exit_code == 0
    data = json.loads(stream.getvalue())
    assert data["status"] == "complete"
    assert "findings" not in data


def test_audit_cli_with_findings(fleet: Path, tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    stream = StringIO()
    with patch("sys.stdout", stream):
        exit_code = main(["--state-dir", str(state_dir), "audit", "--root", str(fleet), "--workers", "1", "--findings"])
    assert exit_code == 0
    data = json.loads(stream.getvalue())
    assert data["status"] == "complete"
    assert "findings" in data
    assert isinstance(data["findings"], list)


def test_audit_cli_with_severity_filter(fleet: Path, tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    stream = StringIO()
    with patch("sys.stdout", stream):
        exit_code = main([
            "--state-dir", str(state_dir), "audit", "--root", str(fleet),
            "--workers", "1", "--severity", "SEVERITY_ERROR",
        ])
    assert exit_code == 0
    data = json.loads(stream.getvalue())
    assert "findings" in data
    assert all(f.get("severity") == "SEVERITY_ERROR" for f in data["findings"])


def test_audit_cli_fail_on_error_passes_clean_fleet(fleet: Path, tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    stream = StringIO()
    with patch("sys.stdout", stream):
        exit_code = main([
            "--state-dir", str(state_dir), "audit", "--root", str(fleet),
            "--workers", "1", "--fail-on-error",
        ])
    assert exit_code == 0
