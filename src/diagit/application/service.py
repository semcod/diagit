"""Command and query handlers for the auditor."""

from __future__ import annotations

import subprocess
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from diagit.desired_inventory import load_desired_inventory, reconcile_local_inventory
from diagit.domain import finding
from diagit.infrastructure.event_store import EventStore
from diagit.infrastructure.fleet_probe import apply_fleet_findings
from diagit.infrastructure.git_probe import (
    GitProbeError,
    RootAdmissionError,
    admit_audit_repositories,
    canonical_fleet_invocation,
    checkout_metadata,
    discover_repositories,
    inspect_repository,
    repository_identifier,
    shared_stash_findings,
)
from diagit.infrastructure.projection import Projection
from diagit.infrastructure.worktree_probe import WorktreeProbeError, observe_worktrees
from diagit.messages import (
    AuditFleet,
    Findings,
    FleetSummary,
    ObserveWorktrees,
    RebuildProjection,
    RepositoryReport,
    WorktreeReport,
)
from diagit.v1 import audit_pb2

_ALIAS_GROUP_EVIDENCE_LIMIT = 64
_ALIASES_PER_GROUP_EVIDENCE_LIMIT = 12


@dataclass(frozen=True)
class _WorktreeDiscovery:
    path: Path
    repository_id: str
    aliases: tuple[tuple[str, str], ...]


def _canonical_worktree_discoveries(
    repositories: list[Path], root: Path
) -> list[_WorktreeDiscovery]:
    """Collapse discovery aliases that share one physical Git repository.

    A fleet can expose both a primary checkout and historical linked-worktree
    roots. Probing each discovered path repeats the complete registered
    worktree set. Prefer the primary checkout; if it is outside the selected
    roots, use the lexicographically stable repository ID and path.
    """
    groups: dict[tuple[str, str], list[tuple[Path, str, bool]]] = {}
    for repository in repositories:
        path = repository.absolute()
        common_directory, linked_worktree = checkout_metadata(path)
        identity = (
            ("common-directory", common_directory)
            if common_directory
            else ("checkout-path", str(path))
        )
        groups.setdefault(identity, []).append(
            (path, repository_identifier(path, root), linked_worktree)
        )

    discoveries: list[_WorktreeDiscovery] = []
    for candidates in groups.values():
        ordered = sorted(candidates, key=lambda item: (item[2], item[1], str(item[0])))
        canonical_path, canonical_id, _ = ordered[0]
        aliases = tuple((repository_id, str(path)) for path, repository_id, _ in ordered[1:])
        discoveries.append(_WorktreeDiscovery(canonical_path, canonical_id, aliases))
    return sorted(discoveries, key=lambda item: (item.repository_id, str(item.path)))


def _discovery_alias_evidence(
    discoveries: list[_WorktreeDiscovery],
) -> tuple[list[dict[str, Any]], int, int, bool]:
    alias_groups = [discovery for discovery in discoveries if discovery.aliases]
    total_aliases = sum(len(discovery.aliases) for discovery in alias_groups)
    evidence: list[dict[str, Any]] = []
    truncated = len(alias_groups) > _ALIAS_GROUP_EVIDENCE_LIMIT
    for discovery in alias_groups[:_ALIAS_GROUP_EVIDENCE_LIMIT]:
        aliases = discovery.aliases[:_ALIASES_PER_GROUP_EVIDENCE_LIMIT]
        truncated = truncated or len(aliases) < len(discovery.aliases)
        evidence.append(
            {
                "canonical_repository_id": discovery.repository_id,
                "canonical_path": str(discovery.path),
                "alias_count": len(discovery.aliases),
                "aliases": [
                    {"repository_id": repository_id, "path": path}
                    for repository_id, path in aliases
                ],
            }
        )
    return evidence, len(alias_groups), total_aliases, truncated


def _inspect_or_failure(
    path: Path, root: Path, check_registries: bool = False
) -> tuple[audit_pb2.RepositorySnapshot, tuple[str, bool]]:
    try:
        snapshot = inspect_repository(path, root, check_registries=check_registries)
    except (GitProbeError, subprocess.SubprocessError, OSError, ValueError) as exc:
        snapshot = audit_pb2.RepositorySnapshot(
            repository_id=repository_identifier(path, root), path=str(path.absolute())
        )
        snapshot.findings.append(
            finding(
                "PROBE_FAILED",
                audit_pb2.SEVERITY_CRITICAL,
                "Repository inspection failed.",
                {"error_type": type(exc).__name__, "detail": str(exc)[:500]},
            )
        )
    return snapshot, checkout_metadata(path)


