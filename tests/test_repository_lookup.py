"""Verify sparse audit history and bounded read cost on existing projections."""

import json
from pathlib import Path

import pytest

from diagit.infrastructure.projection import Projection


def _insert(projection: Projection, run: str, repo: str) -> None:
    projection.connection.execute(
        """INSERT INTO repositories
        (run_id, repository_id, path, branch, head_sha, dirty, ahead, behind, finding_count, snapshot_json)
        VALUES (?, ?, '.', 'main', '', 0, 0, 0, 0, ?)""",
        (run, repo, json.dumps({"repository_id": repo, "run": run})),
    )


def test_latest_completed_run_containing_repository(tmp_path: Path) -> None:
    db = Projection(tmp_path / "projection.sqlite3")
    try:
        assert db.repository("org/tool") is None
        db.connection.executemany(
            "INSERT INTO runs (run_id, root, started_at, completed_at) VALUES (?, '.', '0', ?)",
            [("latest", "2"), ("older", "1"), ("other", "3"), ("running", None)],
        )
        for run in ("latest", "older", "running"):
            _insert(db, run, "org/tool")
        _insert(db, "other", "other/tool")
        assert db.repository("org/tool") == {"repository_id": "org/tool", "run": "latest"}
        assert db.repository("other/tool") == {"repository_id": "other/tool", "run": "other"}
        assert db.repository("org/absent") is None
    finally:
        db.close()


@pytest.mark.parametrize("repo", ["org/target", "org/absent"])
def test_lookup_does_not_scan_unrelated_snapshots(tmp_path: Path, repo: str) -> None:
    path = tmp_path / "projection.sqlite3"
    writer = Projection(path)
    with writer.connection:
        writer.connection.execute(
            "INSERT INTO runs (run_id, root, started_at, completed_at) VALUES ('r', '.', '0', '1')"
        )
        for i in range(3000):
            _insert(writer, "r", f"org/tool-{i}")
        _insert(writer, "r", "org/target")
    writer.close()

    reader = Projection(path, read_only=True)
    try:
        # A single indexed probe takes tens of VM instructions. Interrupt a
        # linear scan without relying on machine speed or query-plan wording.
        reader.connection.set_progress_handler(lambda: 1, 2000)
        result = reader.repository(repo)
        assert bool(result) == (repo == "org/target")
    finally:
        reader.close()
