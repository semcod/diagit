"""Tests for semcod/diagit#90: onedev password path resolution, worktrees details, and parallel probes."""
from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from diagit.cli import main
from diagit.infrastructure.onedev_control import resolve_onedev_password_file
from diagit.infrastructure.worktree_probe import entries


def test_resolve_onedev_password_file_prefers_xdg_and_env(tmp_path: Path) -> None:
    explicit = tmp_path / "explicit.pw"
    assert resolve_onedev_password_file(explicit) == explicit

    env_pw = tmp_path / "env.pw"
    assert resolve_onedev_password_file(None, env={"ONEDEV_AGENT_PASSWORD_FILE": str(env_pw)}) == env_pw

    xdg_pw = tmp_path / ".config" / "onedev-agent" / "admin-password"
    xdg_pw.parent.mkdir(parents=True)
    xdg_pw.write_text("pw\n", encoding="utf-8")
    assert resolve_onedev_password_file(None, home=tmp_path, env={}) == xdg_pw


def test_diagit_onedev_status_returns_structured_json_when_missing(
    tmp_path: Path, capsys: Any, monkeypatch: Any
) -> None:
    monkeypatch.delenv("ONEDEV_AGENT_PASSWORD_FILE", raising=False)
    missing = tmp_path / "missing-password"
    rc = main(["--state-dir", str(tmp_path / "state"), "onedev", "status", "--onedev-password-file", str(missing)])
    assert rc == 1
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "unconfigured"
    assert out["error_code"] == "ONEDEV_CONTROL_UNAVAILABLE"
    assert str(missing) in out["password_file"]


def test_diagit_worktrees_details_dirty_only_and_parallel_entries(tmp_path: Path, capsys: Any) -> None:
    repo = tmp_path / "org" / "demo"
    repo.mkdir(parents=True)
    subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    (repo / "README.md").write_text("hi\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".worktrees/\n.subactor/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "README.md", ".gitignore"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)

    wt1 = repo / ".worktrees" / "ticket-1--clean"
    wt2 = repo / ".worktrees" / "ticket-2--dirty"
    wt3 = repo / ".worktrees" / "ticket-3--also-clean"
    for idx, wt in enumerate((wt1, wt2, wt3), start=1):
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "-b", f"ticket/{idx}", str(wt), "main"], check=True, capture_output=True)
    (wt2 / "dirty.txt").write_text("wip\n", encoding="utf-8")

    # Verify parallel entries (>2 worktrees) preserves order & dirty flag
    found = entries(repo, "main")
    assert len(found) == 4
    dirty_paths = {e.path for e in found if e.dirty}
    assert dirty_paths == {wt2}

    leases = repo / ".subactor" / "leases"
    leases.mkdir(parents=True)
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    (leases / "ticket-1--clean.json").write_text(json.dumps({"worktreeId": "ticket-1--clean", "phase": "claimed", "expiresAt": past}), encoding="utf-8")
    (leases / "ticket-2--dirty.json").write_text(json.dumps({"worktreeId": "ticket-2--dirty", "phase": "claimed", "expiresAt": future}), encoding="utf-8")

    rc = main([
        "--state-dir", str(tmp_path / "state"),
        "worktrees", "--root", str(tmp_path), "--layout", "fleet", "--details", "--dirty-only",
    ])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["worktree_count"] >= 3
    details = payload["details"]
    assert details["count"] == 1
    assert details["worktrees"][0]["path"] == str(wt2)
    assert details["worktrees"][0]["dirty"] is True
    assert details["worktrees"][0]["lease_freshness"] == "live"
    assert details["lease_freshness"]["expired"] == 1
    assert details["lease_freshness"]["live"] == 1
