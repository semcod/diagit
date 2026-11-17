"""Window comparison picks the newest baseline with the observation's scope (ticket-081)."""

from __future__ import annotations

from pathlib import Path

from test_window_comparison import _record_run

from diagit.application.service import AuditService
from diagit.domain import finding
from diagit.messages import WindowComparison


def test_narrow_run_after_full_baseline_does_not_hide_scope_matched_baseline(tmp_path: Path) -> None:
    service = AuditService(tmp_path / "state")
    try:
        _record_run(
            service,
            run_id="run-full-baseline",
            root="/fleet",
            started_at="2026-11-17T00:00:00Z",
            completed_at="2026-11-17T00:01:00Z",
            repos={
                "org-a/alpha": [finding("NO_LICENSE", evidence={"repo": "alpha"})],
                "org-a/beta": [finding("DIRTY_WORKTREE", evidence={"repo": "beta"})],
            },
        )
        # A narrow scoped audit finishes later, still before the window.
        _record_run(
            service,
            run_id="run-narrow-late",
            root="/fleet",
            started_at="2026-11-17T01:00:00Z",
            completed_at="2026-11-17T01:00:05Z",
            repos={"org-b/gamma": []},
        )
        _record_run(
            service,
            run_id="run-full-window",
            root="/fleet",
            started_at="2026-11-17T20:00:00Z",
            completed_at="2026-11-17T20:01:00Z",
            repos={
                "org-a/alpha": [finding("NO_LICENSE", evidence={"repo": "alpha"})],
                "org-a/beta": [],
            },
        )
        result = service.query(
            WindowComparison(since="2026-11-17T08:00:00Z", until="2026-11-17T21:00:00Z")
        )
    finally:
        service.close()

    assert isinstance(result, dict)
    assert result["baseline"]["run_id"] == "run-full-baseline"
    assert result["status"] == "comparable"
    assert result["comparison"]["counts"]["persistent"] == 1
    assert result["comparison"]["counts"]["resolved"] == 1
    assert [item["repository_id"] for item in result["comparison"]["resolved"]] == ["org-a/beta"]


def test_without_scope_matched_baseline_newest_baseline_still_reports_scope_change(
    tmp_path: Path,
) -> None:
    service = AuditService(tmp_path / "state")
    try:
        _record_run(
            service,
            run_id="run-narrow",
            root="/fleet",
            started_at="2026-11-17T01:00:00Z",
            completed_at="2026-11-17T01:00:05Z",
            repos={"org-b/gamma": []},
        )
        _record_run(
            service,
            run_id="run-full-window",
            root="/fleet",
            started_at="2026-11-17T20:00:00Z",
            completed_at="2026-11-17T20:01:00Z",
            repos={"org-a/alpha": []},
        )
        result = service.query(
            WindowComparison(since="2026-11-17T08:00:00Z", until="2026-11-17T21:00:00Z")
        )
    finally:
        service.close()

    assert isinstance(result, dict)
    assert result["baseline"]["run_id"] == "run-narrow"
    assert result["status"] == "non_comparable"
    assert result["coverage"]["reason"] == "scope_changed"
