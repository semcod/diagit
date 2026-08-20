from __future__ import annotations

import sqlite3
from pathlib import Path

from diagit.infrastructure.projection import Projection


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
