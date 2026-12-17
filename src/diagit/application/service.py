"""Command and query handlers for the auditor."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import signal
import subprocess
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from google.protobuf.json_format import MessageToDict, ParseDict, ParseError

from diagit.application.worker_budget import resolve_effective_workers
from diagit.desired_inventory import (
    DesiredInventory,
    DesiredInventoryError,
    load_desired_inventory,
    reconcile_local_inventory,
)
from diagit.domain import finding
from diagit.infrastructure import git_probe as _git_probe_module
from diagit.infrastructure.event_store import CorruptEventStore, EventStore
from diagit.infrastructure.fleet_probe import apply_fleet_findings, resolve_organization_aliases
from diagit.infrastructure.git_probe import (
    GitProbeError,
    ProbeCancelledError,
    ProbeTimeoutError,
    RootAdmissionError,
    admit_audit_repositories,
    admit_repository_candidate,
    canonical_fleet_invocation,
    checkout_metadata,
    discover_repositories,
    inspect_repository,
    repository_identifier,
    run_in_process_group,
    run_pool_in_process_groups,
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
    WindowComparison,
    WorktreeReport,
)
from diagit.urtlog_bridge import record_diagit_snapshots
from diagit.v1 import audit_pb2

_ALIAS_GROUP_EVIDENCE_LIMIT = 64
_ALIASES_PER_GROUP_EVIDENCE_LIMIT = 12
_INLINE_TIMING_SAMPLE_LIMIT = 50
_RECEIPT_SCHEMA = "diagit.audit-receipt/v1"
_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_ORIG_INSPECT_REPOSITORY = inspect_repository
_ORIG_DISCOVER_REPOSITORIES = discover_repositories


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


def _active_inspect_fn() -> Callable[..., audit_pb2.RepositorySnapshot]:
    if inspect_repository is not _ORIG_INSPECT_REPOSITORY:
        return inspect_repository
    return _git_probe_module.inspect_repository


def _active_discover_fn() -> Callable[..., list[Path]]:
    if discover_repositories is not _ORIG_DISCOVER_REPOSITORIES:
        return discover_repositories
    return _git_probe_module.discover_repositories


def _inspect_or_failure(
    path: Path, root: Path, check_registries: bool = False
) -> tuple[audit_pb2.RepositorySnapshot, tuple[str, bool]]:
    try:
        snapshot = _active_inspect_fn()(path, root, check_registries=check_registries)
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


def _admit_and_inspect_serialized(
    path: Path, root: Path, check_registries: bool = False
) -> tuple[bytes, tuple[str, bool], str]:
    admit_repository_candidate(path)
    snapshot, metadata = _inspect_or_failure(path, root, check_registries=check_registries)
    outcome = (
        "probe_failed"
        if any(item.code == "PROBE_FAILED" for item in snapshot.findings)
        else "completed"
    )
    return snapshot.SerializeToString(deterministic=True), metadata, outcome


def _shared_stash_serialized(repositories: list[Path]) -> dict[str, bytes]:
    findings_map = shared_stash_findings(repositories)
    return {
        str(repo.absolute()): item.SerializeToString(deterministic=True)
        for repo, item in findings_map.items()
    }


def _worktrees_or_empty(
    path: Path, repository_id: str, *, workers: int
) -> list[audit_pb2.WorktreeSnapshot]:
    """A repository that cannot be read must not silence the rest of the fleet."""
    try:
        return observe_worktrees(path, repository_id, workers=workers)
    except (WorktreeProbeError, subprocess.SubprocessError, OSError, ValueError):
        return []


def _validate_budget_seconds(budget_seconds: float | None) -> float | None:
    if budget_seconds is None:
        return None
    if (
        isinstance(budget_seconds, bool)
        or not isinstance(budget_seconds, (int, float))
        or not math.isfinite(float(budget_seconds))
        or float(budget_seconds) <= 0.0
    ):
        raise ValueError("budget_seconds must be a finite positive number")
    return float(budget_seconds)


def _is_cancelled(cancel_event: Any) -> bool:
    if cancel_event is None:
        return False
    if callable(cancel_event):
        return bool(cancel_event())
    is_set = getattr(cancel_event, "is_set", None)
    return bool(is_set()) if callable(is_set) else bool(cancel_event)


def _canonical_json_digest(payload: dict[str, Any]) -> str:
    body = {k: v for k, v in payload.items() if k not in {"digest", "resume_cursor"}}
    encoded = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@contextmanager
def _defer_signals() -> Iterator[None]:
    """Defer SIGINT and SIGTERM across atomic receipt and EventStore persistence."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    pending_signals: list[signal.Signals] = []
    previous_handlers: dict[signal.Signals, Any] = {}

    def _record_signal(signum: int, _frame: Any) -> None:
        pending_signals.append(signal.Signals(signum))

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            previous_handlers[sig] = signal.getsignal(sig)
            signal.signal(sig, _record_signal)
        except (OSError, ValueError):
            pass
    try:
        yield
    finally:
        for sig, handler in previous_handlers.items():
            try:
                signal.signal(sig, handler)
            except (OSError, ValueError):
                pass
        for sig in pending_signals:
            handler = previous_handlers.get(sig)
            if callable(handler):
                handler(int(sig), None)
            elif handler == signal.SIG_DFL:
                os.kill(os.getpid(), int(sig))


