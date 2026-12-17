"""Bounded, read-only probe of a repository's linked worktrees.

`git_probe` observes one checkout at a time. This module observes the *set* of
checkouts a repository owns, which is where a whole class of damage lives:
two branches quietly rewriting the same file for a day, a registration left
pointing at a deleted directory, a merged branch nobody removed.

Everything here is read-only. Repair is a control plan with an authority grant
(`CONTROL_ACTION_PRUNE_WORKTREE_REGISTRATION`), never a side effect of a scan.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from diagit.domain import finding
from diagit.v1 import audit_pb2

# git exports these into hooks and into anything a hook spawns. Inherited, they
# override `git -C <path>` and point every call back at the invoking
# repository, so a probe that walks sibling worktrees would silently observe
# one checkout many times and report nothing.
_GIT_SCOPE_ENV = (
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_CEILING_DIRECTORIES", "GIT_COMMON_DIR",
    "GIT_DIR", "GIT_DISCOVERY_ACROSS_FILESYSTEM", "GIT_INDEX_FILE",
    "GIT_INDEX_VERSION", "GIT_NAMESPACE", "GIT_OBJECT_DIRECTORY", "GIT_PREFIX",
    "GIT_WORK_TREE",
)
_TICKET_DIRECTORY = re.compile(r"^ticket-[0-9]+$")
_TICKET_BRANCH = re.compile(r"(?:^|[^0-9a-z])ticket[-_/]?0*(?P<number>[0-9]+)(?:[^0-9]|$)", re.IGNORECASE)
# Every ticket intent declares these, so comparing them as *scope* would make
# every pair of active tickets overlap and the rule would carry no signal.
_SCOPE_IGNORE = ("TODO.md", "project/TICKETS.md", "project/ticket-*/**")
_MAX_EVIDENCE_PATHS = 12


class WorktreeProbeError(RuntimeError):
    """The worktree set could not be observed safely."""


@dataclass(frozen=True)
class WorktreeEntry:
    path: Path
    head: str
    branch: str
    present: bool
    dirty: bool
    writer: bool
    changed_files: int = 0
    untracked_files: int = 0


def _git(
    repo: Path, *args: str, extra_env: dict[str, str] | None = None
) -> tuple[int, str]:
    environment = {k: v for k, v in os.environ.items() if k not in _GIT_SCOPE_ENV}
    environment["GIT_OPTIONAL_LOCKS"] = "0"
    environment["GIT_NO_LAZY_FETCH"] = "1"
    if extra_env:
        environment.update(extra_env)
    try:
        result = subprocess.run(
            ("git", "--no-optional-locks", "-C", str(repo), *args),
            check=False, capture_output=True, text=True, timeout=60,
            env=environment,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise WorktreeProbeError(f"git {' '.join(args)} failed for {repo}: {error}") from error
    # rstrip only: porcelain status uses a leading space for an empty column.
    return result.returncode, (result.stdout + result.stderr).rstrip("\r\n")


def _out(repo: Path, *args: str) -> str:
    code, text = _git(repo, *args)
    return text if code == 0 else ""


def _default_ref(repo: Path) -> str | None:
    for candidate in ("origin/main", "origin/master", "main", "master"):
        if _git(repo, "rev-parse", "--verify", "--quiet", candidate)[0] == 0:
            return candidate
    return None


def _is_ancestor(repo: Path, older: str, newer: str) -> bool:
    return _git(repo, "merge-base", "--is-ancestor", older, newer)[0] == 0


def entries(
    repo: Path, default_ref: str | None, *, workers: int = 8, include_counts: bool = False
) -> list[WorktreeEntry]:
    """Every worktree this repository registers, present or not."""
    raw = _out(repo, "worktree", "list", "--porcelain")
    if not raw:
        raise WorktreeProbeError(f"git worktree list produced nothing for {repo}")
    parsed: list[tuple[Path, str, str]] = []
    path: Path | None = None
    head = branch = ""

    def flush() -> None:
        nonlocal path, head, branch
        if path is None:
            return
        parsed.append((path, head, branch))
        path, head, branch = None, "", ""

    for line in raw.splitlines():
        if line.startswith("worktree "):
            flush()
            path = Path(line.removeprefix("worktree "))
        elif line.startswith("HEAD "):
            head = line.removeprefix("HEAD ")
        elif line.startswith("branch "):
            branch = line.removeprefix("branch ").removeprefix("refs/heads/")
    flush()

    def _inspect_one(item: tuple[Path, str, str]) -> WorktreeEntry:
        wt_path, wt_head, wt_branch = item
        present = wt_path.is_dir()
        status = _out(wt_path, "status", "--porcelain=v1", "--untracked-files=all") if present else ""
        dirty = bool(status.strip())
        changed, untracked = _count_status(status) if include_counts else (0, 0)
        # A checkout already contained in the default branch, with nothing
        # uncommitted, contributes nothing to any merge. It is a leftover, not
        # a writer, and pairing it with live branches buries the real findings.
        if not present:
            writer = False
        elif dirty or default_ref is None or not wt_head:
            writer = True
        else:
            writer = not _is_ancestor(repo, wt_head, default_ref)
        return WorktreeEntry(
            wt_path, wt_head, wt_branch, present, dirty, writer,
            changed_files=changed, untracked_files=untracked,
        )

    pool_workers = min(8, max(1, workers), len(parsed))
    if len(parsed) > 2 and pool_workers > 1:
        with ThreadPoolExecutor(max_workers=pool_workers) as pool:
            return list(pool.map(_inspect_one, parsed))
    return [_inspect_one(item) for item in parsed]


def merge_conflicts(repo: Path, left: str, right: str) -> tuple[str, ...] | None:
    """Paths git itself cannot merge, or None when git cannot answer.

    Touching the same path is a poor proxy for conflicting: two branches
    usually edit different regions and merge cleanly, and a stacked branch
    shares every path with its own ancestor. The in-memory merge is the ground
    truth; older git without --write-tree returns None.
    """
    common_dir = _out(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    if not common_dir:
        return None
    real_objects = Path(common_dir) / "objects"
    with tempfile.TemporaryDirectory(prefix="diagit-merge-tree-") as temp_objects:
        code, text = _git(
            repo,
            "merge-tree",
            "--write-tree",
            "--name-only",
            left,
            right,
            extra_env={
                "GIT_OBJECT_DIRECTORY": temp_objects,
                "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(real_objects),
            },
        )
    if code == 0:
        return ()
    if code != 1:
        return None
    conflicted: list[str] = []
    for line in text.splitlines()[1:]:
        if not line.strip():
            break
        conflicted.append(line.strip())
    return tuple(sorted(set(conflicted)))


def _glob_to_regex(pattern: str) -> str:
    return (
        re.escape(pattern)
        .replace(r"\*\*", "\x00")
        .replace(r"\*", "[^/]*")
        .replace("\x00", ".*")
    )


def _covers(pattern: str, path: str) -> bool:
    if pattern == path or re.fullmatch(_glob_to_regex(pattern), path):
        return True
    if pattern.endswith("/**"):
        parent = _glob_to_regex(pattern[:-3])
        return bool(re.fullmatch(parent, path) or re.fullmatch(parent + r"/.*", path))
    return False


def _scope_ignored(pattern: str) -> bool:
    return any(_covers(ignored, pattern) for ignored in _SCOPE_IGNORE)


def _may_overlap(first: str, second: str) -> bool:
    if first == second:
        return True
    if _covers(first, second.rstrip("*").rstrip("/")) or _covers(second, first.rstrip("*").rstrip("/")):
        return True
    left = first.split("*", 1)[0].rstrip("/")
    right = second.split("*", 1)[0].rstrip("/")
    if not left or not right:
        return True
    return left == right or left.startswith(right + "/") or right.startswith(left + "/")


@dataclass(frozen=True)
class TicketScope:
    ticket: str
    allowed: tuple[str, ...]
    conflicts_with: tuple[str, ...]


def ticket_scopes(path: Path) -> tuple[TicketScope, ...]:
    project = path / "project"
    if not project.is_dir():
        return ()
    scopes: list[TicketScope] = []
    try:
        children = sorted(project.iterdir(), key=lambda item: item.name)
    except OSError:
        return ()
    for directory in children:
        if not directory.is_dir() or not _TICKET_DIRECTORY.fullmatch(directory.name):
            continue
        readme = directory / "README.md"
        if not readme.is_file():
            continue
        try:
            text = readme.read_text(encoding="utf-8")
        except OSError:
            continue
        if not re.search(r"^\s*-\s+\*\*Status\*\*:\s*IN_PROGRESS\b", text, re.IGNORECASE | re.MULTILINE):
            continue
        intent: dict[str, Any] = {}
        try:
            value = json.loads((directory / "intent.json").read_text(encoding="utf-8"))
            if isinstance(value, dict):
                intent = value
        except (OSError, json.JSONDecodeError):
            pass
        allowed = intent.get("allowedPaths")
        conflicts = intent.get("conflictsWith")
        scopes.append(
            TicketScope(
                ticket=directory.name,
                allowed=tuple(
                    item for item in (allowed if isinstance(allowed, list) else ())
                    if isinstance(item, str) and not _scope_ignored(item)
                ),
                conflicts_with=tuple(
                    item for item in (conflicts if isinstance(conflicts, list) else ())
                    if isinstance(item, str)
                ),
            )
        )
    return tuple(scopes)


def _claims(branch: str, ticket: str) -> bool:
    """Is this checkout the one actually working that ticket?

    A merged-but-still-IN_PROGRESS ticket directory is present in every sibling
    worktree. The working branch is the authority, so a stale copy never
    becomes a phantom second claimant.
    """
    match = _TICKET_BRANCH.search(branch or "")
    number = _TICKET_DIRECTORY.fullmatch(ticket)
    if match is None or number is None:
        return False
    return int(match.group("number")) == int(ticket.removeprefix("ticket-"))


def _join(paths: tuple[str, ...] | list[str]) -> str:
    listed = list(paths)
    shown = listed[:_MAX_EVIDENCE_PATHS]
    suffix = "" if len(listed) <= _MAX_EVIDENCE_PATHS else f",+{len(listed) - _MAX_EVIDENCE_PATHS}"
    return ",".join(shown) + suffix


def stale_registrations(repo: Path) -> list[WorktreeEntry]:
    default_ref = _default_ref(repo)
    return [item for item in entries(repo, default_ref) if not item.present]


def _worktree_missing_findings(observed: list[WorktreeEntry], findings: list[audit_pb2.Finding]) -> None:
    missing = [item for item in observed if not item.present]
    if missing:
        findings.append(
            finding(
                "WORKTREE_STALE_REGISTRATION",
                evidence={
                    "count": str(len(missing)),
                    "paths": _join([str(item.path) for item in missing]),
                },
            )
        )


def _worktree_collision_findings(
    observed: list[WorktreeEntry], repo: Path, findings: list[audit_pb2.Finding]
) -> list[WorktreeEntry]:
    writers = [item for item in observed if item.writer]
    collisions: list[tuple[WorktreeEntry, WorktreeEntry, tuple[str, ...]]] = []
    for index, first in enumerate(writers):
        for second in writers[index + 1 :]:
            if not first.head or not second.head or first.head == second.head:
                continue
            if _is_ancestor(repo, first.head, second.head) or _is_ancestor(repo, second.head, first.head):
                continue
            conflicts = merge_conflicts(repo, first.head, second.head)
            if conflicts:
                collisions.append((first, second, conflicts))

    # Pairs are the truth but a poor report: one stuck branch shows up in every
    # pair it touches, and the reader gets N rows where the actionable fact is
    # "this one branch blocks five others". Counting each side's degree and
    # ordering by it puts that branch in the first row.
    degree: dict[Path, int] = {}
    for first, second, _ in collisions:
        degree[first.path] = degree.get(first.path, 0) + 1
        degree[second.path] = degree.get(second.path, 0) + 1
    for first, second, conflicts in sorted(
        collisions,
        key=lambda row: (-max(degree[row[0].path], degree[row[1].path]), str(row[0].path)),
    ):
        findings.append(
            finding(
                "WORKTREE_OVERLAP",
                evidence={
                    "left": str(first.path),
                    "right": str(second.path),
                    "left_branch": first.branch or first.head[:12],
                    "right_branch": second.branch or second.head[:12],
                    "left_blocks": str(degree[first.path]),
                    "right_blocks": str(degree[second.path]),
                    "conflicting_paths": _join(conflicts),
                    "conflict_count": str(len(conflicts)),
                },
            )
        )
    return writers


def _worktree_scope_findings(writers: list[WorktreeEntry], findings: list[audit_pb2.Finding]) -> None:
    scoped = [(item, ticket_scopes(item.path)) for item in writers if item.present]
    for index, (first, first_scopes) in enumerate(scoped):
        for second, second_scopes in scoped[index + 1 :]:
            for left in first_scopes:
                if not _claims(first.branch, left.ticket):
                    continue
                for right in second_scopes:
                    if not _claims(second.branch, right.ticket) or left.ticket == right.ticket:
                        continue
                    if left.ticket in right.conflicts_with or right.ticket in left.conflicts_with:
                        continue
                    pairs = sorted(
                        {
                            f"{a}<->{b}"
                            for a in left.allowed
                            for b in right.allowed
                            if _may_overlap(a, b)
                        }
                    )
                    if pairs:
                        findings.append(
                            finding(
                                "WORKTREE_SCOPE_OVERLAP",
                                evidence={
                                    "left_ticket": left.ticket,
                                    "right_ticket": right.ticket,
                                    "left": str(first.path),
                                    "right": str(second.path),
                                    "overlapping_scope": _join(pairs),
                                },
                            )
                        )


def _worktree_leftover_findings(
    observed: list[WorktreeEntry], repo: Path, findings: list[audit_pb2.Finding]
) -> None:
    leftovers = [item for item in observed if item.present and not item.writer and item.path != repo]
    if leftovers:
        findings.append(
            finding(
                "WORKTREE_LEFTOVER",
                evidence={
                    "count": str(len(leftovers)),
                    "paths": _join([str(item.path) for item in leftovers]),
                },
            )
        )


def _worktree_orphan_findings(
    default_ref: str | None, findings: list[audit_pb2.Finding], observed: list[WorktreeEntry], repo: Path
) -> None:
    if default_ref is not None:
        occupied = {item.branch for item in observed if item.branch}
        listed = [
            line.strip()
            for line in _out(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads/").splitlines()
            if line.strip()
        ]
        orphans = [
            branch
            for branch in listed
            if branch not in {"main", "master"}
            and branch not in occupied
            and _is_ancestor(repo, branch, default_ref)
        ]
        if orphans:
            findings.append(
                finding(
                    "ORPHAN_LOCAL_BRANCH",
                    evidence={
                        "count": str(len(orphans)),
                        "default_ref": default_ref,
                        "branches": _join(sorted(orphans)),
                    },
                )
            )


def derive_worktree_findings(repo: Path) -> list[audit_pb2.Finding]:
    """Findings about the whole set of worktrees this repository owns."""
    findings: list[audit_pb2.Finding] = []
    try:
        default_ref = _default_ref(repo)
        observed = entries(repo, default_ref)
    except WorktreeProbeError:
        return findings

    _worktree_missing_findings(observed, findings)

    writers = _worktree_collision_findings(observed, repo, findings)

    _worktree_scope_findings(writers, findings)

    _worktree_leftover_findings(observed, repo, findings)

    _worktree_orphan_findings(default_ref, findings, observed, repo)
    return findings


def _count_status(text: str) -> tuple[int, int]:
    """Changed and untracked file counts from a status observation."""
    changed = untracked = 0
    for line in text.splitlines():
        if not line:
            continue
        if line.startswith("??"):
            untracked += 1
        else:
            changed += 1
    return changed, untracked


def _divergence(path: Path, branch: str, default_ref: str | None) -> tuple[int, int]:
    """Commits this branch holds beyond, and lacks from, its comparison ref.

    The upstream is asked first: a branch that was pushed is measured against
    what the remote actually has. A ticket branch that has never been pushed
    has no upstream, and comparing it to the default branch is what makes
    "seven commits nobody has seen" visible at all.
    """
    if not branch:
        return 0, 0
    reference = _out(path, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}")
    if not reference:
        reference = default_ref or ""
    if not reference:
        return 0, 0
    counts = _out(path, "rev-list", "--left-right", "--count", f"{reference}...{branch}")
    parts = counts.split()
    if len(parts) != 2:
        return 0, 0
    try:
        behind, ahead = int(parts[0]), int(parts[1])
    except ValueError:
        return 0, 0
    return ahead, behind


def _last_commit_unix(path: Path) -> int:
    text = _out(path, "log", "-1", "--format=%ct")
    try:
        return int(text.strip())
    except ValueError:
        return 0


def _ticket_ref(branch: str) -> str:
    """The ticket a branch name claims, normalised, or empty."""
    match = _TICKET_BRANCH.search(branch or "")
    return f"ticket-{int(match.group('number')):03d}" if match else ""


def observe_worktrees(
    repo: Path, repository_id: str, *, workers: int = 8
) -> list[audit_pb2.WorktreeSnapshot]:
    """Per-checkout working state: where work sits, committed or not.

    `derive_worktree_findings` answers "is this set of checkouts damaged".
    This answers "what is happening in them", which is a different question
    and has no severity — a dirty checkout is work in progress, not a fault.
    """
    default_ref = _default_ref(repo)
    snapshots: list[audit_pb2.WorktreeSnapshot] = []
    for item in entries(repo, default_ref, workers=workers, include_counts=True):
        snapshot = audit_pb2.WorktreeSnapshot(
            repository_id=repository_id,
            path=str(item.path),
            branch=item.branch,
            head_sha=item.head,
            present=item.present,
            dirty=item.dirty,
            writer=item.writer,
            changed_files=item.changed_files,
            untracked_files=item.untracked_files,
            ticket_ref=_ticket_ref(item.branch),
        )
        if item.present:
            snapshot.ahead, snapshot.behind = _divergence(item.path, item.branch, default_ref)
            snapshot.last_commit_unix = _last_commit_unix(item.path)
        snapshots.append(snapshot)
    snapshots.sort(key=lambda item: (item.repository_id, item.path))
    return snapshots