def _worktrees_or_empty(
    path: Path, repository_id: str
) -> list[audit_pb2.WorktreeSnapshot]:
    """A repository that cannot be read must not silence the rest of the fleet."""
    try:
        return observe_worktrees(path, repository_id)
    except (WorktreeProbeError, subprocess.SubprocessError, OSError, ValueError):
        return []


class AuditService:
    def __init__(self, state_dir: Path) -> None:
        state_dir = state_dir.expanduser().resolve()
        self.store = EventStore(state_dir / "events.pb")
        self.projection = Projection(state_dir / "projection.sqlite3")
        self.projection.apply(self.store.events(after_sequence=self.projection.last_sequence))

    def close(self) -> None:
        self.projection.close()

    def execute(
        self,
        command: AuditFleet | RebuildProjection | ObserveWorktrees,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        if isinstance(command, RebuildProjection):
            count = self.projection.rebuild(self.store.events())
            return {"status": "rebuilt", "event_count": count}
        if isinstance(command, ObserveWorktrees):
            return self._observe_worktrees(command, progress)
        started = time.monotonic()
        run_id = str(uuid.uuid4())
        root = command.root.expanduser().resolve()
        context = {
            "root": str(root),
            "layout": command.layout,
            "organizations": list(command.organizations),
            "repositories": list(command.repositories),
            "excluded_repositories": list(command.excluded_repositories),
            "repository_count": 0,
        }
        try:
            repositories = admit_audit_repositories(
                root, command.organizations, command.repositories,
                command.excluded_repositories, command.layout,
            )
        except RootAdmissionError as error:
            result = {**context, "status": "failed", "code": error.code, "path": str(error.path)}
            if error.code == "unsupported_root":
                result["canonical_invocation"] = canonical_fleet_invocation(root)
            return result
        if not repositories:
            filtered = bool(
                command.organizations or command.repositories or command.excluded_repositories
            )
            return {
                **context,
                "status": "empty_selection" if filtered else "failed",
                "code": "empty_selection" if filtered else "zero_coverage",
            }
        start_event = audit_pb2.AuditEvent(
            stream_id=run_id,
            run_started=audit_pb2.AuditRunStarted(run_id=run_id, root=str(root)),
        )
        self.projection.apply(self.store.append([start_event]))
        snapshots: list[audit_pb2.RepositorySnapshot] = []
        checkout_metadata_by_path: dict[str, tuple[str, bool]] = {}
        with ThreadPoolExecutor(max_workers=max(1, command.workers)) as pool:
            futures = {
                pool.submit(_inspect_or_failure, path, root, command.check_registries): path
                for path in repositories
            }
            for completed, future in enumerate(as_completed(futures), start=1):
                snapshot, metadata = future.result()
                snapshots.append(snapshot)
                if snapshot.path:
                    checkout_metadata_by_path[snapshot.path] = metadata
                if progress is not None:
                    progress(completed, len(repositories), snapshot.repository_id)
        stash_findings = shared_stash_findings(repositories)
        for snapshot in snapshots:
            stash_finding = stash_findings.get(Path(snapshot.path).absolute())
            if stash_finding is not None:
                snapshot.findings.append(stash_finding)
        apply_fleet_findings(snapshots, checkout_metadata_by_path)
        snapshots.sort(key=lambda item: item.repository_id)
        if command.inventories:
            inventories = tuple(load_desired_inventory(path) for path in command.inventories)
            organizations = [inventory.organization.lower() for inventory in inventories]
            if len(organizations) != len(set(organizations)):
                raise ValueError("only one desired inventory may govern an organization")
            snapshots = reconcile_local_inventory(inventories, snapshots)
        events = [
            audit_pb2.AuditEvent(
                stream_id=run_id,
                repository_audited=audit_pb2.RepositoryAudited(run_id=run_id, snapshot=snapshot),
            )
            for snapshot in snapshots
        ]
        finding_count = sum(len(snapshot.findings) for snapshot in snapshots)
        duration_ms = int((time.monotonic() - started) * 1000)
        events.append(
            audit_pb2.AuditEvent(
                stream_id=run_id,
                run_completed=audit_pb2.AuditRunCompleted(
                    run_id=run_id,
                    repository_count=len(snapshots),
                    finding_count=finding_count,
                    duration_ms=duration_ms,
                ),
            )
        )
        self.projection.apply(self.store.append(events))
        return {
            "status": "complete",
            "run_id": run_id,
            "root": str(root),
            "repository_count": len(snapshots),
            "finding_count": finding_count,
            "duration_ms": duration_ms,
        }

    def _observe_worktrees(
        self,
        command: ObserveWorktrees,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        started = time.monotonic()
        run_id = str(uuid.uuid4())
        root = command.root.expanduser().resolve()
        repositories = discover_repositories(
            root,
            command.organizations,
            command.repositories,
            command.excluded_repositories,
            command.layout,
        )
        discoveries = _canonical_worktree_discoveries(repositories, root)
        alias_evidence, alias_group_count, alias_count, aliases_truncated = (
            _discovery_alias_evidence(discoveries)
        )
        events: list[audit_pb2.AuditEvent] = [
            audit_pb2.AuditEvent(
                stream_id=run_id,
                run_started=audit_pb2.AuditRunStarted(run_id=run_id, root=str(root)),
            )
        ]
        snapshots: list[audit_pb2.WorktreeSnapshot] = []
        with ThreadPoolExecutor(max_workers=max(1, command.workers)) as pool:
            futures = {
                pool.submit(
                    _worktrees_or_empty, discovery.path, discovery.repository_id
                ): discovery
                for discovery in discoveries
            }
            for completed, future in enumerate(as_completed(futures), start=1):
                observed = future.result()
                snapshots.extend(observed)
                if progress is not None:
                    discovery = futures[future]
                    progress(completed, len(discoveries), discovery.repository_id)
        # A checkout path is globally unique on the observed host. This final
        # guard protects the event stream even when one discovery candidate
        # becomes unreadable between metadata grouping and its probe.
        snapshots_by_path: dict[str, audit_pb2.WorktreeSnapshot] = {}
        for snapshot in sorted(snapshots, key=lambda item: (item.repository_id, item.path)):
            identity = str(Path(snapshot.path).expanduser().resolve())
            snapshots_by_path.setdefault(identity, snapshot)
        snapshots = sorted(
            snapshots_by_path.values(), key=lambda item: (item.repository_id, item.path)
        )
        events.extend(
            audit_pb2.AuditEvent(
                stream_id=run_id,
                worktree_observed=audit_pb2.WorktreeObserved(run_id=run_id, snapshot=snapshot),
            )
            for snapshot in snapshots
        )
        dirty_count = sum(1 for snapshot in snapshots if snapshot.dirty)
        duration_ms = int((time.monotonic() - started) * 1000)
        events.append(
            audit_pb2.AuditEvent(
                stream_id=run_id,
                worktree_run_completed=audit_pb2.WorktreeRunCompleted(
                    run_id=run_id,
                    repository_count=len(discoveries),
                    worktree_count=len(snapshots),
                    dirty_count=dirty_count,
                    duration_ms=duration_ms,
                ),
            )
        )
        self.projection.apply(self.store.append(events))
        return {
            "status": "complete",
            "run_id": run_id,
            "root": str(root),
            "repository_count": len(discoveries),
            "discovered_repository_count": len(repositories),
            "worktree_count": len(snapshots),
            "dirty_count": dirty_count,
            "discovery_alias_group_count": alias_group_count,
            "discovery_alias_count": alias_count,
            "discovery_aliases": alias_evidence,
            "discovery_alias_evidence_truncated": aliases_truncated,
            "duration_ms": duration_ms,
        }

    def query(
        self, query: FleetSummary | RepositoryReport | Findings | WorktreeReport
    ) -> dict[str, Any] | list[dict[str, Any]] | None:
        if isinstance(query, FleetSummary):
            return self.projection.summary()
        if isinstance(query, Findings):
            return self.projection.findings(query.code, query.severity, query.limit, query.offset)
        if isinstance(query, WorktreeReport):
            return self.projection.worktrees(
                query.repository_id,
                query.dirty_only,
                query.limit,
                query.offset,
                query.present,
            )
        return self.projection.repository(query.repository_id)