def _snapshots_findings_dicts(
    snapshots: list[audit_pb2.RepositorySnapshot],
    *,
    code: str | None = None,
    severity: str | None = None,
    limit: int = 1000,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int, bool]:
    if not 1 <= limit <= 1000:
        raise ValueError("findings limit must be between 1 and 1000")
    if offset < 0:
        raise ValueError("findings offset must not be negative")
    severity_value: int | None = None
    if severity:
        try:
            severity_value = audit_pb2.Severity.Value(severity.upper())
        except ValueError as exc:
            raise ValueError(f"unknown severity: {severity}") from exc
    matched: list[tuple[str, audit_pb2.Finding]] = []
    for snapshot in snapshots:
        for item in snapshot.findings:
            if code and item.code != code:
                continue
            if severity_value is not None and item.severity != severity_value:
                continue
            matched.append((snapshot.repository_id, item))
    matched.sort(
        key=lambda pair: (
            -pair[1].severity,
            pair[0],
            pair[1].code,
            pair[1].fingerprint,
        )
    )
    total = len(matched)
    window = matched[offset : offset + limit]
    truncated = (offset + len(window)) < total
    rows = [
        {
            "repository_id": repo_id,
            "code": item.code,
            "message": item.message,
            "fingerprint": item.fingerprint,
            "severity": audit_pb2.Severity.Name(item.severity),
            "diagnostic_id": item.diagnostic_id,
            "category": item.category,
            "error_class": item.error_class,
            "retryable": bool(item.retryable),
            "evidence": dict(item.evidence),
        }
        for repo_id, item in window
    ]
    return rows, total, truncated


def _resume_receipt_validation_errors(
    receipt: Any,
    run_id: str,
    expected_digest: str,
    inventory_digests: list[str],
    request_digest: str,
    request_spec: dict[str, Any],
) -> tuple[bool, tuple[None, dict[str, Any]] | None]:
    if not isinstance(receipt, dict):
        return True, (None, {
            "status": "failed",
            "incomplete": False,
            "code": "corrupt_resume_receipt",
            "message": "Resume receipt root must be a JSON object.",
        })
    if receipt.get("schema") != _RECEIPT_SCHEMA:
        return True, (None, {
            "status": "failed",
            "incomplete": False,
            "code": "unsupported_receipt_version",
            "message": f"Unsupported receipt schema: {receipt.get('schema')!r}.",
        })
    if receipt.get("run_id") != run_id:
        return True, (None, {
            "status": "failed",
            "incomplete": False,
            "code": "corrupt_resume_receipt",
            "message": "Receipt run_id does not match cursor run_id.",
        })
    actual_digest = _canonical_json_digest(receipt)
    if actual_digest != expected_digest or receipt.get("digest") != expected_digest:
        return True, (None, {
            "status": "failed",
            "incomplete": False,
            "code": "corrupt_resume_receipt",
            "message": "Receipt digest mismatch; receipt or cursor was modified.",
        })
    stored_req = receipt.get("request")
    if (
        not isinstance(stored_req, dict)
        or receipt.get("request_digest") != request_digest
        or receipt.get("inventory_digests") != inventory_digests
        or stored_req != request_spec
    ):
        return True, (None, {
            "status": "failed",
            "incomplete": False,
            "code": "resume_request_mismatch",
            "message": "Audit root, layout, selectors, options, or desired inventories do not match the receipt.",
        })
    return False, None


