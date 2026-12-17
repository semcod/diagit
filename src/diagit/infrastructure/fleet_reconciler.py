"""Fleet worktree reconciliation and automatic ticket publishing.

Provides safe, audited discovery of leftover, merged, or unpushed worktrees across
a local fleet of repositories. Supports pruning stale registrations, pushing ticket branches,
creating GitHub pull requests, and removing cleanly merged worktrees.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from diagit.infrastructure.git_probe import discover_repositories

_GIT_SCOPE_ENV = (
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_CEILING_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_DIR",
    "GIT_DISCOVERY_ACROSS_FILESYSTEM",
    "GIT_INDEX_FILE",
    "GIT_INDEX_VERSION",
    "GIT_NAMESPACE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_PREFIX",
    "GIT_WORK_TREE",
)
_TICKET_DIRECTORY = re.compile(r"^ticket-[0-9]+$")
_TICKET_BRANCH = re.compile(
    r"(?:^|[^0-9a-z])ticket[-_/]?0*(?P<number>[0-9]+)(?:[^0-9]|$)", re.IGNORECASE
)


class FleetReconcilerError(RuntimeError):
    """Failure during fleet reconciliation."""


@dataclass
class WorktreeDetail:
    path: Path
    head: str
    branch: str
    present: bool
    is_main: bool
    is_dirty: bool
    is_merged: bool
    unpushed_commits: int = 0
    active_ticket: str | None = None
    ticket_status: str | None = None
    pr_url: str | None = None
    action_taken: str | None = None
    cleaned_artifacts: list[str] = field(default_factory=list)


@dataclass
class RepositoryReconciliationResult:
    repository_path: Path
    pruned_worktrees: list[str] = field(default_factory=list)
    reconciled_worktrees: list[WorktreeDetail] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _clean_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k not in _GIT_SCOPE_ENV}


def _run_cmd(cmd: list[str], cwd: Path, timeout: float = 60.0) -> tuple[int, str]:
    try:
        res = subprocess.run(
            cmd,
            cwd=str(cwd),
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=_clean_env(),
        )
        return res.returncode, (res.stdout + res.stderr).rstrip("\r\n")
    except (OSError, subprocess.TimeoutExpired) as err:
        return -1, str(err)


def _is_git_ancestor(repo: Path, commit: str, target: str) -> bool:
    code, _ = _run_cmd(["git", "merge-base", "--is-ancestor", commit, target], cwd=repo)
    return code == 0


def _ticket_allows_planfile(worktree_path: Path) -> bool:
    project_dir = worktree_path / "project"
    if not project_dir.is_dir():
        return False
    for intent_path in sorted(project_dir.glob("ticket-*/intent.json")):
        try:
            payload = json.loads(intent_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        allowed = payload.get("allowedPaths")
        if isinstance(allowed, list) and any(
            isinstance(item, str) and item.startswith(".planfile") for item in allowed
        ):
            return True
    return False


def clean_worktree_runtime_artifacts(
    worktree_path: Path, *, lock_max_age_seconds: float = 300.0
) -> list[str]:
    """Remove transient Koru/planfile runtime artifacts and stale ticket locks in a worktree."""
    cleaned: list[str] = []
    if not worktree_path.is_dir():
        return cleaned

    git_dir = worktree_path / ".git"
    if git_dir.is_dir():
        lock_dir = git_dir / "new-project-ticket-allocation.lock"
        if lock_dir.is_dir():
            try:
                age = time.time() - lock_dir.stat().st_mtime
                if age >= lock_max_age_seconds:
                    shutil.rmtree(lock_dir, ignore_errors=True)
                    cleaned.append("stale_lock:.git/new-project-ticket-allocation.lock")
            except OSError:
                pass

    project_dir = worktree_path / "project"
    if project_dir.is_dir():
        for log_file in sorted(project_dir.glob("ticket-*/koru.log.md")):
            if log_file.is_file():
                try:
                    rel = str(log_file.relative_to(worktree_path))
                    log_file.unlink()
                    cleaned.append(f"koru_log:{rel}")
                except OSError:
                    pass

    planfile_dir = worktree_path / ".planfile"
    if planfile_dir.is_dir() and not _ticket_allows_planfile(worktree_path):
        code, status_out = _run_cmd(
            ["git", "status", "--porcelain=v1", "--", ".planfile"],
            cwd=worktree_path,
        )
        if code == 0 and status_out.strip():
            _run_cmd(["git", "checkout", "HEAD", "--", ".planfile"], cwd=worktree_path)
            _run_cmd(["git", "clean", "-fd", "--", ".planfile"], cwd=worktree_path)
            cleaned.append("planfile_drift:.planfile")

    return cleaned


def _parse_ticket_status(worktree_path: Path) -> tuple[str | None, str | None]:
    """Find ticket ID and status in project/ticket-*."""
    project_dir = worktree_path / "project"
    if not project_dir.is_dir():
        return None, None
    try:
        entries = sorted(project_dir.iterdir(), key=lambda p: p.name)
    except OSError:
        return None, None
    for entry in entries:
        if entry.is_dir() and _TICKET_DIRECTORY.fullmatch(entry.name):
            readme = entry / "README.md"
            if readme.is_file():
                try:
                    content = readme.read_text(encoding="utf-8")
                    match = re.search(
                        r"^\s*-\s+\*\*Status\*\*:\s*([A-Za-z0-9_-]+)",
                        content,
                        re.MULTILINE,
                    )
                    status = match.group(1).upper() if match else "UNKNOWN"
                    return entry.name, status
                except OSError:
                    pass
    return None, None


def _reconcile_prune_worktrees(
    self: Any, repo: Path, result: RepositoryReconciliationResult
) -> None:
    prune_cmd = ["git", "worktree", "prune", "--verbose", "--expire", "now"]
    if self.dry_run:
        prune_cmd.append("--dry-run")
    code, prune_out = _run_cmd(prune_cmd, cwd=repo, timeout=60.0)
    if code == 0 and prune_out:
        for line in prune_out.splitlines():
            if "Removing worktrees/" in line or "Removing " in line:
                result.pruned_worktrees.append(line.strip())
    elif code != 0:
        result.errors.append(f"prune failed: {prune_out[:200]}")


def _reconcile_default_ref(repo: Path) -> str | None:
    default_ref = None
    for candidate in ("origin/main", "origin/master", "main", "master"):
        c, _ = _run_cmd(["git", "rev-parse", "--verify", "--quiet", candidate], cwd=repo)
        if c == 0:
            default_ref = candidate
            break
    return default_ref


def _reconcile_parse_worktrees(raw_list: str) -> list[dict[str, Any]]:
    worktrees: list[dict[str, Any]] = []
    cur: dict[str, Any] = {}
    for line in raw_list.splitlines():
        if line.startswith("worktree "):
            if cur:
                worktrees.append(cur)
            cur = {"path": Path(line.removeprefix("worktree ").strip())}
        elif line.startswith("HEAD "):
            cur["head"] = line.removeprefix("HEAD ").strip()
        elif line.startswith("branch "):
            cur["branch"] = line.removeprefix("branch ").removeprefix("refs/heads/").strip()
        elif line.startswith("bare"):
            cur["bare"] = True
        elif line.startswith("detached"):
            cur["detached"] = True
    if cur:
        worktrees.append(cur)
    return worktrees


def _reconcile_worktree_entries(
    default_ref: str | None,
    repo: Path,
    result: RepositoryReconciliationResult,
    self: Any,
    worktrees: list[dict[str, Any]],
) -> None:
    for wt in worktrees:
        wt_path = wt.get("path")
        if not wt_path or not isinstance(wt_path, Path):
            continue
        head = wt.get("head", "")
        branch = wt.get("branch", "")
        present = wt_path.is_dir()
        is_main = branch in {"main", "master"} or wt_path == repo

        cleaned_items: list[str] = []
        if present and not is_main and not self.dry_run:
            cleaned_items = clean_worktree_runtime_artifacts(wt_path)

        # Check dirty
        dirty = False
        if present:
            c, st = _run_cmd(
                ["git", "status", "--porcelain=v1", "--untracked-files=all"],
                cwd=wt_path,
            )
            dirty = bool(c == 0 and st.strip())

        # Check unpushed commits
        unpushed = 0
        if present and branch and not is_main:
            c, out = _run_cmd(
                ["git", "rev-list", "--count", f"@{'{u}'}..HEAD"], cwd=wt_path
            )
            if c == 0 and out.strip().isdigit():
                unpushed = int(out.strip())
            else:
                # upstream might not be configured; compare to default_ref
                if default_ref:
                    c, out = _run_cmd(
                        ["git", "rev-list", "--count", f"{default_ref}..HEAD"],
                        cwd=wt_path,
                    )
                    if c == 0 and out.strip().isdigit():
                        unpushed = int(out.strip())

        # Check if merged into main
        is_merged = False
        if head and default_ref:
            is_merged = _is_git_ancestor(repo, head, default_ref)

        ticket_id, ticket_status = _parse_ticket_status(wt_path) if present else (None, None)

        detail = WorktreeDetail(
            path=wt_path,
            head=head,
            branch=branch,
            present=present,
            is_main=is_main,
            is_dirty=dirty,
            is_merged=is_merged,
            unpushed_commits=unpushed,
            active_ticket=ticket_id,
            ticket_status=ticket_status,
            cleaned_artifacts=cleaned_items,
        )

        # Auto publish or reconcile if safe
        if not is_main and present and not dirty:
            # Case A: Worktree is clean and already merged into default branch
            if is_merged:
                if not self.dry_run:
                    # Safe to remove worktree
                    rem_code, rem_out = _run_cmd(
                        ["git", "worktree", "remove", str(wt_path)], cwd=repo
                    )
                    if rem_code == 0:
                        detail.action_taken = "removed_merged_worktree"
                    else:
                        detail.action_taken = f"remove_failed: {rem_out[:100]}"
                else:
                    detail.action_taken = "would_remove_merged_worktree"

            # Case B: Worktree has unpushed commits and user wants to publish
            elif self.publish and branch:
                push_code, push_out = (0, "dry-run")
                if not self.dry_run:
                    push_code, push_out = _run_cmd(
                        ["git", "push", "-u", "origin", branch], cwd=wt_path
                    )
                if push_code == 0:
                    detail.action_taken = "pushed_branch"
                    # Try to create PR via gh
                    pr_code, pr_out = _run_cmd(
                        [
                            "gh",
                            "pr",
                            "create",
                            "--fill",
                            "--head",
                            branch,
                        ],
                        cwd=wt_path,
                    )
                    if pr_code == 0:
                        detail.pr_url = pr_out.strip()
                        detail.action_taken = f"published_pr: {pr_out.strip()}"
                    elif "already exists" in pr_out.lower():
                        detail.action_taken = "pr_already_exists"
                else:
                    detail.action_taken = f"push_failed: {push_out[:100]}"

        result.reconciled_worktrees.append(detail)


class FleetReconciler:
    def __init__(self, root: Path, *, dry_run: bool = False, publish: bool = False) -> None:
        self.root = root.expanduser().resolve()
        self.dry_run = dry_run
        self.publish = publish

    def reconcile_repository(self, repo: Path) -> RepositoryReconciliationResult:
        result = RepositoryReconciliationResult(repository_path=repo)
        if not (repo / ".git").is_dir():
            return result

        if not self.dry_run:
            clean_worktree_runtime_artifacts(repo)

        # 1. Prune dead worktrees
        _reconcile_prune_worktrees(self, repo, result)

        # 2. Inspect worktrees
        code, raw_list = _run_cmd(["git", "worktree", "list", "--porcelain"], cwd=repo)
        if code != 0:
            result.errors.append(f"worktree list failed: {raw_list[:200]}")
            return result

        # Determine default remote/local ref (origin/main, main, etc.)
        default_ref = _reconcile_default_ref(repo)

        worktrees = _reconcile_parse_worktrees(raw_list)

        _reconcile_worktree_entries(default_ref, repo, result, self, worktrees)

        return result

    def reconcile_fleet(
        self,
        *,
        organizations: tuple[str, ...] = (),
        repositories: tuple[str, ...] = (),
        excluded_repositories: tuple[str, ...] = (),
    ) -> list[RepositoryReconciliationResult]:
        repos = discover_repositories(
            self.root,
            organizations=organizations,
            repositories=repositories,
            excluded_repositories=excluded_repositories,
        )
        results: list[RepositoryReconciliationResult] = []
        for repo in repos:
            results.append(self.reconcile_repository(repo))
        return results

    def to_dict(self, results: list[RepositoryReconciliationResult]) -> dict[str, Any]:
        total_pruned = sum(len(r.pruned_worktrees) for r in results)
        total_worktrees = sum(len(r.reconciled_worktrees) for r in results)
        actions = []
        for r in results:
            for wt in r.reconciled_worktrees:
                if wt.action_taken:
                    actions.append(
                        {
                            "repo": str(r.repository_path),
                            "worktree": str(wt.path),
                            "branch": wt.branch,
                            "action": wt.action_taken,
                            "pr_url": wt.pr_url,
                        }
                    )
        return {
            "root": str(self.root),
            "dry_run": self.dry_run,
            "publish": self.publish,
            "repositories_scanned": len(results),
            "total_pruned_registrations": total_pruned,
            "total_worktrees_inspected": total_worktrees,
            "actions_executed": actions,
            "errors": [err for r in results for err in r.errors],
        }
