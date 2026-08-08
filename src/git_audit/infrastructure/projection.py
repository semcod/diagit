"""Disposable SQLite read model projected from protobuf events."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from google.protobuf.json_format import MessageToDict

from git_audit.v1 import audit_pb2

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
  evidence_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS findings_run_idx ON findings(run_id, severity, code);
"""


class Projection:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path)
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript(_SCHEMA)

    @property
    def last_sequence(self) -> int:
        row = self.connection.execute("SELECT value FROM metadata WHERE key='last_sequence'").fetchone()
        return int(row[0]) if row else 0

    def close(self) -> None:
        self.connection.close()

    def rebuild(self, events: Iterable[audit_pb2.AuditEvent]) -> int:
        with self.connection:
            self.connection.executescript(
                "DELETE FROM findings; DELETE FROM repositories; DELETE FROM runs; DELETE FROM metadata;"
            )
        return self.apply(events)

    def apply(self, events: Iterable[audit_pb2.AuditEvent]) -> int:
        count = 0
        with self.connection:
            for event in events:
                kind = event.WhichOneof("payload")
                occurred = event.occurred_at.ToJsonString()
                if kind == "run_started":
                    value = event.run_started
                    self.connection.execute(
                        "INSERT OR REPLACE INTO runs(run_id, root, started_at) VALUES (?, ?, ?)",
                        (value.run_id, value.root, occurred),
                    )
                elif kind == "repository_audited":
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
                        "INSERT INTO findings VALUES (?, ?, ?, ?, ?, ?, ?)",
                        [
                            (
                                value.run_id,
                                snapshot.repository_id,
                                item.code,
                                item.severity,
                                item.message,
                                item.fingerprint,
                                json.dumps(dict(item.evidence), sort_keys=True),
                            )
                            for item in snapshot.findings
                        ],
                    )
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
                self.connection.execute(
                    "INSERT OR REPLACE INTO metadata(key, value) VALUES ('last_sequence', ?)",
                    (str(event.sequence),),
                )
                count += 1
        return count

    def summary(self) -> dict[str, Any]:
        run = self.connection.execute(
            "SELECT * FROM runs WHERE completed_at IS NOT NULL ORDER BY completed_at DESC LIMIT 1"
        ).fetchone()
        if run is None:
            return {"status": "empty", "repository_count": 0, "finding_count": 0, "severity": {}}
        severity = {
            audit_pb2.Severity.Name(row["severity"]): row["count"]
            for row in self.connection.execute(
                "SELECT severity, COUNT(*) AS count FROM findings WHERE run_id=? GROUP BY severity",
                (run["run_id"],),
            )
        }
        codes = {
            row["code"]: row["count"]
            for row in self.connection.execute(
                "SELECT code, COUNT(*) AS count FROM findings WHERE run_id=? GROUP BY code ORDER BY count DESC",
                (run["run_id"],),
            )
        }
        dirty = self.connection.execute(
            "SELECT COUNT(*) FROM repositories WHERE run_id=? AND dirty=1", (run["run_id"],)
        ).fetchone()[0]
        return {
            **dict(run),
            "status": "complete",
            "dirty_repository_count": dirty,
            "severity": severity,
            "codes": codes,
        }

    def repository(self, repository_id: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            """SELECT repositories.snapshot_json FROM repositories
            JOIN runs USING (run_id) WHERE repositories.repository_id=?
            AND runs.completed_at IS NOT NULL ORDER BY runs.completed_at DESC LIMIT 1""",
            (repository_id,),
        ).fetchone()
        return json.loads(row[0]) if row else None

    def findings(
        self, code: str | None = None, severity: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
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
        values.append(max(1, min(limit, 1000)))
        rows = self.connection.execute(
            f"""SELECT repository_id, code, severity, message, fingerprint, evidence_json
            FROM findings WHERE {" AND ".join(clauses)}
            ORDER BY severity DESC, repository_id, code LIMIT ?""",
            values,
        )
        return [
            {
                **{key: row[key] for key in ("repository_id", "code", "message", "fingerprint")},
                "severity": audit_pb2.Severity.Name(row["severity"]),
                "evidence": json.loads(row["evidence_json"]),
            }
            for row in rows
        ]