class AuditService:
    def __init__(self, state_dir: Path, *, read_only: bool = False) -> None:
        self.state_dir = state_dir.expanduser().resolve()
        self.receipts_dir = self.state_dir / "receipts"
        self.store = EventStore(self.state_dir / "events.pb")
        self.projection = Projection(self.state_dir / "projection.sqlite3", read_only=read_only)
        if not read_only:
            self.projection.apply(self.store.events(after_sequence=self.projection.last_sequence))
        self._last_run_snapshots_by_id: dict[str, list[audit_pb2.RepositorySnapshot]] = {}
        self._last_run_id: str | None = None

    def close(self) -> None:
        self.projection.close()

    def run_findings(
        self,
        run_id: str | None = None,
        *,
        code: str | None = None,
        severity: str | None = None,
        limit: int = 1000,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int, bool]:
        """Return findings for a specific run (including incomplete runs) without consulting stale projections."""
        target_id = run_id or self._last_run_id
        if target_id and target_id in self._last_run_snapshots_by_id:
            return _snapshots_findings_dicts(
                self._last_run_snapshots_by_id[target_id],
                code=code,
                severity=severity,
                limit=limit,
                offset=offset,
            )
        if target_id:
            receipt_path = self.receipts_dir / f"{target_id}.json"
            if receipt_path.is_file() and not receipt_path.is_symlink():
                try:
                    data = json.loads(receipt_path.read_text(encoding="utf-8"))
                    obs = data.get("completed_observations") or {}
                    snapshots = [
                        ParseDict(entry["snapshot"], audit_pb2.RepositorySnapshot())
                        for _, entry in sorted(obs.items())
                        if isinstance(entry, dict) and isinstance(entry.get("snapshot"), dict)
                    ]
                    return _snapshots_findings_dicts(
                        snapshots, code=code, severity=severity, limit=limit, offset=offset
                    )
                except (OSError, UnicodeError, json.JSONDecodeError, ParseError, KeyError, TypeError, ValueError):
                    return [], 0, False
        return [], 0, False

    def _event_chain_anchor(self) -> tuple[int, str]:
        last_seq = 0
        last_hash = ""
        for event in self.store.events():
            last_seq = int(event.sequence)
            last_hash = str(event.event_hash)
        return last_seq, last_hash

    def _write_receipt_atomic(self, receipt: dict[str, Any]) -> str:
        run_id = str(receipt["run_id"])
        with _defer_signals():
            self.receipts_dir.mkdir(parents=True, exist_ok=True)
            digest = _canonical_json_digest(receipt)
            cursor = f"{run_id}:{digest}"
            receipt["digest"] = digest
            receipt["resume_cursor"] = cursor
            target = self.receipts_dir / f"{run_id}.json"
            encoded = (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode("utf-8")
            fd, tmp_name = tempfile.mkstemp(
                prefix=f".{run_id}.", suffix=".tmp", dir=str(self.receipts_dir)
            )
            tmp_path = Path(tmp_name)
            try:
                view = memoryview(encoded)
                while view:
                    written = os.write(fd, view)
                    view = view[written:]
                os.fsync(fd)
                os.close(fd)
                fd = -1
                os.replace(tmp_path, target)
            finally:
                if fd >= 0:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                if tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass
        return cursor

    def _load_and_validate_resume_receipt(
        self,
        cursor: str,
        request_spec: dict[str, Any],
        request_digest: str,
        inventory_digests: list[str],
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        raw = cursor.strip() if isinstance(cursor, str) else ""
        if not raw or "/" in raw or "\\" in raw or ".." in raw or Path(raw).is_absolute():
            return None, {
                "status": "failed",
                "incomplete": False,
                "code": "invalid_resume_cursor",
                "message": "Resume cursor is malformed or contains a filesystem path.",
            }
        parts = raw.split(":")
        if len(parts) != 2 or not _UUID_RE.fullmatch(parts[0]) or not _HEX64_RE.fullmatch(parts[1]):
            return None, {
                "status": "failed",
                "incomplete": False,
                "code": "invalid_resume_cursor",
                "message": "Resume cursor must have format <run_id>:<sha256>.",
            }
        run_id, expected_digest = parts
        try:
            receipts_root = self.receipts_dir.resolve()
            receipt_path = (self.receipts_dir / f"{run_id}.json").resolve()
        except OSError:
            return None, {
                "status": "failed",
                "incomplete": False,
                "code": "invalid_resume_cursor",
                "message": "Resume receipt path could not be resolved.",
            }
        if receipt_path.parent != receipts_root or (self.receipts_dir / f"{run_id}.json").is_symlink():
            return None, {
                "status": "failed",
                "incomplete": False,
                "code": "invalid_resume_cursor",
                "message": "Resume cursor escapes the configured receipts directory.",
            }
        if not receipt_path.is_file():
            return None, {
                "status": "failed",
                "incomplete": False,
                "code": "missing_resume_receipt",
                "message": f"No receipt found for run {run_id}.",
            }
        try:
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            return None, {
                "status": "failed",
                "incomplete": False,
                "code": "corrupt_resume_receipt",
                "message": "Resume receipt is not valid JSON.",
            }
        found, value = _resume_receipt_validation_errors(
            receipt,
            run_id,
            expected_digest,
            inventory_digests,
            request_digest,
            request_spec,
        )
        if found:
            assert value is not None
            return value
        try:
            anchor = receipt.get("event_chain_anchor") or {}
            anchor_seq = int(anchor.get("sequence", 0))
            anchor_hash = str(anchor.get("event_hash", ""))
            observed_events = list(self.store.events())
            if anchor_seq > len(observed_events):
                return None, {
                    "status": "failed",
                    "incomplete": False,
                    "code": "corrupt_event_anchor",
                    "message": "Event chain is shorter than receipt anchor sequence.",
                }
            if anchor_seq > 0 and observed_events[anchor_seq - 1].event_hash != anchor_hash:
                return None, {
                    "status": "failed",
                    "incomplete": False,
                    "code": "corrupt_event_anchor",
                    "message": "Event chain anchor hash does not match historical event store.",
                }
        except (CorruptEventStore, ValueError, TypeError) as exc:
            return None, {
                "status": "failed",
                "incomplete": False,
                "code": "corrupt_event_anchor",
                "message": str(exc),
            }
        return receipt, None

    def execute(
        self,
        command: AuditFleet | RebuildProjection | ObserveWorktrees,
        progress: Callable[[int, int, str], None] | None = None,
        *,
        budget_seconds: float | None = None,
        resume: str | None = None,
        cancel_event: Any = None,
        org_aliases: Sequence[str] = (),
    ) -> dict[str, Any]:
        if isinstance(command, RebuildProjection):
            count = self.projection.rebuild(self.store.events())
            return {"status": "rebuilt", "event_count": count}
        if isinstance(command, ObserveWorktrees):
            return self._observe_worktrees(command, progress)

        validated_budget = _validate_budget_seconds(budget_seconds)
        started = time.monotonic()
        deadline = (started + validated_budget) if validated_budget is not None else None
        bounded_mode = (
            validated_budget is not None or resume is not None or cancel_event is not None
        )

        root = command.root.expanduser().resolve()
        resolved_aliases = resolve_organization_aliases(
            root, (*command.org_aliases, *org_aliases)
        )
        serialized_aliases = {k: list(v) for k, v in resolved_aliases.items()}
        context: dict[str, Any] = {
            "root": str(root),
            "layout": command.layout,
            "organizations": list(command.organizations),
            "repositories": list(command.repositories),
            "excluded_repositories": list(command.excluded_repositories),
            "organization_aliases": serialized_aliases,
            "budget_seconds": validated_budget,
            "repository_count": 0,
        }

        loaded_inventories: tuple[DesiredInventory, ...] = ()
        if command.inventories:
            try:
                loaded_inventories = tuple(
                    load_desired_inventory(path) for path in command.inventories
                )
            except DesiredInventoryError as exc:
                raise ValueError(str(exc)) from exc
            organizations = [inv.organization.lower() for inv in loaded_inventories]
            if len(organizations) != len(set(organizations)):
                raise ValueError("only one desired inventory may govern an organization")

        inventory_specs = [
            {
                "path": str(Path(path).expanduser().resolve()),
                "inventory_id": inv.inventory_id,
                "organization": inv.organization,
                "digest": inv.digest,
            }
            for path, inv in zip(command.inventories, loaded_inventories, strict=True)
        ]
        inventory_digests = [inv.digest for inv in loaded_inventories]
        request_spec: dict[str, Any] = {
            "root": str(root),
            "layout": command.layout,
            "organizations": list(command.organizations),
            "repositories": list(command.repositories),
            "excluded_repositories": list(command.excluded_repositories),
            "check_registries": bool(command.check_registries),
            "inventories": inventory_specs,
        }
        if serialized_aliases:
            request_spec["organization_aliases"] = serialized_aliases
        request_digest = hashlib.sha256(
            json.dumps(request_spec, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()

        resumed_receipt: dict[str, Any] | None = None
        if resume is not None:
            resumed_receipt, resume_err = self._load_and_validate_resume_receipt(
                resume, request_spec, request_digest, inventory_digests
            )
            if resume_err is not None:
                return {**context, **resume_err}

        if resumed_receipt is not None and resumed_receipt.get("status") == "complete":
            run_id = str(resumed_receipt["run_id"])
            obs_map = resumed_receipt.get("completed_observations") or {}
            completed_snapshots = [
                ParseDict(entry["snapshot"], audit_pb2.RepositorySnapshot())
                for _, entry in sorted(obs_map.items())
                if isinstance(entry, dict) and isinstance(entry.get("snapshot"), dict)
            ]
            self._last_run_id = run_id
            self._last_run_snapshots_by_id[run_id] = completed_snapshots
            finding_count = sum(len(s.findings) for s in completed_snapshots)
            cov = dict(resumed_receipt.get("coverage") or {})
            timings_saved = dict(resumed_receipt.get("timings") or {})
            repo_timings = list(timings_saved.get("repositories") or [])
            inline_timings = repo_timings[:_INLINE_TIMING_SAMPLE_LIMIT]
            truncated_timings = len(repo_timings) > _INLINE_TIMING_SAMPLE_LIMIT
            return {
                "status": "complete",
                "incomplete": False,
                "resumed": True,
                "already_complete": True,
                "run_id": run_id,
                "attempt_id": str(resumed_receipt.get("attempt_id", "")),
                "root": str(root),
                "layout": str(command.layout),
                "organization_aliases": serialized_aliases,
                "budget_seconds": validated_budget,
                "repository_count": len(completed_snapshots),
                "finding_count": finding_count,
                "duration_ms": int(timings_saved.get("total_ms", 0)),
                "scanned": int(cov.get("scanned", len(completed_snapshots))),
                "total": cov.get("total", len(completed_snapshots)),
                "skipped": 0,
                "timed_out": 0,
                "discovery_complete": True,
                "unfinished_phases": [],
                "coverage": cov,
                "resume_cursor": str(resumed_receipt["resume_cursor"]),
                "cursor": str(resumed_receipt["resume_cursor"]),
                "receipt_path": str(self.receipts_dir / f"{run_id}.json"),
                "timings": {
                    **timings_saved,
                    "repositories": inline_timings,
                    "repositories_total": len(repo_timings),
                    "repositories_truncated": truncated_timings,
                    "truncated": truncated_timings,
                },
            }

        run_id = str(resumed_receipt["run_id"]) if resumed_receipt is not None else str(uuid.uuid4())
        attempt_id = str(uuid.uuid4())
        attempt_count = int(resumed_receipt.get("attempt_count", 0)) + 1 if resumed_receipt else 1
        now_unix = int(time.time())
        created_at_unix = int(resumed_receipt.get("created_at_unix", now_unix)) if resumed_receipt else now_unix

        if resumed_receipt is not None:
            anchor = dict(resumed_receipt.get("event_chain_anchor") or {})
            anchor_seq = int(anchor.get("sequence", 0))
            anchor_hash = str(anchor.get("event_hash", ""))
            run_started_emitted = bool(anchor.get("run_started_emitted", False))
        else:
            anchor_seq, anchor_hash = self._event_chain_anchor()
            run_started_emitted = False

        required_post_phases = ["shared_stash", "fleet_findings"]
        if loaded_inventories:
            required_post_phases.append("desired_inventory")

        completed_observations: dict[str, dict[str, Any]] = {}
        prior_timings: dict[str, Any] = {}
        if resumed_receipt is not None:
            raw_obs = resumed_receipt.get("completed_observations") or {}
            for repo_id, entry in raw_obs.items():
                if isinstance(entry, dict) and entry.get("outcome") in {"completed", "probe_failed"}:
                    try:
                        ParseDict(entry["snapshot"], audit_pb2.RepositorySnapshot())
                    except (ParseError, KeyError, TypeError, ValueError):
                        return {
                            **context,
                            "status": "failed",
                            "incomplete": False,
                            "code": "corrupt_resume_receipt",
                            "message": f"Corrupt snapshot for {repo_id} in receipt.",
                        }
                    completed_observations[str(repo_id)] = dict(entry)
            prior_timings = dict(resumed_receipt.get("timings") or {})

        discovery_complete = bool(resumed_receipt.get("discovery_complete", False)) if resumed_receipt else False
        unfinished_phases = (
            list(resumed_receipt.get("unfinished_phases") or [])
            if resumed_receipt is not None
            else ["discovery", "repository_probes", *required_post_phases]
        )
        timed_out_phases: list[str] = []
        discovery_ms = int(prior_timings.get("discovery_ms", 0))
        repository_probes_ms = int(prior_timings.get("repository_probes_ms", 0))
        shared_stash_ms = int(prior_timings.get("shared_stash_ms", 0))
        fleet_findings_ms = int(prior_timings.get("fleet_findings_ms", 0))
        desired_inventory_ms = int(prior_timings.get("desired_inventory_ms", 0))
        repo_timing_by_id: dict[str, dict[str, Any]] = {
            str(entry["repository_id"]): dict(entry)
            for entry in (prior_timings.get("repositories") or [])
            if isinstance(entry, dict) and "repository_id" in entry
        }

        def _build_and_save_receipt(
            status_val: str,
            disc_complete: bool,
            selected_list: list[tuple[str, Path]],
            sel_digest: str,
            unfinished: list[str],
            timed_out_count: int,
            skipped_count: int,
        ) -> tuple[dict[str, Any], str]:
            # Desired-inventory reconciliation adds synthetic observations for
            # expected repositories that are absent locally; they were never
            # selected or probed, so they must not inflate `scanned` past `total`.
            if disc_complete:
                selected_ids = {rid for rid, _ in selected_list}
                scanned_val = sum(1 for rid in completed_observations if rid in selected_ids)
            else:
                scanned_val = len(completed_observations)
            inventory_only_val = len(completed_observations) - scanned_val
            total_val = len(selected_list) if disc_complete else None
            pending_ids = (
                [rid for rid, _ in selected_list if rid not in completed_observations]
                if disc_complete
                else []
            )
            total_elapsed_ms = max(0, round((time.monotonic() - started) * 1000))
            post_ms = shared_stash_ms + fleet_findings_ms + desired_inventory_ms
            ordered_repo_timings = [
                repo_timing_by_id[rid]
                for rid in sorted(repo_timing_by_id.keys())
            ]
            cov_dict = {
                "status": status_val,
                "incomplete": status_val != "complete",
                "scanned": scanned_val,
                "inventory_only": inventory_only_val,
                "total": total_val,
                "skipped": skipped_count if disc_complete else 0,
                "timed_out": timed_out_count,
                "discovery_complete": disc_complete,
                "unfinished_phases": list(unfinished),
            }
            receipt_obj: dict[str, Any] = {
                "schema": _RECEIPT_SCHEMA,
                "run_id": run_id,
                "attempt_id": attempt_id,
                "attempt_count": attempt_count,
                "status": status_val,
                "incomplete": status_val != "complete",
                "created_at_unix": created_at_unix,
                "updated_at_unix": int(time.time()),
                "request": request_spec,
                "request_digest": request_digest,
                "inventory_digests": inventory_digests,
                "event_chain_anchor": {
                    "sequence": anchor_seq,
                    "event_hash": anchor_hash,
                    "run_started_emitted": run_started_emitted,
                },
                "discovery_complete": disc_complete,
                "selected_repositories": [
                    {"repository_id": rid, "path": str(p)} for rid, p in selected_list
                ],
                "selection_digest": sel_digest,
                "completed_observations": completed_observations,
                "pending_repositories": pending_ids,
                "unfinished_phases": list(unfinished),
                "coverage": cov_dict,
                "timings": {
                    "total_ms": total_elapsed_ms,
                    "discovery_ms": discovery_ms,
                    "repository_probes_ms": repository_probes_ms,
                    "post_processing_ms": post_ms,
                    "shared_stash_ms": shared_stash_ms,
                    "fleet_findings_ms": fleet_findings_ms,
                    "desired_inventory_ms": desired_inventory_ms,
                    "timed_out_phases": list(timed_out_phases),
                    "repositories": ordered_repo_timings,
                },
            }
            cursor_val = self._write_receipt_atomic(receipt_obj)
            return receipt_obj, cursor_val

        selected_items: list[tuple[str, Path]] = []
        selection_digest = ""

        # Write initial incomplete receipt before probing/discovery
        _build_and_save_receipt(
            "incomplete",
            discovery_complete,
            selected_items,
            selection_digest,
            unfinished_phases,
            0,
            0,
        )

        # Phase 1: Candidate discovery
        disc_start = time.monotonic()
        try:
            if bounded_mode:
                candidates = run_in_process_group(
                    _active_discover_fn(),
                    root,
                    command.organizations,
                    command.repositories,
                    command.excluded_repositories,
                    command.layout,
                    strict=True,
                    deadline=deadline,
                    cancel_event=cancel_event,
                )
            else:
                candidates = admit_audit_repositories(
                    root,
                    command.organizations,
                    command.repositories,
                    command.excluded_repositories,
                    command.layout,
                )
        except RootAdmissionError as error:
            discovery_ms += max(0, round((time.monotonic() - disc_start) * 1000))
            result = {
                **context,
                "status": "failed",
                "incomplete": False,
                "code": error.code,
                "path": str(error.path),
            }
            if error.code == "unsupported_root":
                result["canonical_invocation"] = canonical_fleet_invocation(root)
            return result
        except (ProbeTimeoutError, ProbeCancelledError) as exc:
            discovery_ms += max(0, round((time.monotonic() - disc_start) * 1000))
            is_cancel = isinstance(exc, ProbeCancelledError) or _is_cancelled(cancel_event)
            status_str = "cancelled" if is_cancel else "incomplete"
            if "discovery" not in timed_out_phases:
                timed_out_phases.append("discovery")
            receipt_obj, cursor_str = _build_and_save_receipt(
                status_str,
                False,
                [],
                "",
                unfinished_phases,
                0,
                0,
            )
            self._last_run_id = run_id
            self._last_run_snapshots_by_id[run_id] = []
            return self._format_audit_response(
                receipt_obj,
                cursor_str,
                [],
                resumed=resumed_receipt is not None,
                budget_seconds=validated_budget,
            )

        discovery_ms += max(0, round((time.monotonic() - disc_start) * 1000))

        if not candidates:
            filtered = bool(
                command.organizations or command.repositories or command.excluded_repositories
            )
            status_empty = "empty_selection" if filtered else "failed"
            code_empty = "empty_selection" if filtered else "zero_coverage"
            return {
                **context,
                "status": status_empty,
                "incomplete": False,
                "code": code_empty,
                "scanned": 0,
                "total": 0 if filtered else None,
                "skipped": 0,
                "timed_out": 0,
                "discovery_complete": True,
                "unfinished_phases": [],
            }

        selected_items = [
            (repository_identifier(path.absolute(), root), path.absolute())
            for path in candidates
        ]
        selection_digest = hashlib.sha256(
            json.dumps(
                [{"repository_id": rid, "path": str(p)} for rid, p in selected_items],
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()

        if (
            resumed_receipt is not None
            and resumed_receipt.get("discovery_complete")
            and resumed_receipt.get("selection_digest") != selection_digest
        ):
            return {
                **context,
                "status": "failed",
                "incomplete": False,
                "code": "resume_selection_mismatch",
                "message": "Discovered repository selection changed since the partial receipt was recorded.",
            }

        discovery_complete = True
        if "discovery" in unfinished_phases:
            unfinished_phases.remove("discovery")

        if not run_started_emitted:
            with _defer_signals():
                start_event = audit_pb2.AuditEvent(
                    stream_id=run_id,
                    run_started=audit_pb2.AuditRunStarted(run_id=run_id, root=str(root)),
                )
                appended = self.store.append([start_event])
                self.projection.apply(appended)
                anchor_seq = int(appended[-1].sequence)
                anchor_hash = str(appended[-1].event_hash)
                run_started_emitted = True

        pending_items = [
            (rid, path)
            for rid, path in selected_items
            if rid not in completed_observations
        ]
        _build_and_save_receipt(
            "incomplete",
            True,
            selected_items,
            selection_digest,
            unfinished_phases,
            0,
            len(pending_items),
        )
        if progress is not None:
            progress(len(completed_observations), len(selected_items), "discovery")

        # Phase 2: Per-repository admission and probing
        probes_start = time.monotonic()
        admission_error: RootAdmissionError | None = None
        timed_out_repo_ids: set[str] = set()

        if pending_items:
            effective_workers = resolve_effective_workers(command.workers)
            if not bounded_mode:
                with ThreadPoolExecutor(max_workers=effective_workers) as pool:
                    futures = {
                        pool.submit(
                            _inspect_or_failure, path, root, command.check_registries
                        ): (rid, path, time.monotonic())
                        for rid, path in pending_items
                    }
                    for future in as_completed(futures):
                        rid, path, item_started = futures[future]
                        snapshot, metadata = future.result()
                        dur_ms = max(0, round((time.monotonic() - item_started) * 1000))
                        outcome = (
                            "probe_failed"
                            if any(f.code == "PROBE_FAILED" for f in snapshot.findings)
                            else "completed"
                        )
                        completed_observations[rid] = {
                            "repository_id": rid,
                            "path": str(path),
                            "observed_at_unix": int(time.time()),
                            "duration_ms": dur_ms,
                            "outcome": outcome,
                            "checkout_metadata": [metadata[0], bool(metadata[1])],
                            "snapshot": MessageToDict(snapshot, preserving_proto_field_name=True),
                        }
                        repo_timing_by_id[rid] = {
                            "repository_id": rid,
                            "path": str(path),
                            "duration_ms": dur_ms,
                            "outcome": outcome,
                        }
                        remaining_unattempted = max(
                            0,
                            len(selected_items)
                            - len(completed_observations)
                            - len(timed_out_repo_ids),
                        )
                        _build_and_save_receipt(
                            "incomplete",
                            True,
                            selected_items,
                            selection_digest,
                            unfinished_phases,
                            len(timed_out_repo_ids),
                            remaining_unattempted,
                        )
                        if progress is not None:
                            progress(len(completed_observations), len(selected_items), rid)
            else:
                def _worker_task(item: tuple[str, Path]) -> tuple[bytes, tuple[str, bool], str]:
                    _, repo_path = item
                    return _admit_and_inspect_serialized(
                        repo_path, root, command.check_registries
                    )

                def _on_repo_result(
                    item: tuple[str, Path],
                    outcome_kind: str,
                    payload: Any,
                    dur_ms: int,
                ) -> None:
                    nonlocal admission_error
                    rid, repo_path = item
                    if outcome_kind == "failed":
                        if isinstance(payload, RootAdmissionError):
                            admission_error = payload
                            return
                        snap = audit_pb2.RepositorySnapshot(
                            repository_id=rid, path=str(repo_path)
                        )
                        snap.findings.append(
                            finding(
                                "PROBE_FAILED",
                                audit_pb2.SEVERITY_CRITICAL,
                                "Repository inspection failed.",
                                {
                                    "error_type": type(payload).__name__,
                                    "detail": str(payload)[:500],
                                },
                            )
                        )
                        meta = ("", False)
                        obs_outcome = "probe_failed"
                    elif outcome_kind == "completed":
                        snap_bytes, meta, obs_outcome = payload
                        snap = audit_pb2.RepositorySnapshot()
                        snap.ParseFromString(snap_bytes)
                    else:
                        timed_out_repo_ids.add(rid)
                        repo_timing_by_id[rid] = {
                            "repository_id": rid,
                            "path": str(repo_path),
                            "duration_ms": dur_ms,
                            "outcome": outcome_kind,
                        }
                        return

                    completed_observations[rid] = {
                        "repository_id": rid,
                        "path": str(repo_path),
                        "observed_at_unix": int(time.time()),
                        "duration_ms": dur_ms,
                        "outcome": obs_outcome,
                        "checkout_metadata": [meta[0], bool(meta[1])],
                        "snapshot": MessageToDict(snap, preserving_proto_field_name=True),
                    }
                    repo_timing_by_id[rid] = {
                        "repository_id": rid,
                        "path": str(repo_path),
                        "duration_ms": dur_ms,
                        "outcome": obs_outcome,
                    }
                    remaining_unattempted = max(
                        0,
                        len(selected_items)
                        - len(completed_observations)
                        - len(timed_out_repo_ids),
                    )
                    _build_and_save_receipt(
                        "incomplete",
                        True,
                        selected_items,
                        selection_digest,
                        unfinished_phases,
                        len(timed_out_repo_ids),
                        remaining_unattempted,
                    )
                    if progress is not None:
                        progress(len(completed_observations), len(selected_items), rid)

                stop_reason, unstarted = run_pool_in_process_groups(
                    pending_items,
                    _worker_task,
                    max_workers=effective_workers,
                    deadline=deadline,
                    cancel_event=cancel_event,
                    on_result=_on_repo_result,
                )
                repository_probes_ms += max(
                    0, round((time.monotonic() - probes_start) * 1000)
                )
                if admission_error is not None:
                    result = {
                        **context,
                        "status": "failed",
                        "incomplete": False,
                        "code": admission_error.code,
                        "path": str(admission_error.path),
                    }
                    if admission_error.code == "unsupported_root":
                        result["canonical_invocation"] = canonical_fleet_invocation(root)
                    return result

                if stop_reason != "complete" or timed_out_repo_ids or unstarted:
                    if "repository_probes" not in timed_out_phases:
                        timed_out_phases.append("repository_probes")
                    is_cancel = stop_reason == "cancelled" or _is_cancelled(cancel_event)
                    status_partial = "cancelled" if is_cancel else "incomplete"
                    skipped_count = max(
                        0,
                        len(selected_items)
                        - len(completed_observations)
                        - len(timed_out_repo_ids),
                    )
                    receipt_obj, cursor_str = _build_and_save_receipt(
                        status_partial,
                        True,
                        selected_items,
                        selection_digest,
                        unfinished_phases,
                        len(timed_out_repo_ids),
                        skipped_count,
                    )
                    partial_snapshots = self._snapshots_from_observations(completed_observations)
                    self._last_run_id = run_id
                    self._last_run_snapshots_by_id[run_id] = partial_snapshots
                    return self._format_audit_response(
                        receipt_obj,
                        cursor_str,
                        partial_snapshots,
                        resumed=resumed_receipt is not None,
                        budget_seconds=validated_budget,
                    )
        else:
            repository_probes_ms += max(
                0, round((time.monotonic() - probes_start) * 1000)
            )

        if not bounded_mode:
            repository_probes_ms += max(
                0, round((time.monotonic() - probes_start) * 1000)
            )

        if "repository_probes" in unfinished_phases:
            unfinished_phases.remove("repository_probes")

        # Reconstruct snapshots for fleet-wide post-processing phases
        snapshots: list[audit_pb2.RepositorySnapshot] = []
        checkout_metadata_by_path: dict[str, tuple[str, bool]] = {}
        for rid, _ in selected_items:
            entry = completed_observations[rid]
            snap = ParseDict(entry["snapshot"], audit_pb2.RepositorySnapshot())
            snapshots.append(snap)
            raw_meta = entry.get("checkout_metadata") or ["", False]
            if snap.path:
                checkout_metadata_by_path[snap.path] = (str(raw_meta[0]), bool(raw_meta[1]))

        # Phase 3a: shared_stash
        if "shared_stash" in unfinished_phases:
            stash_start = time.monotonic()
            try:
                all_paths = [path for _, path in selected_items]
                if bounded_mode:
                    serialized_stash = run_in_process_group(
                        _shared_stash_serialized,
                        all_paths,
                        deadline=deadline,
                        cancel_event=cancel_event,
                    )
                    stash_findings: dict[Path, audit_pb2.Finding] = {}
                    for path_str, raw_finding in serialized_stash.items():
                        f_msg = audit_pb2.Finding()
                        f_msg.ParseFromString(raw_finding)
                        stash_findings[Path(path_str).absolute()] = f_msg
                else:
                    stash_findings = shared_stash_findings(all_paths)
            except (ProbeTimeoutError, ProbeCancelledError) as exc:
                shared_stash_ms += max(
                    0, round((time.monotonic() - stash_start) * 1000)
                )
                if "shared_stash" not in timed_out_phases:
                    timed_out_phases.append("shared_stash")
                is_cancel = isinstance(exc, ProbeCancelledError) or _is_cancelled(cancel_event)
                status_partial = "cancelled" if is_cancel else "incomplete"
                receipt_obj, cursor_str = _build_and_save_receipt(
                    status_partial,
                    True,
                    selected_items,
                    selection_digest,
                    unfinished_phases,
                    0,
                    0,
                )
                self._last_run_id = run_id
                self._last_run_snapshots_by_id[run_id] = snapshots
                return self._format_audit_response(
                    receipt_obj,
                    cursor_str,
                    snapshots,
                    resumed=resumed_receipt is not None,
                    budget_seconds=validated_budget,
                )
            shared_stash_ms += max(0, round((time.monotonic() - stash_start) * 1000))
            for snapshot in snapshots:
                stash_finding = stash_findings.get(Path(snapshot.path).absolute())
                if stash_finding is not None and not any(
                    existing.code == "STASHED_CHANGES" for existing in snapshot.findings
                ):
                    snapshot.findings.append(stash_finding)
                completed_observations[snapshot.repository_id]["snapshot"] = MessageToDict(
                    snapshot, preserving_proto_field_name=True
                )
            unfinished_phases.remove("shared_stash")

        # Phase 3b: fleet_findings
        if "fleet_findings" in unfinished_phases:
            fleet_start = time.monotonic()
            if _is_cancelled(cancel_event) or (
                deadline is not None and time.monotonic() >= deadline
            ):
                if "fleet_findings" not in timed_out_phases:
                    timed_out_phases.append("fleet_findings")
                status_partial = "cancelled" if _is_cancelled(cancel_event) else "incomplete"
                receipt_obj, cursor_str = _build_and_save_receipt(
                    status_partial,
                    True,
                    selected_items,
                    selection_digest,
                    unfinished_phases,
                    0,
                    0,
                )
                self._last_run_id = run_id
                self._last_run_snapshots_by_id[run_id] = snapshots
                return self._format_audit_response(
                    receipt_obj,
                    cursor_str,
                    snapshots,
                    resumed=resumed_receipt is not None,
                    budget_seconds=validated_budget,
                )
            apply_fleet_findings(
                snapshots,
                checkout_metadata_by_path,
                organization_aliases=resolved_aliases,
            )
            snapshots.sort(key=lambda item: item.repository_id)
            for snapshot in snapshots:
                if snapshot.repository_id in completed_observations:
                    completed_observations[snapshot.repository_id]["snapshot"] = MessageToDict(
                        snapshot, preserving_proto_field_name=True
                    )
            fleet_findings_ms += max(0, round((time.monotonic() - fleet_start) * 1000))
            unfinished_phases.remove("fleet_findings")

        # Phase 3c: desired_inventory
        if "desired_inventory" in unfinished_phases:
            inv_start = time.monotonic()
            if _is_cancelled(cancel_event) or (
                deadline is not None and time.monotonic() >= deadline
            ):
                if "desired_inventory" not in timed_out_phases:
                    timed_out_phases.append("desired_inventory")
                status_partial = "cancelled" if _is_cancelled(cancel_event) else "incomplete"
                receipt_obj, cursor_str = _build_and_save_receipt(
                    status_partial,
                    True,
                    selected_items,
                    selection_digest,
                    unfinished_phases,
                    0,
                    0,
                )
                self._last_run_id = run_id
                self._last_run_snapshots_by_id[run_id] = snapshots
                return self._format_audit_response(
                    receipt_obj,
                    cursor_str,
                    snapshots,
                    resumed=resumed_receipt is not None,
                    budget_seconds=validated_budget,
                )
            snapshots = reconcile_local_inventory(loaded_inventories, snapshots)
            for snapshot in snapshots:
                completed_observations.setdefault(
                    snapshot.repository_id,
                    {
                        "repository_id": snapshot.repository_id,
                        "path": snapshot.path,
                        "observed_at_unix": int(time.time()),
                        "duration_ms": 0,
                        "outcome": "completed",
                        "checkout_metadata": ["", False],
                    },
                )["snapshot"] = MessageToDict(snapshot, preserving_proto_field_name=True)
            desired_inventory_ms += max(0, round((time.monotonic() - inv_start) * 1000))
            unfinished_phases.remove("desired_inventory")

        snapshots.sort(key=lambda item: item.repository_id)
        finding_count = sum(len(snapshot.findings) for snapshot in snapshots)
        duration_ms = max(0, round((time.monotonic() - started) * 1000))

        with _defer_signals():
            events = [
                audit_pb2.AuditEvent(
                    stream_id=run_id,
                    repository_audited=audit_pb2.RepositoryAudited(
                        run_id=run_id, snapshot=snapshot
                    ),
                )
                for snapshot in snapshots
            ]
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
            appended_final = self.store.append(events)
            self.projection.apply(appended_final)
            anchor_seq = int(appended_final[-1].sequence)
            anchor_hash = str(appended_final[-1].event_hash)
            receipt_obj, cursor_str = _build_and_save_receipt(
                "complete",
                True,
                selected_items,
                selection_digest,
                [],
                0,
                0,
            )

        self._last_run_id = run_id
        self._last_run_snapshots_by_id[run_id] = snapshots
        return self._format_audit_response(
            receipt_obj,
            cursor_str,
            snapshots,
            resumed=resumed_receipt is not None,
            duration_override_ms=duration_ms,
            budget_seconds=validated_budget,
        )

    def _snapshots_from_observations(
        self, observations: dict[str, dict[str, Any]]
    ) -> list[audit_pb2.RepositorySnapshot]:
        result: list[audit_pb2.RepositorySnapshot] = []
        for rid in sorted(observations.keys()):
            entry = observations[rid]
            if isinstance(entry, dict) and isinstance(entry.get("snapshot"), dict):
                result.append(ParseDict(entry["snapshot"], audit_pb2.RepositorySnapshot()))
        return result

    def _format_audit_response(
        self,
        receipt: dict[str, Any],
        cursor: str,
        snapshots: list[audit_pb2.RepositorySnapshot],
        *,
        resumed: bool = False,
        duration_override_ms: int | None = None,
        budget_seconds: float | None = None,
    ) -> dict[str, Any]:
        run_id = str(receipt["run_id"])
        status_str = str(receipt["status"])
        cov = dict(receipt["coverage"])
        timings = dict(receipt["timings"])
        all_repo_timings = list(timings.get("repositories") or [])
        inline_sample = all_repo_timings[:_INLINE_TIMING_SAMPLE_LIMIT]
        truncated_timings = len(all_repo_timings) > _INLINE_TIMING_SAMPLE_LIMIT
        finding_count = sum(len(s.findings) for s in snapshots)
        duration_ms = (
            duration_override_ms
            if duration_override_ms is not None
            else int(timings.get("total_ms", 0))
        )
        req_obj = dict(receipt.get("request") or {})
        raw_aliases = req_obj.get("organization_aliases")
        aliases_out = dict(raw_aliases) if isinstance(raw_aliases, dict) else {}
        if os.environ.get("URTLOG_STATE_DIR"):
            record_diagit_snapshots(
                snapshots,
                observed_at=str(receipt.get("completed_at") or receipt.get("updated_at") or "") or None,
            )
        return {
            "status": status_str,
            "incomplete": status_str != "complete",
            "resumed": resumed,
            "run_id": run_id,
            "attempt_id": str(receipt["attempt_id"]),
            "root": str(req_obj["root"]),
            "layout": str(req_obj.get("layout", "auto")),
            "organization_aliases": aliases_out,
            "budget_seconds": budget_seconds,
            "repository_count": len(snapshots),
            "finding_count": finding_count,
            "duration_ms": duration_ms,
            "scanned": cov["scanned"],
            "total": cov["total"],
            "skipped": cov["skipped"],
            "timed_out": cov["timed_out"],
            "discovery_complete": cov["discovery_complete"],
            "unfinished_phases": list(cov["unfinished_phases"]),
            "coverage": cov,
            "resume_cursor": cursor,
            "cursor": cursor,
            "receipt_path": str(self.receipts_dir / f"{run_id}.json"),
            "timings": {
                **timings,
                "total_ms": duration_ms,
                "repositories": inline_sample,
                "repositories_total": len(all_repo_timings),
                "repositories_truncated": truncated_timings,
                "truncated": truncated_timings,
            },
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
        worker_budget = resolve_effective_workers(command.workers)
        repository_workers = max(1, min(worker_budget, len(discoveries)))
        # Each active repository gets a share of the caller's Git probe budget.
        checkout_workers = worker_budget // repository_workers
        with ThreadPoolExecutor(max_workers=repository_workers) as pool:
            futures = {
                pool.submit(
                    _worktrees_or_empty, discovery.path, discovery.repository_id,
                    workers=checkout_workers,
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

    def _read_partial_receipts(self) -> tuple[dict[str, Any], ...]:
        """Load non-complete audit receipts read-only without mutating state."""
        if not self.receipts_dir.is_dir() or self.receipts_dir.is_symlink():
            return ()
        receipts_root = self.receipts_dir.resolve()
        items: list[dict[str, Any]] = []
        for path in sorted(self.receipts_dir.glob("*.json")):
            if path.is_symlink() or not path.is_file():
                continue
            try:
                if path.resolve().parent != receipts_root:
                    continue
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                continue
            if not isinstance(data, dict):
                continue
            if data.get("schema", _RECEIPT_SCHEMA) != _RECEIPT_SCHEMA:
                continue
            is_incomplete = bool(data.get("incomplete", data.get("status") != "complete"))
            if is_incomplete:
                items.append(data)
        return tuple(items)

    def query(
        self, query: FleetSummary | RepositoryReport | Findings | WorktreeReport | WindowComparison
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
        if isinstance(query, WindowComparison):
            return self.projection.window_comparison(
                query.since,
                query.until,
                repositories=query.repositories,
                root=query.root,
                partial_receipts=self._read_partial_receipts(),
            )
        return self.projection.repository(query.repository_id)
