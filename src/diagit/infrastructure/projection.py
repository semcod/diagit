"""Disposable SQLite read model projected from protobuf events."""

from __future__ import annotations

import fnmatch
import json
import sqlite3
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from google.protobuf.json_format import MessageToDict, ParseDict

from diagit.diagnostics import registry
from diagit.v1 import audit_pb2

_SCHEMA = """
CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY, root TEXT NOT NULL, started_at TEXT NOT NULL,
  completed_at TEXT, repository_count INTEGER, finding_count INTEGER, duration_ms INTEGER
);
CREATE TABLE IF NOT EXISTS repositories (
  run_id TEXT NOT NULL, repository_id TEXT NOT NULL, path TEXT NOT NULL,
  branch TEXT NOT NULL, head_sha TEXT NOT NULL, dirty INTEGER NOT NULL,
  ahead INTEGER NOT NULL, behind INTEGER NOT NULL, finding_count INTEGER NOT NULL,
  snapshot_json TEXT NOT NULL, PRIMARY KEY (run_id, repository_id)
);
CREATE TABLE IF NOT EXISTS findings (
  run_id TEXT NOT NULL, repository_id TEXT NOT NULL, code TEXT NOT NULL,
  severity INTEGER NOT NULL, message TEXT NOT NULL, fingerprint TEXT NOT NULL,
  evidence_json TEXT NOT NULL, diagnostic_id TEXT NOT NULL DEFAULT '',
  category TEXT NOT NULL DEFAULT '', error_class TEXT NOT NULL DEFAULT '',
  retryable INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS findings_run_idx ON findings(run_id, severity, code);
CREATE TABLE IF NOT EXISTS organization_runs (
  run_id TEXT PRIMARY KEY, organization TEXT NOT NULL, started_at TEXT NOT NULL,
  completed_at TEXT, repository_count INTEGER, finding_count INTEGER, duration_ms INTEGER
);
CREATE TABLE IF NOT EXISTS remote_repositories (
  run_id TEXT NOT NULL, repository_id TEXT NOT NULL, default_branch TEXT NOT NULL,
  branch_count INTEGER NOT NULL, open_pr_count INTEGER NOT NULL, finding_count INTEGER NOT NULL,
  snapshot_json TEXT NOT NULL, PRIMARY KEY (run_id, repository_id)
);
CREATE TABLE IF NOT EXISTS control_plans (
  plan_id TEXT PRIMARY KEY, organization TEXT NOT NULL, generated_at TEXT NOT NULL,
  digest TEXT NOT NULL, status TEXT NOT NULL, plan_json TEXT NOT NULL,
  grant_id TEXT, receipts_json TEXT
);
CREATE TABLE IF NOT EXISTS worktrees (
  repository_id TEXT NOT NULL, path TEXT NOT NULL, run_id TEXT NOT NULL,
  branch TEXT NOT NULL, head_sha TEXT NOT NULL, present INTEGER NOT NULL,
  dirty INTEGER NOT NULL, changed_files INTEGER NOT NULL, untracked_files INTEGER NOT NULL,
  ahead INTEGER NOT NULL, behind INTEGER NOT NULL, last_commit_unix INTEGER NOT NULL,
  writer INTEGER NOT NULL, ticket_ref TEXT NOT NULL, observed_at TEXT NOT NULL,
  PRIMARY KEY (repository_id, path)
);
CREATE INDEX IF NOT EXISTS worktrees_activity_idx ON worktrees(dirty, last_commit_unix);
CREATE TABLE IF NOT EXISTS forge_account_twins (
  provider TEXT NOT NULL, instance_id TEXT NOT NULL, observed_at TEXT NOT NULL,
  map_hash TEXT NOT NULL, complete INTEGER NOT NULL, repository_count INTEGER NOT NULL,
  scope_count INTEGER NOT NULL, snapshot_json TEXT NOT NULL,
  PRIMARY KEY (provider, instance_id)
);
"""


def _window_merge_receipts(
    raw_root_filter: str | None,
    receipt_by_run: dict[str, dict[str, Any]],
    root_filter: str | None,
    runs_by_id: dict[str, dict[str, Any]],
    total_matching_root_runs: int,
) -> int:
    for run_id_val, receipt_meta in receipt_by_run.items():
        if run_id_val in runs_by_id:
            continue
        receipt_root = str((receipt_meta.get("request") or {}).get("root") or "")
        if raw_root_filter is not None and receipt_root not in {raw_root_filter, root_filter}:
            continue
        total_matching_root_runs += 1
        created_unix = receipt_meta.get("created_at_unix")
        updated_unix = receipt_meta.get("updated_at_unix", created_unix)
        if not isinstance(created_unix, int | float):
            continue
        started_dt = datetime.fromtimestamp(float(created_unix), tz=UTC)
        updated_dt = (
            datetime.fromtimestamp(float(updated_unix), tz=UTC)
            if isinstance(updated_unix, int | float)
            else started_dt
        )
        runs_by_id[run_id_val] = {
            "rowid": 0,
            "run_id": run_id_val,
            "root": receipt_root,
            "started_dt": started_dt,
            "started_at": _format_utc_timestamp(started_dt),
            "completed_dt": None,
            "completed_at": None,
            "updated_dt": updated_dt,
            "incomplete": True,
            "repository_count": len(receipt_meta.get("completed_observations") or {}),
            "finding_count": None,
            "duration_ms": (receipt_meta.get("timings") or {}).get("total_ms"),
            "receipt": receipt_meta,
            "source": "receipt",
        }
    return total_matching_root_runs


