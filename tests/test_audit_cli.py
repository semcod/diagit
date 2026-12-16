from __future__ import annotations

import json
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from diagit.cli import main
from diagit.domain import finding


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
    assert data["findings_returned"] == len(data["findings"]) == data["findings_total"]
    assert data["findings_next_offset"] is None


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


def test_audit_cli_findings_always_present_on_invalid_or_empty_runs_without_leaking_prior_run(
    fleet: Path, tmp_path: Path
) -> None:
    state_dir = tmp_path / "state"
    # Populate a completed run with findings in state_dir first
    first_out = StringIO()
    with patch("sys.stdout", first_out):
        rc1 = main(["--state-dir", str(state_dir), "audit", "--root", str(fleet), "--workers", "1", "--findings"])
    assert rc1 == 0
    first_data = json.loads(first_out.getvalue())
    assert len(first_data["findings"]) >= 1

    # Empty selection with --findings must return findings == [] (not leak prior run)
    empty_out = StringIO()
    with patch("sys.stdout", empty_out):
        rc2 = main([
            "--state-dir", str(state_dir), "audit", "--root", str(fleet),
            "--repository", "nonexistent-*", "--findings",
        ])
    assert rc2 == 0
    empty_data = json.loads(empty_out.getvalue())
    assert empty_data["status"] == "empty_selection"
    assert empty_data["findings"] == []
    assert empty_data["findings_total"] == 0
    assert empty_data["findings_truncated"] is False
    assert empty_data["findings_returned"] == 0
    assert empty_data["findings_next_offset"] is None

    # Invalid org-alias with --findings fails closed with code invalid_org_alias and findings == []
    bad_alias_out = StringIO()
    with patch("sys.stdout", bad_alias_out):
        rc3 = main([
            "--state-dir", str(state_dir), "audit", "--root", str(fleet),
            "--org-alias", "invalid-spec", "--findings",
        ])
    assert rc3 == 1
    bad_data = json.loads(bad_alias_out.getvalue())
    assert bad_data["status"] == "failed"
    assert bad_data["code"] == "invalid_org_alias"
    assert bad_data["findings"] == []
    assert bad_data["findings_total"] == bad_data["findings_returned"] == 0
    assert bad_data["findings_next_offset"] is None


def test_truncated_findings_report_continuation(fleet: Path, tmp_path: Path) -> None:
    state_args = ["--state-dir", str(tmp_path / "state")]
    findings = [
        finding("PACKAGE_NOT_PUBLISHED", evidence={"package": f"package-{index}"})
        for index in range(1005)
    ]
    audit_output = StringIO()
    with (
        patch("diagit.infrastructure.git_probe.derive_release_findings", return_value=findings),
        patch("sys.stdout", audit_output),
    ):
        assert main([*state_args, "audit", "--root", str(fleet), "--workers", "1", "--findings"]) == 0
    audit = json.loads(audit_output.getvalue())
    assert audit["findings_returned"] == len(audit["findings"]) == 1000
    assert audit["findings_truncated"] is True
    assert audit["findings_next_offset"] == audit["findings_returned"]

    next_page = StringIO()
    with patch("sys.stdout", next_page):
        assert main([*state_args, "query", "findings", "--offset", str(audit["findings_next_offset"])]) == 0
    remaining = json.loads(next_page.getvalue())
    assert remaining
    assert len(remaining) + audit["findings_returned"] == audit["findings_total"]


def test_ask_routes_query_and_options(tmp_path: Path) -> None:
    state = tmp_path / "absent"
    prompt = "pokaż repozytorium semcod/diagit"
    with patch("diagit.ask_read.run", return_value=0) as read:
        assert main(["--state-dir", str(state), "ask", prompt]) == 0
        read.assert_called_once_with(
            prompt, state, preview_only=False, explain=False, as_json=False, no_fallback=False
        )
        assert main(
            ["--state-dir", str(state), "ask", "--preview", prompt, "--json", "--explain", "--no-fallback"]
        ) == 0
        read.assert_called_with(
            prompt, state, preview_only=True, explain=True, as_json=True, no_fallback=True
        )
    assert not state.exists()


def test_ask_preserves_refusal(tmp_path: Path) -> None:
    state = tmp_path / "absent"
    with patch("diagit.ask_read.AuditService", side_effect=AssertionError):
        assert main(["--state-dir", str(state), "ask", "COMMAND REBUILD"]) == 2
    assert not state.exists()
