"""Unit, CLI, and REST tests for read-only audit window comparison (PLF-21655)."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import ThreadingHTTPServer
from io import StringIO
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from google.protobuf.timestamp_pb2 import Timestamp

from diagit.api import DiagitApiHandler
from diagit.application.service import AuditService
from diagit.cli import main
from diagit.domain import finding
from diagit.messages import WindowComparison
from diagit.v1 import audit_pb2


def _ts(iso_utc: str) -> Timestamp:
    parsed = datetime.fromisoformat(iso_utc).astimezone(UTC)
    stamp = Timestamp()
    stamp.FromDatetime(parsed)
    return stamp


def _record_run(
    service: AuditService,
    *,
    run_id: str,
    root: str,
    started_at: str,
    completed_at: str | None,
    repos: dict[str, list[audit_pb2.Finding]],
) -> None:
    events: list[audit_pb2.AuditEvent] = [
        audit_pb2.AuditEvent(
            stream_id=run_id,
            occurred_at=_ts(started_at),
            run_started=audit_pb2.AuditRunStarted(run_id=run_id, root=root),
        )
    ]
    finding_count = 0
    for repository_id, items in sorted(repos.items()):
        finding_count += len(items)
        snapshot = audit_pb2.RepositorySnapshot(
            repository_id=repository_id,
            path=f"{root}/{repository_id}",
            branch="main",
            head_sha="abc123",
            dirty=False,
            ahead=0,
            behind=0,
            findings=items,
        )
        events.append(
            audit_pb2.AuditEvent(
                stream_id=run_id,
                occurred_at=_ts(completed_at or started_at),
                repository_audited=audit_pb2.RepositoryAudited(
                    run_id=run_id,
                    snapshot=snapshot,
                ),
            )
        )
    if completed_at is not None:
        events.append(
            audit_pb2.AuditEvent(
                stream_id=run_id,
                occurred_at=_ts(completed_at),
                run_completed=audit_pb2.AuditRunCompleted(
                    run_id=run_id,
                    repository_count=len(repos),
                    finding_count=finding_count,
                    duration_ms=42,
                ),
            )
        )
    seq = service.projection.last_sequence
    for event in events:
        seq += 1
        event.sequence = seq
    service.projection.apply(events)


@contextmanager
def _running_api(state_dir: Path, allowed_root: Path) -> Iterator[str]:
    class Server(ThreadingHTTPServer):
        pass

    server = Server(("127.0.0.1", 0), DiagitApiHandler)
    server.state_dir = state_dir  # type: ignore[attr-defined]
    server.allowed_root = allowed_root  # type: ignore[attr-defined]
    server.command_lock = threading.Lock()  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _get_json(url: str) -> tuple[int, dict[str, Any]]:
    try:
        with urllib.request.urlopen(url) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_window_comparison_empty_store_cli_and_api(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    service = AuditService(state_dir)
    try:
        result = service.query(
            WindowComparison(since="2026-10-31T06:00:00Z", until="2026-10-31T08:00:00Z")
        )
    finally:
        service.close()

    assert isinstance(result, dict)
    assert result["schema"] == "diagit.window-comparison/v1"
    assert result["read_only"] is True
    assert result["status"] == "empty"
    assert result["baseline"] is None
    assert result["observation"] is None
    assert result["freshness"]["has_baseline_before_window"] is False
    assert result["freshness"]["has_observation_in_window"] is False
    assert result["coverage"]["comparable"] is False
    assert result["coverage"]["reason"] == "empty_store"
    assert result["comparison"]["new"] == []
    assert result["comparison"]["resolved"] == []
    assert result["comparison"]["persistent"] == []
    assert result["comparison"]["unknown"] == []

    stream = StringIO()
    with patch("sys.stdout", stream):
        rc = main([
            "--state-dir",
            str(state_dir),
            "query",
            "window",
            "--since",
            "2026-10-31T06:00:00Z",
            "--until",
            "2026-10-31T08:00:00Z",
        ])
    assert rc == 0
    assert json.loads(stream.getvalue()) == result

    with _running_api(state_dir, tmp_path) as base_url:
        status, body = _get_json(
            f"{base_url}/v1/queries/window?since=2026-10-31T06:00:00Z&until=2026-10-31T08:00:00Z"
        )
        assert status == 200
        assert body == result

        bad_status, bad_body = _get_json(
            f"{base_url}/v1/queries/window?since=2026-10-31T08:00:00Z&until=2026-10-31T06:00:00Z"
        )
        assert bad_status == 400
        assert bad_body["code"] == "DIAGIT-REQUEST-INVALID"


def test_window_comparison_eight_hour_old_audit_stays_baseline_only(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    service = AuditService(state_dir)
    try:
        _record_run(
            service,
            run_id="run-8h-ago",
            root="/fleet",
            started_at="2026-10-30T23:00:00Z",
            completed_at="2026-10-30T23:00:42Z",
            repos={
                "org-a/alpha": [finding("NO_LICENSE", evidence={"repo": "alpha"})],
                "org-a/beta": [],
            },
        )
        result = service.query(
            WindowComparison(since="2026-10-31T07:00:42Z", until="2026-10-31T09:00:42Z")
        )
    finally:
        service.close()

    assert isinstance(result, dict)
    assert result["status"] == "stale_baseline_only"
    assert result["baseline"] is not None
    assert result["baseline"]["run_id"] == "run-8h-ago"
    assert result["observation"] is None
    assert result["freshness"]["has_baseline_before_window"] is True
    assert result["freshness"]["has_observation_in_window"] is False
    assert result["freshness"]["observation_is_stale"] is True
    assert result["freshness"]["baseline_to_since_seconds"] == 8 * 3600
    assert result["coverage"]["comparable"] is False
    assert result["coverage"]["reason"] == "no_in_window_observation"
    assert result["comparison"]["new"] == []
    assert result["comparison"]["resolved"] == []
    assert result["comparison"]["persistent"] == []
    assert len(result["comparison"]["unknown"]) == 1
    unknown_item = result["comparison"]["unknown"][0]
    assert unknown_item["code"] == "NO_LICENSE"
    assert unknown_item["diagnostic_id"]
    assert unknown_item["observed_in"] == "baseline"


def test_window_comparison_comparable_runs_classify_new_resolved_persistent(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    service = AuditService(state_dir)
    try:
        _record_run(
            service,
            run_id="run-baseline",
            root="/fleet",
            started_at="2026-10-30T23:00:00Z",
            completed_at="2026-10-30T23:00:42Z",
            repos={
                "org-a/alpha": [finding("NO_LICENSE", evidence={"repo": "alpha"})],
                "org-a/beta": [finding("DIRTY_WORKTREE", evidence={"repo": "beta"})],
            },
        )
        _record_run(
            service,
            run_id="run-in-window",
            root="/fleet",
            started_at="2026-10-31T07:05:00Z",
            completed_at="2026-10-31T07:06:00Z",
            repos={
                "org-a/alpha": [finding("DETACHED_HEAD", evidence={"repo": "alpha"})],
                "org-a/beta": [finding("DIRTY_WORKTREE", evidence={"repo": "beta"})],
            },
        )
        _record_run(
            service,
            run_id="run-future",
            root="/fleet",
            started_at="2026-10-31T10:00:00Z",
            completed_at="2026-10-31T10:01:00Z",
            repos={"org-a/alpha": [], "org-a/beta": []},
        )
        result = service.query(
            WindowComparison(since="2026-10-31T07:00:00Z", until="2026-10-31T08:00:00Z")
        )
    finally:
        service.close()

    assert isinstance(result, dict)
    assert result["status"] == "comparable"
    assert result["baseline"]["run_id"] == "run-baseline"
    assert result["observation"]["run_id"] == "run-in-window"
    assert result["coverage"]["comparable"] is True
    assert result["coverage"]["baseline_repository_count"] == 2
    assert result["coverage"]["observation_repository_count"] == 2
    comp = result["comparison"]
    assert comp["counts"] == {"new": 1, "resolved": 1, "persistent": 1, "unknown": 0}
    assert [(x["repository_id"], x["code"]) for x in comp["new"]] == [
        ("org-a/alpha", "DETACHED_HEAD")
    ]
    assert [(x["repository_id"], x["code"]) for x in comp["resolved"]] == [
        ("org-a/alpha", "NO_LICENSE")
    ]
    assert [(x["repository_id"], x["code"]) for x in comp["persistent"]] == [
        ("org-a/beta", "DIRTY_WORKTREE")
    ]
    assert comp["unknown"] == []


def test_window_comparison_scope_change_yields_unknown_never_resolved(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    service = AuditService(state_dir)
    try:
        _record_run(
            service,
            run_id="run-full-baseline",
            root="/fleet",
            started_at="2026-10-30T23:00:00Z",
            completed_at="2026-10-30T23:00:42Z",
            repos={
                "org-a/alpha": [finding("NO_LICENSE", evidence={"repo": "alpha"})],
                "org-a/beta": [finding("DIRTY_WORKTREE", evidence={"repo": "beta"})],
            },
        )
        _record_run(
            service,
            run_id="run-narrow-window",
            root="/fleet",
            started_at="2026-10-31T07:15:00Z",
            completed_at="2026-10-31T07:15:10Z",
            repos={
                "org-a/alpha": [],
            },
        )
        result = service.query(
            WindowComparison(since="2026-10-31T07:00:00Z", until="2026-10-31T08:00:00Z")
        )
    finally:
        service.close()

    assert isinstance(result, dict)
    assert result["status"] == "non_comparable"
    assert result["coverage"]["comparable"] is False
    assert result["coverage"]["reason"] == "scope_changed"
    assert result["coverage"]["missing_in_observation"] == ["org-a/beta"]
    assert result["comparison"]["resolved"] == []
    assert result["comparison"]["new"] == []
    assert result["comparison"]["persistent"] == []
    assert {item["repository_id"] for item in result["comparison"]["unknown"]} == {
        "org-a/alpha",
        "org-a/beta",
    }


def test_window_comparison_partial_run_and_partial_receipt_yield_unknown_never_resolved(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / "state"
    service = AuditService(state_dir)
    try:
        _record_run(
            service,
            run_id="run-base",
            root="/fleet",
            started_at="2026-10-30T23:00:00Z",
            completed_at="2026-10-30T23:00:42Z",
            repos={
                "org-a/alpha": [finding("NO_LICENSE", evidence={"repo": "alpha"})],
                "org-a/beta": [finding("DIRTY_WORKTREE", evidence={"repo": "beta"})],
            },
        )
        # In-window partial run in SQLite (no run_completed emitted)
        _record_run(
            service,
            run_id="run-partial-sql",
            root="/fleet",
            started_at="2026-10-31T07:10:00Z",
            completed_at=None,
            repos={
                "org-a/alpha": [],
            },
        )
        sql_partial = service.query(
            WindowComparison(since="2026-10-31T07:00:00Z", until="2026-10-31T08:00:00Z")
        )
        assert isinstance(sql_partial, dict)
        assert sql_partial["status"] == "partial_observation"
        assert sql_partial["observation"]["incomplete"] is True
        assert sql_partial["coverage"]["comparable"] is False
        assert sql_partial["coverage"]["reason"] == "partial_run"
        assert sql_partial["comparison"]["resolved"] == []
        assert len(sql_partial["comparison"]["unknown"]) == 2

        # Also verify partial receipt on disk later in the same window is picked up read-only
        receipts_dir = state_dir / "receipts"
        receipts_dir.mkdir(parents=True, exist_ok=True)
        in_window_unix = int(
            datetime(2026, 10, 31, 7, 30, 0, tzinfo=UTC).timestamp()
        )
        (receipts_dir / "run-partial-disk.json").write_text(
            json.dumps(
                {
                    "schema": "diagit.audit-receipt/v1",
                    "run_id": "run-partial-disk",
                    "status": "incomplete",
                    "incomplete": True,
                    "created_at_unix": in_window_unix,
                    "updated_at_unix": in_window_unix + 5,
                    "request": {"root": "/fleet", "repositories": []},
                    "completed_observations": {
                        "org-a/alpha": {"outcome": "completed", "snapshot": {"findings": []}}
                    },
                    "coverage": {"status": "incomplete", "incomplete": True, "scanned": 1, "total": 2},
                }
            ),
            encoding="utf-8",
        )
        receipt_partial = service.query(
            WindowComparison(since="2026-10-31T07:00:00Z", until="2026-10-31T08:00:00Z")
        )
    finally:
        service.close()

    assert isinstance(receipt_partial, dict)
    assert receipt_partial["observation"]["run_id"] == "run-partial-disk"
    assert receipt_partial["observation"]["incomplete"] is True
    assert receipt_partial["coverage"]["comparable"] is False
    assert receipt_partial["coverage"]["reason"] == "partial_run"
    assert receipt_partial["comparison"]["resolved"] == []
    assert len(receipt_partial["comparison"]["unknown"]) == 2


def test_window_comparison_utc_boundaries_and_validation(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    service = AuditService(state_dir)
    try:
        # Exactly 1 second before since -> must be baseline
        _record_run(
            service,
            run_id="run-before",
            root="/fleet",
            started_at="2026-10-31T05:59:00Z",
            completed_at="2026-10-31T05:59:59Z",
            repos={"org-a/alpha": [finding("NO_LICENSE", evidence={"repo": "alpha"})]},
        )
        # Exactly at since -> must be observation
        _record_run(
            service,
            run_id="run-at-since",
            root="/fleet",
            started_at="2026-10-31T05:59:50Z",
            completed_at="2026-10-31T06:00:00Z",
            repos={"org-a/alpha": []},
        )
        # Offset timezone normalization: 2026-10-31T08:00:00+02:00 == 06:00:00Z (at until inclusive)
        at_boundaries = service.query(
            WindowComparison(
                since="2026-10-31T08:00:00+02:00",
                until="2026-10-31T06:00:00Z",
            )
        )
        assert isinstance(at_boundaries, dict)
        assert at_boundaries["window"] == {
            "since": "2026-10-31T06:00:00Z",
            "until": "2026-10-31T06:00:00Z",
        }
        assert at_boundaries["baseline"]["run_id"] == "run-before"
        assert at_boundaries["observation"]["run_id"] == "run-at-since"
        assert at_boundaries["coverage"]["comparable"] is True
        assert len(at_boundaries["comparison"]["resolved"]) == 1

        # Add event exactly at until=08:00:00Z and 1s after until
        _record_run(
            service,
            run_id="run-at-until",
            root="/fleet",
            started_at="2026-10-31T07:59:00Z",
            completed_at="2026-10-31T08:00:00Z",
            repos={"org-a/alpha": [finding("DETACHED_HEAD", evidence={"repo": "alpha"})]},
        )
        _record_run(
            service,
            run_id="run-after-until",
            root="/fleet",
            started_at="2026-10-31T08:00:00Z",
            completed_at="2026-10-31T08:00:01Z",
            repos={"org-a/alpha": []},
        )
        until_edge = service.query(
            WindowComparison(since="2026-10-31T06:00:00Z", until="2026-10-31T08:00:00Z")
        )
        assert isinstance(until_edge, dict)
        assert until_edge["observation"]["run_id"] == "run-at-until"
        assert [x["code"] for x in until_edge["comparison"]["new"]] == ["DETACHED_HEAD"]

        with pytest.raises(ValueError, match="UTC"):
            service.query(
                WindowComparison(since="2026-10-31T06:00:00", until="2026-10-31T08:00:00Z")
            )
        with pytest.raises(ValueError, match="after until"):
            service.query(
                WindowComparison(since="2026-10-31T09:00:00Z", until="2026-10-31T08:00:00Z")
            )
    finally:
        service.close()


def test_window_comparison_repository_selectors_and_read_only_guarantee(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    service = AuditService(state_dir)
    try:
        _record_run(
            service,
            run_id="run-base-3",
            root="/nonexistent-fleet",
            started_at="2026-10-30T23:00:00Z",
            completed_at="2026-10-30T23:00:42Z",
            repos={
                "org-a/alpha": [finding("NO_LICENSE", evidence={"repo": "alpha"})],
                "org-a/beta": [finding("DIRTY_WORKTREE", evidence={"repo": "beta"})],
                "org-b/gamma": [finding("DETACHED_HEAD", evidence={"repo": "gamma"})],
            },
        )
        _record_run(
            service,
            run_id="run-obs-2",
            root="/nonexistent-fleet",
            started_at="2026-10-31T07:10:00Z",
            completed_at="2026-10-31T07:11:00Z",
            repos={
                "org-a/alpha": [],
                "org-b/gamma": [finding("DETACHED_HEAD", evidence={"repo": "gamma"})],
            },
        )

        # Qualified selector matches comparable subset org-a/alpha
        qualified = service.query(
            WindowComparison(
                since="2026-10-31T07:00:00Z",
                until="2026-10-31T08:00:00Z",
                repositories=("org-a/alpha",),
            )
        )
        assert isinstance(qualified, dict)
        assert qualified["coverage"]["comparable"] is True
        assert [x["code"] for x in qualified["comparison"]["resolved"]] == ["NO_LICENSE"]

        # Bare-name selector matches org-b/gamma cleanly
        bare = service.query(
            WindowComparison(
                since="2026-10-31T07:00:00Z",
                until="2026-10-31T08:00:00Z",
                repositories=("gamma",),
            )
        )
        assert isinstance(bare, dict)
        assert bare["coverage"]["comparable"] is True
        assert [x["code"] for x in bare["comparison"]["persistent"]] == ["DETACHED_HEAD"]

        # Glob covering org-a/* sees beta missing in observation -> unknown, NOT resolved
        org_glob = service.query(
            WindowComparison(
                since="2026-10-31T07:00:00Z",
                until="2026-10-31T08:00:00Z",
                repositories=("org-a/*",),
            )
        )
        assert isinstance(org_glob, dict)
        assert org_glob["coverage"]["comparable"] is False
        assert org_glob["coverage"]["reason"] == "scope_changed"
        assert org_glob["comparison"]["resolved"] == []
        assert {x["repository_id"] for x in org_glob["comparison"]["unknown"]} == {
            "org-a/alpha",
            "org-a/beta",
        }

        # Read-only guarantee: must never invoke git subprocesses or write new events
        before_events = len(list(service.store.events()))
        with patch(
            "subprocess.run", side_effect=AssertionError("read-only query must not run git/repairs")
        ):
            ro_result = service.query(
                WindowComparison(
                    since="2026-10-31T07:00:00Z",
                    until="2026-10-31T08:00:00Z",
                    repositories=("org-a/alpha",),
                )
            )
        assert isinstance(ro_result, dict)
        assert ro_result["read_only"] is True
        assert len(list(service.store.events())) == before_events

        with _running_api(state_dir, tmp_path) as base_url:
            query_str = urllib.parse.urlencode(
                [
                    ("since", "2026-10-31T07:00:00Z"),
                    ("until", "2026-10-31T08:00:00Z"),
                    ("repository", "gamma"),
                ]
            )
            status, api_payload = _get_json(f"{base_url}/v1/queries/window?{query_str}")
            assert status == 200
            assert api_payload == bare
    finally:
        service.close()


def test_window_query_on_immutable_projection_store_does_not_write(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    service = AuditService(state_dir)
    try:
        _record_run(
            service,
            run_id="run-immutable-baseline",
            root="/nonexistent-fleet",
            started_at="2026-10-31T06:30:00Z",
            completed_at="2026-10-31T06:31:00Z",
            repos={"org-a/alpha": [finding("NO_LICENSE", evidence={"repo": "alpha"})]},
        )
        _record_run(
            service,
            run_id="run-immutable",
            root="/nonexistent-fleet",
            started_at="2026-10-31T07:10:00Z",
            completed_at="2026-10-31T07:11:00Z",
            repos={"org-a/alpha": []},
        )
        projection_file = state_dir / "projection.sqlite3"
        before = projection_file.read_bytes()
    finally:
        service.close()

    projection_file.chmod(0o444)
    state_dir.chmod(0o555)
    try:
        read_only = AuditService(state_dir, read_only=True)
        try:
            result = read_only.query(
                WindowComparison(
                    since="2026-10-31T07:00:00Z",
                    until="2026-10-31T08:00:00Z",
                )
            )
        finally:
            read_only.close()
        assert isinstance(result, dict)
        assert result["read_only"] is True
        assert result["status"] in {"comparable", "covered"}
        assert projection_file.read_bytes() == before
    finally:
        state_dir.chmod(0o755)
        projection_file.chmod(0o644)