def _window_classify_runs(
    runs_by_id: dict[str, dict[str, Any]], since_dt: datetime, until_dt: datetime
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    baselines: list[dict[str, Any]] = []
    in_window_complete: list[dict[str, Any]] = []
    in_window_incomplete: list[dict[str, Any]] = []

    for entry in runs_by_id.values():
        completed_dt = entry["completed_dt"]
        if not entry["incomplete"] and completed_dt is not None:
            if completed_dt < since_dt:
                baselines.append(entry)
            elif since_dt <= completed_dt <= until_dt:
                in_window_complete.append(entry)
        else:
            eff_dt = entry["updated_dt"] or entry["started_dt"]
            if (since_dt <= entry["started_dt"] <= until_dt) or (
                since_dt <= eff_dt <= until_dt
            ):
                in_window_incomplete.append(entry)
    return baselines, in_window_complete, in_window_incomplete


def _window_select_observation(
    in_window_all: list[dict[str, Any]],
    selectors: tuple[str, ...],
    self: Any,
    baselines: list[dict[str, Any]],
) -> tuple[
    dict[str, Any] | None,
    list[dict[str, Any]],
    list[str],
    list[dict[str, Any]],
    list[str],
    dict[str, Any] | None,
]:
    observation = in_window_all[-1] if in_window_all else None

    obs_repos, obs_findings = (
        self._run_scoped_state(observation, selectors) if observation is not None else ([], [])
    )
    # A narrower or different-scope audit that happens to finish last before
    # `since` must not hide the newest baseline covering the same repositories.
    baseline = self._select_window_baseline(baselines, selectors, obs_repos)
    baseline_repos, baseline_findings = (
        self._run_scoped_state(baseline, selectors) if baseline is not None else ([], [])
    )
    return baseline, baseline_findings, baseline_repos, obs_findings, obs_repos, observation


def _window_repository_diff(
    baseline: dict[str, Any] | None,
    baseline_repos: list[str],
    obs_repos: list[str],
    observation: dict[str, Any] | None,
) -> tuple[list[str], list[str], list[str]]:
    shared_repos = sorted(set(baseline_repos) & set(obs_repos)) if (baseline and observation) else []
    missing_in_obs = (
        sorted(set(baseline_repos) - set(obs_repos)) if (baseline and observation) else []
    )
    added_in_obs = (
        sorted(set(obs_repos) - set(baseline_repos)) if (baseline and observation) else []
    )
    return added_in_obs, missing_in_obs, shared_repos


def _window_runs(
    partial_receipts: Sequence[dict[str, Any]],
    raw_root_filter: str | None,
    root_filter: str | None,
    run_rows: Sequence[sqlite3.Row],
) -> tuple[dict[str, dict[str, Any]], int]:
    receipt_by_run: dict[str, dict[str, Any]] = {}
    for item in partial_receipts:
        run_id_val = str(item.get("run_id") or "")
        if run_id_val:
            receipt_by_run[run_id_val] = item

    runs_by_id: dict[str, dict[str, Any]] = {}
    total_matching_root_runs = 0
    for row in run_rows:
        run_root = str(row["root"])
        if raw_root_filter is not None and run_root not in {raw_root_filter, root_filter}:
            continue
        total_matching_root_runs += 1
        run_id_val = str(row["run_id"])
        started_dt = _parse_utc_timestamp(str(row["started_at"]), field_name="started_at")
        completed_raw = row["completed_at"]
        completed_dt = (
            _parse_utc_timestamp(str(completed_raw), field_name="completed_at")
            if completed_raw
            else None
        )
        receipt_meta = receipt_by_run.get(run_id_val)
        incomplete = completed_dt is None or bool(
            receipt_meta
            and receipt_meta.get("incomplete", receipt_meta.get("status") != "complete")
        )
        updated_dt: datetime | None = None
        if receipt_meta and isinstance(receipt_meta.get("updated_at_unix"), int | float):
            updated_dt = datetime.fromtimestamp(
                float(receipt_meta["updated_at_unix"]), tz=UTC
            )
        runs_by_id[run_id_val] = {
            "rowid": int(row["rowid"]),
            "run_id": run_id_val,
            "root": run_root,
            "started_dt": started_dt,
            "started_at": _format_utc_timestamp(started_dt),
            "completed_dt": completed_dt,
            "completed_at": _format_utc_timestamp(completed_dt) if completed_dt else None,
            "updated_dt": updated_dt,
            "incomplete": incomplete,
            "repository_count": row["repository_count"],
            "finding_count": row["finding_count"],
            "duration_ms": row["duration_ms"],
            "receipt": receipt_meta,
            "source": "projection+receipt" if receipt_meta else "projection",
        }

    total_matching_root_runs = _window_merge_receipts(
        raw_root_filter,
        receipt_by_run,
        root_filter,
        runs_by_id,
        total_matching_root_runs,
    )
    return runs_by_id, total_matching_root_runs


def _ordered_window_runs(
    runs_by_id: dict[str, dict[str, Any]], since_dt: datetime, until_dt: datetime
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    baselines, in_window_complete, in_window_incomplete = _window_classify_runs(
        runs_by_id,
        since_dt,
        until_dt,
    )

    baselines.sort(key=lambda item: (item["completed_dt"], item["started_dt"], item["rowid"], item["run_id"]))

    in_window_all = in_window_complete + in_window_incomplete
    in_window_all.sort(
        key=lambda item: (
            item["completed_dt"] or item["updated_dt"] or item["started_dt"],
            item["started_dt"],
            item["rowid"],
            item["run_id"],
        )
    )
    return baselines, in_window_all, in_window_complete, in_window_incomplete


def _window_freshness(
    baseline: dict[str, Any] | None,
    observation: dict[str, Any] | None,
    since_dt: datetime,
    until_dt: datetime,
    baseline_count: int,
    complete_count: int,
    incomplete_count: int,
) -> dict[str, Any]:
    baseline_completed_dt = baseline["completed_dt"] if baseline is not None else None
    obs_completed_dt = observation["completed_dt"] if observation is not None else None
    ref_dt = obs_completed_dt or (
        (observation["updated_dt"] or observation["started_dt"])
        if observation is not None
        else until_dt
    )
    return {
        "has_baseline_before_window": baseline is not None,
        "has_observation_in_window": observation is not None,
        "baseline_before_window_count": baseline_count,
        "in_window_complete_count": complete_count,
        "in_window_incomplete_count": incomplete_count,
        "baseline_completed_at": baseline["completed_at"] if baseline else None,
        "observation_started_at": observation["started_at"] if observation else None,
        "observation_completed_at": observation["completed_at"] if observation else None,
        "observation_is_stale": observation is None and baseline is not None,
        "baseline_to_since_seconds": (
            int((since_dt - baseline_completed_dt).total_seconds())
            if baseline_completed_dt is not None
            else None
        ),
        "baseline_to_reference_seconds": (
            int((ref_dt - baseline_completed_dt).total_seconds())
            if baseline_completed_dt is not None
            else None
        ),
    }


class Projection:
    def __init__(self, path: Path, *, read_only: bool = False) -> None:
        self.path = path
        self.read_only = read_only
        if read_only:
            if path.is_file():
                self.connection = sqlite3.connect(
                    f"file:{quote(str(path), safe='/')}?mode=ro", uri=True
                )
            else:
                self.connection = sqlite3.connect(":memory:")
                self.connection.executescript(_SCHEMA)
            self.connection.row_factory = sqlite3.Row
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path)
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript(_SCHEMA)
        column_rows = self.connection.execute("PRAGMA table_info(findings)").fetchall()
        columns = {str(row["name"]) for row in column_rows}
        migrations = {
            "diagnostic_id": "TEXT NOT NULL DEFAULT ''",
            "category": "TEXT NOT NULL DEFAULT ''",
            "error_class": "TEXT NOT NULL DEFAULT ''",
            "retryable": "INTEGER NOT NULL DEFAULT 0",
        }
        for name, declaration in migrations.items():
            if name not in columns:
                self._add_finding_column(name, declaration)
        # Older ObserveWorktrees runs could project one physical checkout under
        # several discovery aliases. Keep the newest observation and use the
        # repository ID as a deterministic tie-breaker, then make
        # the physical checkout path the projection identity for future runs.
        self.connection.execute(
            """DELETE FROM worktrees AS stale
            WHERE EXISTS (
                SELECT 1 FROM worktrees AS preferred
                WHERE preferred.path = stale.path
                  AND (
                    preferred.observed_at > stale.observed_at
                    OR (preferred.observed_at = stale.observed_at
                        AND preferred.repository_id < stale.repository_id)
                    OR (preferred.observed_at = stale.observed_at
                        AND preferred.repository_id = stale.repository_id
                        AND preferred.run_id > stale.run_id)
                  )
            )"""
        )
        self.connection.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS worktrees_path_identity_idx ON worktrees(path)"
        )
        self.connection.commit()

    def _add_finding_column(self, name: str, declaration: str) -> None:
        self.connection.execute(f"ALTER TABLE findings ADD COLUMN {name} {declaration}")

    @property
    def last_sequence(self) -> int:
        row = self.connection.execute("SELECT value FROM metadata WHERE key='last_sequence'").fetchone()
        return int(row[0]) if row else 0

    def close(self) -> None:
        self.connection.close()

    def rebuild(self, events: Iterable[audit_pb2.AuditEvent]) -> int:
        with self.connection:
            self.connection.executescript(
                """DELETE FROM findings; DELETE FROM repositories; DELETE FROM runs;
                DELETE FROM remote_repositories; DELETE FROM organization_runs;
                DELETE FROM control_plans; DELETE FROM metadata;"""
                "DELETE FROM forge_account_twins; DELETE FROM worktrees;"
            )
        return self.apply(events)

    def _project_worktree_observed(self, event: audit_pb2.AuditEvent, occurred: str) -> None:
        snapshot = event.worktree_observed.snapshot
        self.connection.execute(
            """INSERT OR REPLACE INTO worktrees
            (repository_id, path, run_id, branch, head_sha, present, dirty,
             changed_files, untracked_files, ahead, behind, last_commit_unix,
             writer, ticket_ref, observed_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                snapshot.repository_id,
                snapshot.path,
                event.worktree_observed.run_id,
                snapshot.branch,
                snapshot.head_sha,
                int(snapshot.present),
                int(snapshot.dirty),
                snapshot.changed_files,
                snapshot.untracked_files,
                snapshot.ahead,
                snapshot.behind,
                snapshot.last_commit_unix,
                int(snapshot.writer),
                snapshot.ticket_ref,
                occurred,
            ),
        )

    def _project_repository_audited(self, event: audit_pb2.AuditEvent) -> None:
        value = event.repository_audited
        snapshot = value.snapshot
        snapshot_json = json.dumps(
            MessageToDict(snapshot, preserving_proto_field_name=True), sort_keys=True
        )
        self.connection.execute(
            """INSERT OR REPLACE INTO repositories
            (run_id, repository_id, path, branch, head_sha, dirty, ahead, behind,
             finding_count, snapshot_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                value.run_id,
                snapshot.repository_id,
                snapshot.path,
                snapshot.branch,
                snapshot.head_sha,
                int(snapshot.dirty),
                snapshot.ahead,
                snapshot.behind,
                len(snapshot.findings),
                snapshot_json,
            ),
        )
        self.connection.execute(
            "DELETE FROM findings WHERE run_id=? AND repository_id=?",
            (value.run_id, snapshot.repository_id),
        )
        self.connection.executemany(
            """INSERT INTO findings
            (run_id, repository_id, code, severity, message, fingerprint, evidence_json,
             diagnostic_id, category, error_class, retryable)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    value.run_id,
                    snapshot.repository_id,
                    item.code,
                    item.severity,
                    item.message,
                    item.fingerprint,
                    json.dumps(dict(item.evidence), sort_keys=True),
                    item.diagnostic_id,
                    item.category,
                    item.error_class,
                    int(item.retryable),
                )
                for item in snapshot.findings
            ],
        )

    def _project_remote_repository_audited(self, event: audit_pb2.AuditEvent) -> None:
        value = event.remote_repository_audited
        snapshot = value.snapshot
        snapshot_json = json.dumps(
            MessageToDict(snapshot, preserving_proto_field_name=True), sort_keys=True
        )
        self.connection.execute(
            """INSERT OR REPLACE INTO remote_repositories
            (run_id, repository_id, default_branch, branch_count, open_pr_count,
             finding_count, snapshot_json) VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                value.run_id,
                snapshot.repository_id,
                snapshot.default_branch,
                len(snapshot.branches),
                len(snapshot.open_pull_requests),
                len(snapshot.findings),
                snapshot_json,
            ),
        )

    def _project_control_plan_generated(self, event: audit_pb2.AuditEvent, occurred: str) -> None:
        plan = event.control_plan_generated.plan
        plan_json = json.dumps(
            MessageToDict(plan, preserving_proto_field_name=True), sort_keys=True
        )
        self.connection.execute(
            """INSERT OR REPLACE INTO control_plans
            (plan_id, organization, generated_at, digest, status, plan_json)
            VALUES (?, ?, ?, ?, 'generated', ?)""",
            (plan.plan_id, plan.organization, occurred, plan.digest, plan_json),
        )

    def _project_control_plan_applied(self, event: audit_pb2.AuditEvent) -> None:
        value = event.control_plan_applied
        receipts_json = json.dumps(
            MessageToDict(value, preserving_proto_field_name=True), sort_keys=True
        )
        statuses = {receipt.status for receipt in value.receipts}
        status = (
            "failed"
            if "failed" in statuses
            else ("submitted" if "submitted" in statuses else "validated")
        )
        self.connection.execute(
            """UPDATE control_plans SET status=?, grant_id=?, receipts_json=?
            WHERE plan_id=?""",
            (status, value.grant_id, receipts_json, value.plan_id),
        )

    def _project_forge_account_twin_observed(self, event: audit_pb2.AuditEvent) -> None:
        snapshot = event.forge_account_twin_observed.snapshot
        snapshot_json = json.dumps(
            MessageToDict(snapshot, preserving_proto_field_name=True), sort_keys=True
        )
        self.connection.execute(
            """INSERT OR REPLACE INTO forge_account_twins
            (provider, instance_id, observed_at, map_hash, complete,
             repository_count, scope_count, snapshot_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (snapshot.provider, snapshot.instance_id, snapshot.observed_at,
             snapshot.map_hash, int(snapshot.complete), len(snapshot.repositories),
             len(snapshot.scopes), snapshot_json),
        )

    def _apply_event(self, event: audit_pb2.AuditEvent) -> None:
        kind = event.WhichOneof("payload")
        occurred = event.occurred_at.ToJsonString()
        if kind == "run_started":
            value = event.run_started
            self.connection.execute(
                "INSERT OR REPLACE INTO runs(run_id, root, started_at) VALUES (?, ?, ?)",
                (value.run_id, value.root, occurred),
            )
        elif kind == "worktree_observed":
            self._project_worktree_observed(event, occurred)
        elif kind == "repository_audited":
            self._project_repository_audited(event)
        elif kind == "run_completed":
            value = event.run_completed
            self.connection.execute(
                """UPDATE runs SET completed_at=?, repository_count=?, finding_count=?, duration_ms=?
                WHERE run_id=?""",
                (
                    occurred,
                    value.repository_count,
                    value.finding_count,
                    value.duration_ms,
                    value.run_id,
                ),
            )
        elif kind == "organization_run_started":
            value = event.organization_run_started
            self.connection.execute(
                "INSERT OR REPLACE INTO organization_runs(run_id, organization, started_at) VALUES (?, ?, ?)",
                (value.run_id, value.organization, occurred),
            )
        elif kind == "remote_repository_audited":
            self._project_remote_repository_audited(event)
        elif kind == "organization_run_completed":
            value = event.organization_run_completed
            self.connection.execute(
                """UPDATE organization_runs SET completed_at=?, repository_count=?,
                finding_count=?, duration_ms=? WHERE run_id=?""",
                (
                    occurred,
                    value.repository_count,
                    value.finding_count,
                    value.duration_ms,
                    value.run_id,
                ),
            )
        elif kind == "control_plan_generated":
            self._project_control_plan_generated(event, occurred)
        elif kind == "control_plan_applied":
            self._project_control_plan_applied(event)
        elif kind == "forge_account_twin_observed":
            self._project_forge_account_twin_observed(event)
        self.connection.execute(
            "INSERT OR REPLACE INTO metadata(key, value) VALUES ('last_sequence', ?)",
            (str(event.sequence),),
        )

    def apply(self, events: Iterable[audit_pb2.AuditEvent]) -> int:
        count = 0
        with self.connection:
            for event in events:
                self._apply_event(event)
                count += 1
        return count

    def forge_twins(self) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT snapshot_json FROM forge_account_twins ORDER BY provider, instance_id"
        ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def worktrees(
        self,
        repository_id: str | None = None,
        dirty_only: bool = False,
        limit: int = 200,
        offset: int = 0,
        present: str = "present",
    ) -> list[dict[str, Any]]:
        """Current working state per checkout, most recently touched first."""
        if not 1 <= limit <= 1000:
            raise ValueError("worktrees limit must be between 1 and 1000")
        if offset < 0:
            raise ValueError("worktrees offset must not be negative")
        if present not in {"present", "missing", "all"}:
            raise ValueError("worktree present filter must be present, missing, or all")
        clauses: list[str] = []
        parameters: list[Any] = []
        if present != "all":
            clauses.append("present = ?")
            parameters.append(int(present == "present"))
        if repository_id:
            clauses.append("repository_id = ?")
            parameters.append(repository_id)
        if dirty_only:
            clauses.append("(dirty = 1 OR ahead > 0)")
        parameters.extend((limit, offset))
        rows = self.connection.execute(
            "SELECT repository_id, path, branch, head_sha, present, dirty, changed_files, "
            "untracked_files, ahead, behind, last_commit_unix, writer, ticket_ref, observed_at "
            f"FROM worktrees WHERE {' AND '.join(clauses) if clauses else '1 = 1'} "
            "ORDER BY last_commit_unix DESC, repository_id, path LIMIT ? OFFSET ?",
            parameters,
        ).fetchall()
        return [
            {
                "repository_id": row["repository_id"],
                "path": row["path"],
                "branch": row["branch"],
                "head_sha": row["head_sha"],
                "present": bool(row["present"]),
                "dirty": bool(row["dirty"]),
                "changed_files": row["changed_files"],
                "untracked_files": row["untracked_files"],
                "ahead": row["ahead"],
                "behind": row["behind"],
                "last_commit_unix": row["last_commit_unix"],
                "writer": bool(row["writer"]),
                "ticket_ref": row["ticket_ref"],
                "observed_at": row["observed_at"],
            }
            for row in rows
        ]

    def worktrees_total(
        self,
        repository_id: str | None = None,
        dirty_only: bool = False,
        present: str = "present",
    ) -> int:
        """Count the complete filtered checkout set, independent of pagination."""
        if present not in {"present", "missing", "all"}:
            raise ValueError("worktree present filter must be present, missing, or all")
        clauses: list[str] = []
        parameters: list[Any] = []
        if present != "all":
            clauses.append("present = ?")
            parameters.append(int(present == "present"))
        if repository_id:
            clauses.append("repository_id = ?")
            parameters.append(repository_id)
        if dirty_only:
            clauses.append("(dirty = 1 OR ahead > 0)")
        row = self.connection.execute(
            f"SELECT COUNT(*) FROM worktrees WHERE {' AND '.join(clauses) if clauses else '1 = 1'}",
            parameters,
        ).fetchone()
        return int(row[0])

    def _unfinished_run(self, after: str | None) -> dict[str, Any] | None:
        """Newest run that has not completed and started after the last complete one.

        Findings enter the read model only when a run completes, so an audit that
        ran out of budget leaves no findings here. Without this marker the summary
        would read as "nothing found" although an audit was attempted.
        """
        row = self.connection.execute(
            "SELECT run_id, root, started_at FROM runs WHERE completed_at IS NULL "
            "AND started_at > ? ORDER BY started_at DESC LIMIT 1",
            (after or "",),
        ).fetchone()
        return dict(row) if row else None

    def summary(self) -> dict[str, Any]:
        run = self.connection.execute(
            "SELECT * FROM runs WHERE completed_at IS NOT NULL ORDER BY completed_at DESC LIMIT 1"
        ).fetchone()
        unfinished = self._unfinished_run(run["started_at"] if run is not None else None)
        if run is None:
            empty: dict[str, Any] = {"repository_count": 0, "finding_count": 0, "severity": {}}
            if unfinished is None:
                return {"status": "empty", **empty}
            return {"status": "incomplete", **empty, "incomplete_run": unfinished}
        severity_rows = self.connection.execute(
            "SELECT severity, COUNT(*) AS count FROM findings WHERE run_id=? GROUP BY severity",
            (run["run_id"],),
        ).fetchall()
        severity = {
            audit_pb2.Severity.Name(row["severity"]): row["count"]
            for row in severity_rows
        }
        code_rows = self.connection.execute(
            "SELECT code, COUNT(*) AS count FROM findings WHERE run_id=? GROUP BY code ORDER BY count DESC",
            (run["run_id"],),
        ).fetchall()
        codes = {
            row["code"]: row["count"]
            for row in code_rows
        }
        dirty = self.connection.execute(
            "SELECT COUNT(*) FROM repositories WHERE run_id=? AND dirty=1", (run["run_id"],)
        ).fetchone()[0]
        result: dict[str, Any] = {
            **dict(run),
            "status": "complete",
            "dirty_repository_count": dirty,
            "severity": severity,
            "codes": codes,
        }
        if unfinished is not None:
            result["newer_incomplete_run"] = unfinished
        return result

    def repository(self, repository_id: str, *, include_audit: bool = False) -> dict[str, Any] | None:
        # SQLite keeps CROSS JOIN in this order. Probe the existing (run_id,
        # repository_id) key once per run instead of scanning every snapshot.
        # A newer completed run may cover a different subset of repositories.
        row = self.connection.execute(
            """SELECT repositories.snapshot_json, runs.run_id, runs.root, runs.completed_at FROM runs
            CROSS JOIN repositories USING (run_id) WHERE repositories.repository_id=?
            AND runs.completed_at IS NOT NULL ORDER BY runs.completed_at DESC LIMIT 1""",
            (repository_id,),
        ).fetchone()
        if row is None:
            return None
        snapshot: dict[str, Any] = json.loads(row[0])
        if include_audit:
            snapshot["audit"] = {"run_id": row[1], "root": row[2], "completed_at": row[3]}
        return snapshot

    def findings_total(self, code: str | None = None, severity: str | None = None) -> int:
        """How many findings the last run holds, ignoring limit and offset.

        `findings()` returns at most `limit` rows and says nothing about what it
        left out, which reads as a complete answer and is not one.
        """
        run = self.connection.execute(
            "SELECT run_id FROM runs WHERE completed_at IS NOT NULL ORDER BY completed_at DESC LIMIT 1"
        ).fetchone()
        if run is None:
            return 0
        clauses = ["run_id=?"]
        values: list[Any] = [run["run_id"]]
        if code:
            clauses.append("code=?")
            values.append(code)
        if severity:
            try:
                severity_value = audit_pb2.Severity.Value(severity.upper())
            except ValueError as exc:
                raise ValueError(f"unknown severity: {severity}") from exc
            clauses.append("severity=?")
            values.append(severity_value)
        row = self.connection.execute(
            f"SELECT COUNT(*) AS total FROM findings WHERE {' AND '.join(clauses)}",
            values,
        ).fetchone()
        return int(row["total"]) if row else 0

    def findings(
        self,
        code: str | None = None,
        severity: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        if not 1 <= limit <= 1000:
            raise ValueError("findings limit must be between 1 and 1000")
        if offset < 0:
            raise ValueError("findings offset must not be negative")
        run = self.connection.execute(
            "SELECT run_id FROM runs WHERE completed_at IS NOT NULL ORDER BY completed_at DESC LIMIT 1"
        ).fetchone()
        if run is None:
            return []
        clauses = ["run_id=?"]
        values: list[Any] = [run["run_id"]]
        if code:
            clauses.append("code=?")
            values.append(code)
        if severity:
            try:
                severity_value = audit_pb2.Severity.Value(severity.upper())
            except ValueError as exc:
                raise ValueError(f"unknown severity: {severity}") from exc
            clauses.append("severity=?")
            values.append(severity_value)
        values.extend((limit, offset))
        rows = self.connection.execute(
            f"""SELECT repository_id, code, severity, message, fingerprint, evidence_json,
            diagnostic_id, category, error_class, retryable
            FROM findings WHERE {" AND ".join(clauses)}
            ORDER BY severity DESC, repository_id, code, fingerprint LIMIT ? OFFSET ?""",
            values,
        )
        return [
            {
                **{key: row[key] for key in ("repository_id", "code", "message", "fingerprint")},
                "severity": audit_pb2.Severity.Name(row["severity"]),
                "diagnostic_id": row["diagnostic_id"],
                "category": row["category"],
                "error_class": row["error_class"],
                "retryable": bool(row["retryable"]),
                "evidence": json.loads(row["evidence_json"]),
            }
            for row in rows
        ]

    def latest_organization(
        self, organization: str
    ) -> tuple[str, list[audit_pb2.RemoteRepositorySnapshot]] | None:
        run = self.connection.execute(
            """SELECT run_id FROM organization_runs WHERE organization=? AND completed_at IS NOT NULL
            ORDER BY completed_at DESC LIMIT 1""",
            (organization,),
        ).fetchone()
        if run is None:
            return None
        snapshots: list[audit_pb2.RemoteRepositorySnapshot] = []
        rows = self.connection.execute(
            "SELECT snapshot_json FROM remote_repositories WHERE run_id=? ORDER BY repository_id",
            (run["run_id"],),
        ).fetchall()
        for row in rows:
            snapshots.append(ParseDict(json.loads(row[0]), audit_pb2.RemoteRepositorySnapshot()))
        return str(run["run_id"]), snapshots

    def latest_fleet(self) -> tuple[str, list[audit_pb2.RepositorySnapshot]] | None:
        run = self.connection.execute(
            "SELECT run_id FROM runs WHERE completed_at IS NOT NULL ORDER BY completed_at DESC LIMIT 1"
        ).fetchone()
        if run is None:
            return None
        snapshots: list[audit_pb2.RepositorySnapshot] = []
        rows = self.connection.execute(
            "SELECT snapshot_json FROM repositories WHERE run_id=? ORDER BY repository_id",
            (run["run_id"],),
        ).fetchall()
        for row in rows:
            snapshots.append(ParseDict(json.loads(row[0]), audit_pb2.RepositorySnapshot()))
        return str(run["run_id"]), snapshots

    def organization_summary(self, organization: str) -> dict[str, Any]:
        latest = self.latest_organization(organization)
        if latest is None:
            return {"status": "empty", "organization": organization}
        run_id, snapshots = latest
        findings = [item for snapshot in snapshots for item in snapshot.findings]
        return {
            "status": "complete",
            "organization": organization,
            "run_id": run_id,
            "repository_count": len(snapshots),
            "finding_count": len(findings),
            "single_main_count": sum(
                snapshot.default_branch == "main"
                and len(snapshot.branches) == 1
                and snapshot.branches[0].name == "main"
                for snapshot in snapshots
            ),
            "extra_branch_count": sum(
                branch.name != "main" for snapshot in snapshots for branch in snapshot.branches
            ),
            "open_pull_request_count": sum(len(snapshot.open_pull_requests) for snapshot in snapshots),
            "finding_codes": dict(sorted(Counter(item.code for item in findings).items())),
            "diagnostic_ids": dict(
                sorted(Counter(item.diagnostic_id for item in findings if item.diagnostic_id).items())
            ),
            "severity": dict(
                sorted(Counter(audit_pb2.Severity.Name(item.severity) for item in findings).items())
            ),
            "nonconforming": [
                {
                    "repository_id": snapshot.repository_id,
                    "default_branch": snapshot.default_branch,
                    "branches": [branch.name for branch in snapshot.branches],
                    "open_pull_requests": [pull.number for pull in snapshot.open_pull_requests],
                    "findings": [item.code for item in snapshot.findings],
                }
                for snapshot in snapshots
                if snapshot.findings
            ],
        }

    def organization_findings(
        self,
        organization: str,
        code: str | None = None,
        severity: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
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
        latest = self.latest_organization(organization)
        if latest is None:
            return []
        _, snapshots = latest
        findings = [
            (snapshot.repository_id, item)
            for snapshot in snapshots
            for item in snapshot.findings
            if (not code or item.code == code)
            and (severity_value is None or item.severity == severity_value)
        ]
        findings.sort(
            key=lambda pair: (
                -pair[1].severity,
                pair[0],
                pair[1].code,
                pair[1].fingerprint,
            )
        )
        return [
            {
                "repository_id": repository_id,
                "code": item.code,
                "message": item.message,
                "fingerprint": item.fingerprint,
                "severity": audit_pb2.Severity.Name(item.severity),
                "diagnostic_id": item.diagnostic_id,
                "category": item.category,
                "error_class": item.error_class,
                "retryable": item.retryable,
                "evidence": dict(item.evidence),
            }
            for repository_id, item in findings[offset : offset + limit]
        ]

    def control_plan_state(self, plan_id: str) -> tuple[str, str] | None:
        row = self.connection.execute(
            "SELECT digest, status FROM control_plans WHERE plan_id=?", (plan_id,)
        ).fetchone()
        return (str(row["digest"]), str(row["status"])) if row else None

    def submitted_control_plans(self) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """SELECT plan_id, digest, grant_id, plan_json
            FROM control_plans WHERE status='submitted' ORDER BY generated_at, plan_id"""
        ).fetchall()
        return [
            {
                "plan_id": str(row["plan_id"]),
                "digest": str(row["digest"]),
                "grant_id": str(row["grant_id"] or ""),
                "plan": json.loads(row["plan_json"]),
            }
            for row in rows
        ]

    def window_comparison(
        self,
        since: str,
        until: str,
        *,
        repositories: Sequence[str] = (),
        root: str | None = None,
        partial_receipts: Sequence[dict[str, Any]] = (),
    ) -> dict[str, Any]:
        """Compare baseline (pre-since) vs in-window [since, until] runs read-only.

        Never performs git or network I/O. Separates completed runs strictly before
        `since` from observations inside `[since, until]` and classifies deltas as
        `unknown` rather than `resolved` whenever scope changed or a run is partial.
        """
        since_dt = _parse_utc_timestamp(since, field_name="since")
        until_dt = _parse_utc_timestamp(until, field_name="until")
        if since_dt > until_dt:
            raise ValueError("since must not be after until")
        selectors = _normalize_selectors(repositories)
        root_filter = str(Path(root).expanduser().resolve()) if root is not None else None
        raw_root_filter = str(root) if root is not None else None

        run_rows = self.connection.execute(
            """SELECT rowid, run_id, root, started_at, completed_at,
                      repository_count, finding_count, duration_ms
               FROM runs
               ORDER BY started_at ASC, rowid ASC"""
        ).fetchall()

        runs_by_id, total_matching_root_runs = _window_runs(
            partial_receipts, raw_root_filter, root_filter, run_rows
        )
        baselines, in_window_all, in_window_complete, in_window_incomplete = _ordered_window_runs(
            runs_by_id, since_dt, until_dt
        )
        baseline, baseline_findings, baseline_repos, obs_findings, obs_repos, observation = _window_select_observation(
            in_window_all,
            selectors,
            self,
            baselines,
        )

        comparable, status, reason = _classify_comparability(
            total_matching_root_runs=total_matching_root_runs,
            baseline=baseline,
            observation=observation,
            selectors=selectors,
            baseline_repos=baseline_repos,
            obs_repos=obs_repos,
        )

        diff = _diff_window_findings(
            comparable=comparable,
            reason=reason,
            baseline_findings=baseline_findings,
            obs_findings=obs_findings,
        )

        added_in_obs, missing_in_obs, shared_repos = _window_repository_diff(
            baseline,
            baseline_repos,
            obs_repos,
            observation,
        )

        return {
            "schema": "diagit.window-comparison/v1",
            "read_only": True,
            "window": {
                "since": _format_utc_timestamp(since_dt),
                "until": _format_utc_timestamp(until_dt),
            },
            "selectors": {
                "root": root,
                "repositories": list(selectors),
            },
            "status": status,
            "freshness": _window_freshness(
                baseline, observation, since_dt, until_dt,
                len(baselines), len(in_window_complete), len(in_window_incomplete),
            ),
            "coverage": {
                "comparable": comparable,
                "reason": reason,
                "baseline_complete": bool(baseline is not None and not baseline["incomplete"]),
                "observation_complete": bool(
                    observation is not None and not observation["incomplete"]
                ),
                "baseline_repository_count": len(baseline_repos),
                "observation_repository_count": len(obs_repos),
                "baseline_repositories": baseline_repos,
                "observation_repositories": obs_repos,
                "shared_repositories": shared_repos,
                "missing_in_observation": missing_in_obs,
                "added_in_observation": added_in_obs,
            },
            "baseline": _summarize_window_run(baseline, baseline_repos, baseline_findings)
            if baseline is not None
            else None,
            "observation": _summarize_window_run(observation, obs_repos, obs_findings)
            if observation is not None
            else None,
            "comparison": diff,
        }

    def _select_window_baseline(
        self,
        baselines: list[dict[str, Any]],
        selectors: tuple[str, ...],
        obs_repos: list[str],
    ) -> dict[str, Any] | None:
        """Return the newest baseline whose scoped repositories equal the observation's.

        Without such a run the newest baseline is kept, so comparability is still
        classified (and reported as ``scope_changed``) exactly as before.
        """
        if not baselines:
            return None
        if obs_repos:
            wanted = set(obs_repos)
            newest_first: Iterator[dict[str, Any]] = reversed(baselines)
            for candidate in newest_first:
                if set(self._run_scoped_repositories(candidate, selectors)) == wanted:
                    return candidate
        newest: dict[str, Any] = baselines[-1]
        return newest

    def _run_scoped_repositories(
        self, run_entry: dict[str, Any], selectors: tuple[str, ...]
    ) -> list[str]:
        run_id = str(run_entry["run_id"])
        repo_rows = self.connection.execute(
            "SELECT repository_id FROM repositories WHERE run_id=? ORDER BY repository_id",
            (run_id,),
        ).fetchall()
        repo_ids = [str(row["repository_id"]) for row in repo_rows]
        receipt = run_entry.get("receipt")
        if not repo_ids and isinstance(receipt, dict):
            obs_map = receipt.get("completed_observations") or {}
            repo_ids = sorted(str(key) for key in obs_map)

        if selectors:
            return [
                rid for rid in repo_ids if any(_match_repository_id(rid, pat) for pat in selectors)
            ]
        return repo_ids

    def _run_scoped_state(
        self, run_entry: dict[str, Any], selectors: tuple[str, ...]
    ) -> tuple[list[str], list[dict[str, Any]]]:
        run_id = str(run_entry["run_id"])
        receipt = run_entry.get("receipt")
        scoped_repos = self._run_scoped_repositories(run_entry, selectors)

        if not scoped_repos:
            return [], []

        scoped_set = set(scoped_repos)
        finding_rows = self.connection.execute(
            """SELECT repository_id, code, severity, message, fingerprint, evidence_json,
                      diagnostic_id, category, error_class, retryable
               FROM findings
               WHERE run_id=?
               ORDER BY repository_id, -severity, code, fingerprint, message""",
            (run_id,),
        ).fetchall()

        definitions = registry()
        findings: list[dict[str, Any]] = []
        if finding_rows:
            for row in finding_rows:
                rid = str(row["repository_id"])
                if rid not in scoped_set:
                    continue
                code = str(row["code"])
                definition = definitions.get(code)
                findings.append(
                    {
                        "repository_id": rid,
                        "code": code,
                        "severity": audit_pb2.Severity.Name(row["severity"]),
                        "message": str(row["message"]),
                        "fingerprint": str(row["fingerprint"]),
                        "diagnostic_id": str(
                            row["diagnostic_id"]
                            or (definition.diagnostic_id if definition else "")
                        ),
                        "category": str(
                            row["category"] or (definition.category if definition else "")
                        ),
                        "error_class": str(
                            row["error_class"] or (definition.error_class if definition else "")
                        ),
                        "retryable": bool(
                            row["retryable"]
                            if row["diagnostic_id"]
                            else (definition.retryable if definition else row["retryable"])
                        ),
                        "evidence": json.loads(row["evidence_json"]),
                    }
                )
        elif isinstance(receipt, dict):
            obs_map = receipt.get("completed_observations") or {}
            for rid in scoped_repos:
                entry = obs_map.get(rid) or {}
                snap = entry.get("snapshot") or {}
                for raw_item in snap.get("findings") or []:
                    code = str(raw_item.get("code") or "")
                    definition = definitions.get(code)
                    findings.append(
                        {
                            "repository_id": rid,
                            "code": code,
                            "severity": str(
                                raw_item.get("severity")
                                or (definition.severity_name if definition else "SEVERITY_UNSPECIFIED")
                            ),
                            "message": str(raw_item.get("message") or ""),
                            "fingerprint": str(raw_item.get("fingerprint") or ""),
                            "diagnostic_id": str(
                                raw_item.get("diagnostic_id")
                                or (definition.diagnostic_id if definition else "")
                            ),
                            "category": str(
                                raw_item.get("category")
                                or (definition.category if definition else "")
                            ),
                            "error_class": str(
                                raw_item.get("error_class")
                                or (definition.error_class if definition else "")
                            ),
                            "retryable": bool(
                                raw_item.get(
                                    "retryable",
                                    definition.retryable if definition else False,
                                )
                            ),
                            "evidence": dict(raw_item.get("evidence") or {}),
                        }
                    )
        return scoped_repos, findings


def _parse_utc_timestamp(value: str, *, field_name: str = "timestamp") -> datetime:
    text = value.strip()
    if not text:
        raise ValueError(f"{field_name} must not be empty")
    normalized = f"{text[:-1]}+00:00" if text.endswith(("Z", "z")) else text
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ValueError(f"{field_name} must be a valid ISO-8601 UTC timestamp: {value}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field_name} must include UTC ('Z') or explicit timezone offset: {value}")
    return parsed.astimezone(UTC)


def _format_utc_timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _normalize_selectors(repositories: Sequence[str]) -> tuple[str, ...]:
    cleaned: list[str] = []
    for item in repositories:
        text = str(item).strip()
        if not text:
            raise ValueError("repository selector must not be empty")
        cleaned.append(text)
    return tuple(cleaned)


def _match_repository_id(repository_id: str, pattern: str) -> bool:
    identifier = repository_id if "/" in pattern else repository_id.rsplit("/", 1)[-1]
    return fnmatch.fnmatchcase(identifier, pattern)


def _classify_comparability(
    *,
    total_matching_root_runs: int,
    baseline: dict[str, Any] | None,
    observation: dict[str, Any] | None,
    selectors: tuple[str, ...],
    baseline_repos: list[str],
    obs_repos: list[str],
) -> tuple[bool, str, str]:
    if total_matching_root_runs == 0:
        return False, "empty", "empty_store"
    if baseline is None and observation is None:
        return False, "empty", "no_runs_before_or_in_window"
    if baseline is not None and observation is None:
        return False, "stale_baseline_only", "no_in_window_observation"
    if baseline is None and observation is not None:
        if observation["incomplete"]:
            return False, "partial_observation", "partial_run"
        if selectors and not obs_repos:
            return False, "empty_selection", "empty_repository_selection"
        return False, "no_baseline", "no_baseline"
    assert baseline is not None and observation is not None
    if baseline["incomplete"] or observation["incomplete"]:
        return False, "partial_observation", "partial_run"
    if baseline["root"] != observation["root"]:
        return False, "non_comparable", "root_changed"
    if selectors and not baseline_repos and not obs_repos:
        return False, "empty_selection", "empty_repository_selection"
    if set(baseline_repos) != set(obs_repos):
        return False, "non_comparable", "scope_changed"
    return True, "comparable", "comparable"


def _finding_identity_keys(findings: list[dict[str, Any]]) -> dict[tuple[str, str, str, int], dict[str, Any]]:
    counts: Counter[tuple[str, str, str]] = Counter()
    keyed: dict[tuple[str, str, str, int], dict[str, Any]] = {}
    for item in findings:
        base = (
            str(item["repository_id"]),
            str(item["code"]),
            str(item["fingerprint"]),
        )
        occurrence = counts[base]
        counts[base] += 1
        keyed[(base[0], base[1], base[2], occurrence)] = item
    return keyed


def _diff_window_findings(
    *,
    comparable: bool,
    reason: str,
    baseline_findings: list[dict[str, Any]],
    obs_findings: list[dict[str, Any]],
) -> dict[str, Any]:
    base_map = _finding_identity_keys(baseline_findings)
    obs_map = _finding_identity_keys(obs_findings)

    if comparable:
        new_items = [obs_map[k] for k in sorted(set(obs_map) - set(base_map))]
        resolved_items = [base_map[k] for k in sorted(set(base_map) - set(obs_map))]
        persistent_items = [obs_map[k] for k in sorted(set(base_map) & set(obs_map))]
        unknown_items: list[dict[str, Any]] = []
    else:
        new_items = []
        resolved_items = []
        persistent_items = []
        all_keys = sorted(set(base_map) | set(obs_map))
        unknown_items = []
        for key in all_keys:
            in_base = key in base_map
            in_obs = key in obs_map
            payload = dict(obs_map[key] if in_obs else base_map[key])
            payload["observed_in"] = (
                "both" if (in_base and in_obs) else ("observation" if in_obs else "baseline")
            )
            payload["reason"] = reason
            unknown_items.append(payload)

    return {
        "comparable": comparable,
        "reason": reason,
        "new": new_items,
        "resolved": resolved_items,
        "persistent": persistent_items,
        "unknown": unknown_items,
        "counts": {
            "new": len(new_items),
            "resolved": len(resolved_items),
            "persistent": len(persistent_items),
            "unknown": len(unknown_items),
        },
    }


def _summarize_window_run(
    entry: dict[str, Any],
    scoped_repos: list[str],
    scoped_findings: list[dict[str, Any]],
) -> dict[str, Any]:
    receipt = entry.get("receipt") or {}
    coverage = receipt.get("coverage") if isinstance(receipt, dict) else None
    return {
        "run_id": entry["run_id"],
        "root": entry["root"],
        "started_at": entry["started_at"],
        "completed_at": entry["completed_at"],
        "status": "incomplete" if entry["incomplete"] else "complete",
        "incomplete": entry["incomplete"],
        "source": entry["source"],
        "scoped_repository_count": len(scoped_repos),
        "total_repository_count": entry["repository_count"],
        "scoped_finding_count": len(scoped_findings),
        "total_finding_count": entry["finding_count"],
        "duration_ms": entry["duration_ms"],
        "repositories": scoped_repos,
        "coverage": coverage,
    }
