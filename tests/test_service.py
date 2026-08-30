from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from diagit.application.service import AuditService
from diagit.messages import AuditFleet, Findings, FleetSummary, RebuildProjection, RepositoryReport


def test_audit_projects_and_rebuilds(fleet: Path, tmp_path: Path) -> None:
    service = AuditService(tmp_path / "state")
    result = service.execute(AuditFleet(fleet, workers=2))
    assert result["repository_count"] == 1
    assert result["finding_count"] == 1
    summary = service.query(FleetSummary())
    assert isinstance(summary, dict)
    assert summary["status"] == "complete"
    assert summary["repository_count"] == 1
    assert summary["codes"] == {"NO_UPSTREAM": 1}
    findings = service.query(Findings(severity="SEVERITY_INFO"))
    assert isinstance(findings, list)
    assert findings[0]["repository_id"] == "example/demo"
    assert findings[0]["diagnostic_id"] == "DIAGIT-GIT-005"
    assert findings[0]["error_class"] == "configuration"
    assert service.query(Findings(limit=1, offset=1)) == []
    with pytest.raises(ValueError, match="between 1 and 1000"):
        service.query(Findings(limit=1001))
    report = service.query(RepositoryReport("example/demo"))
    assert isinstance(report, dict)
    assert report["repository_id"] == "example/demo"
    rebuilt = service.execute(RebuildProjection())
    assert rebuilt == {"status": "rebuilt", "event_count": 3}
    assert service.query(RepositoryReport("example/demo")) == report
    service.close()


def test_missing_repository_returns_none(tmp_path: Path) -> None:
    service = AuditService(tmp_path / "state")
    assert service.query(RepositoryReport("missing/repo")) is None
    service.close()


def test_audit_filters_repositories(fleet: Path, tmp_path: Path) -> None:
    service = AuditService(tmp_path / "state")
    result = service.execute(
        AuditFleet(fleet, workers=1, organizations=("example",), repositories=("example/nope*",))
    )
    assert result["repository_count"] == 0
    service.close()


def test_audit_accepts_organization_root_and_bare_repository_selector(
    fleet: Path, tmp_path: Path
) -> None:
    service = AuditService(tmp_path / "state")
    result = service.execute(
        AuditFleet(fleet / "example", workers=1, repositories=("demo",))
    )
    assert result["repository_count"] == 1
    report = service.query(RepositoryReport("example/demo"))
    assert isinstance(report, dict)
    assert report["path"] == str(fleet / "example" / "demo")
    service.close()


def test_audit_reports_shared_stash_once_across_linked_worktrees(
    fleet: Path, tmp_path: Path
) -> None:
    repository = fleet / "example" / "demo"
    linked = fleet / "example" / "demo-linked"
    subprocess.run(
        ("git", "-C", str(repository), "worktree", "add", "-b", "linked", str(linked)),
        check=True,
        capture_output=True,
        text=True,
    )
    (repository / "saved.txt").write_text("saved\n", encoding="utf-8")
    subprocess.run(
        ("git", "-C", str(repository), "stash", "push", "-u", "-m", "saved"),
        check=True,
        capture_output=True,
        text=True,
    )

    service = AuditService(tmp_path / "state")
    service.execute(AuditFleet(fleet, workers=2))
    findings = service.query(Findings(code="STASHED_CHANGES"))
    assert isinstance(findings, list)
    assert len(findings) == 1
    assert findings[0]["repository_id"] == "example/demo"
    assert findings[0]["diagnostic_id"] == "DIAGIT-GIT-008"
    assert findings[0]["evidence"] == {"audited_worktrees": "2", "count": "1"}
    assert service.query(Findings(code="DUPLICATE_REMOTE_CHECKOUT")) == []
    assert service.query(Findings(code="REMOTE_PATH_MISMATCH")) == []
    service.close()


def test_audit_reports_duplicate_origin_and_path_mismatch(
    fleet: Path, tmp_path: Path
) -> None:
    duplicate = fleet / "second" / "copy"
    duplicate.mkdir(parents=True)
    subprocess.run(
        ("git", "-C", str(duplicate), "init", "-b", "main"),
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        (
            "git",
            "-C",
            str(duplicate),
            "remote",
            "add",
            "origin",
            "https://secret@example.invalid/example/demo.git",
        ),
        check=True,
    )

    service = AuditService(tmp_path / "state")
    result = service.execute(AuditFleet(fleet, workers=2, layout="fleet"))
    assert result["repository_count"] == 2

    duplicates = service.query(Findings(code="DUPLICATE_REMOTE_CHECKOUT"))
    assert isinstance(duplicates, list)
    assert {item["repository_id"] for item in duplicates} == {
        "example/demo",
        "second/copy",
    }
    assert {item["diagnostic_id"] for item in duplicates} == {"DIAGIT-GIT-010"}
    mismatch = service.query(Findings(code="REMOTE_PATH_MISMATCH"))
    assert isinstance(mismatch, list)
    assert len(mismatch) == 1
    assert mismatch[0]["repository_id"] == "second/copy"
    assert mismatch[0]["evidence"]["remote_repository"] == "example/demo"
    service.close()


def test_audit_reports_selected_unreadable_repository_candidate(
    fleet: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    selected = fleet / "example" / "locked"
    selected.mkdir()
    original_exists = Path.exists

    def guarded_exists(path: Path) -> bool:
        if path == selected / ".git":
            raise PermissionError("marker is unreadable")
        return original_exists(path)

    monkeypatch.setattr(Path, "exists", guarded_exists)
    service = AuditService(tmp_path / "state")
    result = service.execute(
        AuditFleet(
            fleet,
            workers=1,
            repositories=("locked",),
            layout="fleet",
        )
    )
    assert result["repository_count"] == 1
    report = service.query(RepositoryReport("example/locked"))
    assert isinstance(report, dict)
    assert [item["code"] for item in report["findings"]] == ["PROBE_FAILED"]
    service.close()
