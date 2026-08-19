"""Local Git control effects, executed only under an authority grant.

The audit side of Diagit never writes. This module is the one place a local
repository is modified, and it is deliberately narrow: it removes worktree
administrative entries whose checkout directory is already gone.

Two invariants make the effect exact rather than a sweep:

* the pruneable set is re-read and must equal the set pinned in the plan, so a
  worktree that reappeared, or a new dead one that showed up after planning,
  invalidates the plan instead of being swept up by it;
* the valid registrations are captured before and compared after, so the effect
  is proven to have removed exactly the planned entries and nothing else.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

_GIT_SCOPE_ENV = (
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_CEILING_DIRECTORIES", "GIT_COMMON_DIR",
    "GIT_DIR", "GIT_DISCOVERY_ACROSS_FILESYSTEM", "GIT_INDEX_FILE",
    "GIT_INDEX_VERSION", "GIT_NAMESPACE", "GIT_OBJECT_DIRECTORY", "GIT_PREFIX",
    "GIT_WORK_TREE",
)


class LocalGitControlError(RuntimeError):
    """A local control effect could not be applied safely."""


def _git(repo: Path, *args: str) -> tuple[int, str]:
    environment = {k: v for k, v in os.environ.items() if k not in _GIT_SCOPE_ENV}
    try:
        result = subprocess.run(
            ("git", "-C", str(repo), *args),
            check=False, capture_output=True, text=True, timeout=60, env=environment,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise LocalGitControlError(f"git {' '.join(args)} failed for {repo}: {error}") from error
    return result.returncode, (result.stdout + result.stderr).rstrip("\r\n")


def _registrations(repo: Path) -> tuple[set[str], set[str]]:
    """(valid, pruneable) administrative worktree names."""
    code, raw = _git(repo, "worktree", "list", "--porcelain")
    if code != 0:
        raise LocalGitControlError(f"cannot read worktree list for {repo}: {raw[:200]}")
    admin = repo / ".git" / "worktrees"
    if not admin.is_dir():
        return set(), set()
    names = {entry.name for entry in admin.iterdir() if entry.is_dir()}
    pruneable: set[str] = set()
    for name in names:
        gitdir = admin / name / "gitdir"
        try:
            target = Path(gitdir.read_text(encoding="utf-8").strip())
        except OSError:
            pruneable.add(name)
            continue
        # The gitdir file points at <checkout>/.git; the checkout is its parent.
        if not target.parent.is_dir():
            pruneable.add(name)
    return names - pruneable, pruneable


class LocalGitControl:
    """Apply the narrow set of local repair effects Diagit is allowed to make."""

    def prune_worktree_registrations(
        self, repository_path: str, expected: list[str]
    ) -> tuple[str, str]:
        repo = Path(repository_path).expanduser().resolve()
        if not (repo / ".git").is_dir():
            raise LocalGitControlError(f"not a primary worktree: {repo}")
        planned = set(expected)
        valid_before, pruneable = _registrations(repo)
        if pruneable != planned:
            raise LocalGitControlError(
                "pruneable worktree registrations changed since planning: "
                f"planned={sorted(planned)} observed={sorted(pruneable)}"
            )
        code, output = _git(repo, "worktree", "prune", "--verbose", "--expire", "now")
        if code != 0:
            raise LocalGitControlError(f"git worktree prune failed for {repo}: {output[:200]}")

        valid_after, pruneable_after = _registrations(repo)
        if pruneable_after:
            raise LocalGitControlError(
                f"registrations remain pruneable after the effect: {sorted(pruneable_after)}"
            )
        if valid_after != valid_before:
            raise LocalGitControlError(
                "the effect changed valid registrations: "
                f"before={sorted(valid_before)} after={sorted(valid_after)}"
            )
        receipt = f"pruned:{len(planned)}"
        read_back = (
            f"git://{repo}/worktrees?absent={','.join(sorted(planned))}"
            f"&retained={len(valid_after)}"
        )
        return receipt, read_back
