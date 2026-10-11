"""Tests for fleet worktree reconciliation and ticket publishing."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from diagit.cli import main
from diagit.infrastructure.fleet_reconciler import FleetReconciler


def _init_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main", str(path)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(path), "config", "user.email", "test@test.local"], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.name", "Test Runner"], check=True)
    (path / "README.md").write_text("# Test Repo\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(path), "add", "."], check=True)
    subprocess.run(["git", "-C", str(path), "commit", "-m", "chore: initial commit"], check=True)


def test_fleet_reconciler_prune_stale_worktree(tmp_path: Path) -> None:
    root = tmp_path / "fleet"
    org = root / "testorg"
    repo = org / "repo1"
    _init_repo(repo)

    # Add a worktree and remove its directory to make it stale
    wt_dir = tmp_path / "wt1"
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-b", "ticket/001-feat", str(wt_dir)], check=True)
    subprocess.run(["rm", "-rf", str(wt_dir)], check=True)

    reconciler = FleetReconciler(root, dry_run=False, publish=False)
    results = reconciler.reconcile_fleet()
    assert len(results) == 1
    assert len(results[0].pruned_worktrees) >= 1

    summary = reconciler.to_dict(results)
    assert summary["total_pruned_registrations"] >= 1
    assert summary["repositories_scanned"] == 1


def test_fleet_reconciler_remove_clean_merged_worktree(tmp_path: Path) -> None:
    root = tmp_path / "fleet"
    org = root / "testorg"
    repo = org / "repo1"
    _init_repo(repo)

    wt_dir = tmp_path / "wt2"
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-b", "ticket/002-merged", str(wt_dir)], check=True)

    # Add commit in worktree
    (wt_dir / "file.txt").write_text("hello", encoding="utf-8")
    subprocess.run(["git", "-C", str(wt_dir), "add", "."], check=True)
    subprocess.run(["git", "-C", str(wt_dir), "commit", "-m", "feat: done"], check=True)

    # Fast-forward main to include that commit
    head = subprocess.run(["git", "-C", str(wt_dir), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    subprocess.run(["git", "-C", str(repo), "merge", head], check=True)

    # Now worktree is clean and merged into main
    reconciler = FleetReconciler(root, dry_run=False, publish=False)
    results = reconciler.reconcile_fleet()
    assert len(results) == 1
    summary = reconciler.to_dict(results)
    actions = summary["actions_executed"]
    assert any(a["action"] == "removed_merged_worktree" for a in actions)
    assert not wt_dir.exists()


def test_fleet_cli_reconcile_command(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "fleet"
    org = root / "testorg"
    repo = org / "repo1"
    _init_repo(repo)

    exit_code = main(["fleet", "reconcile-worktrees", "--root", str(root), "--dry-run"])
    assert exit_code == 0
    captured = capsys.readouterr().out
    assert '"repositories_scanned": 1' in captured
    assert '"dry_run": true' in captured
