"""Tests for fleet worktree reconciliation and ticket publishing."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from diagit.cli import main
from diagit.infrastructure.fleet_reconciler import (
    FleetReconciler,
    clean_worktree_runtime_artifacts,
)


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


def test_clean_worktree_runtime_artifacts_removes_koru_log_planfile_drift_and_stale_lock(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo)
    planfile_dir = repo / ".planfile" / "sprints"
    planfile_dir.mkdir(parents=True, exist_ok=True)
    (planfile_dir / "current.yaml.fast.json").write_text('{"v":1}\n', encoding="utf-8")
    ticket_dir = repo / "project" / "ticket-001"
    ticket_dir.mkdir(parents=True, exist_ok=True)
    (ticket_dir / "intent.json").write_text(
        '{"allowedPaths":["src/app.py","project/ticket-001/**"]}\n',
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(repo), "add", "-f", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "chore: setup"], check=True)

    # Pollute worktree with koru.log.md, .planfile drift, and stale allocation lock
    (ticket_dir / "koru.log.md").write_text("# koru log\n", encoding="utf-8")
    (planfile_dir / "current.yaml.fast.json").write_text('{"v":2}\n', encoding="utf-8")
    lock_dir = repo / ".git" / "new-project-ticket-allocation.lock"
    lock_dir.mkdir(parents=True, exist_ok=True)

    cleaned = clean_worktree_runtime_artifacts(repo, lock_max_age_seconds=0.0)
    assert "stale_lock:.git/new-project-ticket-allocation.lock" in cleaned
    assert "koru_log:project/ticket-001/koru.log.md" in cleaned
    assert "planfile_drift:.planfile" in cleaned
    assert not (ticket_dir / "koru.log.md").exists()
    assert not lock_dir.exists()
    assert (planfile_dir / "current.yaml.fast.json").read_text(encoding="utf-8") == '{"v":1}\n'

