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
