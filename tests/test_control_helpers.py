"""Cross-phase invariants for the public plan and projection APIs."""
from pathlib import Path

from diagit.control_dsl import governance_plan
from diagit.infrastructure.projection import Projection
from diagit.v1 import audit_pb2


def test_archive_dependencies_match_both_branch_and_head() -> None:
    snapshot = audit_pb2.RemoteRepositorySnapshot(repository_id="example/repo", default_branch="main")
    snapshot.branches.add(name="feature", head_sha="a" * 40)
    for number, head in [(2, "b" * 40), (1, "a" * 40)]:
        snapshot.open_pull_requests.add(number=number, head_branch="feature", head_sha=head)
    plan = governance_plan("example", "run", [snapshot], archive_unmerged=True)
    archive, delete, close = plan.actions
    assert [action.kind for action in plan.actions] == [
        audit_pb2.CONTROL_ACTION_ARCHIVE_BRANCH,
        audit_pb2.CONTROL_ACTION_DELETE_BRANCH,
        audit_pb2.CONTROL_ACTION_CLOSE_PULL_REQUEST,
    ]
    assert delete.parameters["depends_on_action_id"] == archive.action_id
    assert close.parameters["depends_on_action_id"] == archive.action_id
    assert close.parameters["number"] == "1"
    assert [(item.code, item.evidence["number"]) for item in plan.blockers] == [
        ("OPEN_PR_REQUIRES_VALIDATION", "2")
    ]


def test_window_uses_latest_receipt_for_completed_run_without_mutation(tmp_path: Path) -> None:
    projection = Projection(tmp_path / "projection.db")
    try:
        start = audit_pb2.AuditEvent(sequence=1, run_started=audit_pb2.AuditRunStarted(run_id="r", root="x"))
        start.occurred_at.FromJsonString("2026-12-01T10:00:00Z")
        end = audit_pb2.AuditEvent(sequence=2, run_completed=audit_pb2.AuditRunCompleted(run_id="r"))
        end.occurred_at.FromJsonString("2026-12-01T10:02:00Z")
        projection.apply([start, end])
        changes = projection.connection.total_changes
        complete: dict[str, object] = {"run_id": "r", "status": "complete"}
        incomplete: dict[str, object] = {"run_id": "r", "incomplete": True}
        for receipts, count in [([complete, incomplete], 1), ([incomplete, complete], 0)]:
            report = projection.window_comparison(
                "2026-12-01T10:00:00Z", "2026-12-01T10:02:00Z", root="x", partial_receipts=receipts
            )
            assert report["freshness"]["in_window_incomplete_count"] == count
            assert report["freshness"]["in_window_complete_count"] == 1 - count
        assert projection.last_sequence == 2
        assert projection.connection.total_changes == changes
    finally:
        projection.close()
