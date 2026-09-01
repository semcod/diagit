from __future__ import annotations

import sqlite3
from pathlib import Path

from diagit.infrastructure.projection import Projection
from diagit.v1 import audit_pb2


def test_existing_findings_projection_is_migrated_without_data_loss(tmp_path: Path) -> None:
    path = tmp_path / "projection.sqlite3"
    connection = sqlite3.connect(path)
    connection.execute(
        """CREATE TABLE findings (
        run_id TEXT NOT NULL, repository_id TEXT NOT NULL, code TEXT NOT NULL,
        severity INTEGER NOT NULL, message TEXT NOT NULL, fingerprint TEXT NOT NULL,
        evidence_json TEXT NOT NULL)"""
    )
    connection.execute(
        "INSERT INTO findings VALUES ('run-1','owner/repo','OLD_CODE',1,'old','fp','{}')"
    )
    connection.commit()
    connection.close()

    projection = Projection(path)
    row = projection.connection.execute(
        "SELECT code, diagnostic_id, category, error_class, retryable FROM findings"
    ).fetchone()
    assert tuple(row) == ("OLD_CODE", "", "", "", 0)
    projection.close()


def test_findings_total_counts_beyond_the_limit(tmp_path: Path) -> None:
    """`findings()` returns a window; `findings_total()` says how big the set is."""
    from diagit.domain import finding
    from diagit.infrastructure.projection import Projection
    from diagit.v1 import audit_pb2

    projection = Projection(tmp_path / "projection.sqlite3")
    try:
        snapshot = audit_pb2.RepositorySnapshot(repository_id="example/demo", path="/tmp/demo")
        for index in range(7):
            snapshot.findings.append(
                finding("NO_LICENSE", evidence={"n": str(index)})
                if index % 2
                else finding("NO_README", evidence={"n": str(index)})
            )
        run_id = "run-total"
        projection.apply([
            audit_pb2.AuditEvent(
                stream_id=run_id,
                run_started=audit_pb2.AuditRunStarted(run_id=run_id, root="/tmp"),
            ),
            audit_pb2.AuditEvent(
                stream_id=run_id,
                repository_audited=audit_pb2.RepositoryAudited(
                    run_id=run_id, snapshot=snapshot
                ),
            ),
            audit_pb2.AuditEvent(
                stream_id=run_id,
                run_completed=audit_pb2.AuditRunCompleted(run_id=run_id),
            ),
        ])
        assert projection.findings_total() == 7
        assert len(projection.findings(limit=3)) == 3
        assert projection.findings_total(code="NO_README") == 4
    finally:
        projection.close()


def test_existing_worktree_alias_rows_migrate_to_one_physical_path(
    tmp_path: Path,
) -> None:
    path = tmp_path / "projection.sqlite3"
    projection = Projection(path)
    projection.close()

    connection = sqlite3.connect(path)
    connection.execute("DROP INDEX worktrees_path_identity_idx")
    values = (
        "/fleet/example/demo",
        "run-old",
        "main",
        "abc123",
        1,
        0,
        0,
        0,
        0,
        0,
        1,
        0,
        "",
        "2026-01-01T00:00:00Z",
    )
    connection.execute(
        """INSERT INTO worktrees
        (repository_id, path, run_id, branch, head_sha, present, dirty,
         changed_files, untracked_files, ahead, behind, last_commit_unix,
         writer, ticket_ref, observed_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        ("legacy/demo", *values),
    )
    connection.execute(
        """INSERT INTO worktrees
        (repository_id, path, run_id, branch, head_sha, present, dirty,
         changed_files, untracked_files, ahead, behind, last_commit_unix,
         writer, ticket_ref, observed_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        ("example/demo", *values),
    )
    missing_values = list(values)
    missing_values[0] = "/fleet/example/missing"
    missing_values[4] = 0
    connection.execute(
        """INSERT INTO worktrees
        (repository_id, path, run_id, branch, head_sha, present, dirty,
         changed_files, untracked_files, ahead, behind, last_commit_unix,
         writer, ticket_ref, observed_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        ("example/demo", *missing_values),
    )
    connection.commit()
    connection.close()

    projection = Projection(path)
    try:
        migrated = projection.worktrees(limit=10)
        assert len(migrated) == 1
        assert migrated[0]["repository_id"] == "example/demo"
        assert migrated[0]["present"] is True
        assert projection.worktrees(presence="missing") == [
            {
                "repository_id": "example/demo",
                "path": "/fleet/example/missing",
                "branch": "main",
                "head_sha": "abc123",
                "present": False,
                "dirty": False,
                "changed_files": 0,
                "untracked_files": 0,
                "ahead": 0,
                "behind": 0,
                "last_commit_unix": 1,
                "writer": False,
                "ticket_ref": "",
                "observed_at": "2026-01-01T00:00:00Z",
            }
        ]
        assert projection.worktrees_total(presence="all") == 2

        snapshot = audit_pb2.WorktreeSnapshot(
            repository_id="canonical/demo",
            path="/fleet/example/demo",
            branch="main",
            head_sha="def456",
            present=True,
        )
        projection.apply(
            [
                audit_pb2.AuditEvent(
                    stream_id="run-new",
                    worktree_observed=audit_pb2.WorktreeObserved(
                        run_id="run-new", snapshot=snapshot
                    ),
                )
            ]
        )
        current = projection.worktrees(limit=10)
        assert len(current) == 1
        assert current[0]["repository_id"] == "canonical/demo"
        assert current[0]["head_sha"] == "def456"
        all_rows = projection.worktrees(limit=1, presence="all") + projection.worktrees(
            limit=1, offset=1, presence="all"
        )
        assert len(all_rows) == 2
        assert {row["path"] for row in all_rows} == {
            "/fleet/example/demo",
            "/fleet/example/missing",
        }
    finally:
        projection.close()
