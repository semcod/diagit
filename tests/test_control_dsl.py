from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from diagit.control_dsl import (
    AUTHORITY_SCHEMA,
    ControlPlanError,
    finalize_plan,
    governance_plan,
    load_authority,
    load_plan,
    repair_plan,
    restore_plan,
    write_plan,
)
from diagit.v1 import audit_pb2


def remote_snapshot() -> audit_pb2.RemoteRepositorySnapshot:
    return audit_pb2.RemoteRepositorySnapshot(
        repository_id="subactor/core",
        default_branch="main",
        branches=[
            audit_pb2.BranchSnapshot(name="main", head_sha="a" * 40, merged_into_main=True),
            audit_pb2.BranchSnapshot(name="fix/test", head_sha="b" * 40, merged_into_main=True),
        ],
        open_pull_requests=[
            audit_pb2.PullRequestSnapshot(
                number=41,
                title="Fix",
                head_branch="fix/test",
                head_sha="b" * 40,
                base_branch="main",
            )
        ],
    )


def test_governance_plan_is_deterministic_and_ordered() -> None:
    first = governance_plan("subactor", "run-1", [remote_snapshot()])
    second = governance_plan("subactor", "run-1", [remote_snapshot()])
    assert first == second
    assert first.digest
    assert [action.kind for action in first.actions] == [
        audit_pb2.CONTROL_ACTION_DELETE_BRANCH,
        audit_pb2.CONTROL_ACTION_CLOSE_PULL_REQUEST,
    ]


def test_governance_plan_blocks_unmerged_branch_and_pull_request() -> None:
    snapshot = remote_snapshot()
    snapshot.branches[1].merged_into_main = False
    snapshot.branches[1].ahead_of_main = 2
    snapshot.findings.extend(
        [
            audit_pb2.Finding(
                code="UNMERGED_REMOTE_BRANCH",
                severity=audit_pb2.SEVERITY_ERROR,
                fingerprint="finding-1",
                evidence={"branch": "fix/test"},
            )
        ]
    )
    plan = governance_plan("subactor", "run-1", [snapshot])
    assert not plan.actions
    assert {item.code for item in plan.blockers} == {
        "OPEN_PR_REQUIRES_VALIDATION",
        "UNMERGED_REMOTE_BRANCH",
    }
    assert {item.evidence["repository"] for item in plan.blockers} == {
        "subactor/core"
    }


def test_governance_can_archive_unmerged_branch_before_delete_and_close() -> None:
    snapshot = remote_snapshot()
    snapshot.branches[1].merged_into_main = False
    snapshot.branches[1].ahead_of_main = 2
    plan = governance_plan("subactor", "run-1", [snapshot], archive_unmerged=True)
    assert [action.kind for action in plan.actions] == [
        audit_pb2.CONTROL_ACTION_ARCHIVE_BRANCH,
        audit_pb2.CONTROL_ACTION_DELETE_BRANCH,
        audit_pb2.CONTROL_ACTION_CLOSE_PULL_REQUEST,
    ]
    archive, delete, close = plan.actions
    assert archive.parameters["tag"] == f"diagit/archive/fix/test-{'b' * 12}"
    assert delete.parameters["depends_on_action_id"] == archive.action_id
    assert close.parameters["depends_on_action_id"] == archive.action_id
    steps = {step.id: step for step in plan.process_envelope.uri}
    archive_step = next(step.id for step in steps.values() if step.uri == archive.process_uri)
    assert next(step for step in steps.values() if step.uri == delete.process_uri).depends_on == [
        archive_step
    ]


def test_governance_can_rename_only_default_branch_to_main() -> None:
    snapshot = audit_pb2.RemoteRepositorySnapshot(
        repository_id="subactor/legacy",
        default_branch="master",
        branches=[audit_pb2.BranchSnapshot(name="master", head_sha="c" * 40)],
    )
    plan = governance_plan(
        "subactor", "run-1", [snapshot], rename_default_to_main=True
    )
    assert len(plan.actions) == 1
    assert plan.actions[0].kind == audit_pb2.CONTROL_ACTION_RENAME_BRANCH_TO_MAIN
    assert plan.actions[0].parameters["expected_head"] == "c" * 40


def test_green_unmerged_pull_request_is_never_archived() -> None:
    snapshot = remote_snapshot()
    snapshot.branches[1].merged_into_main = False
    pull = snapshot.open_pull_requests[0]
    pull.mergeable = "MERGEABLE"
    pull.merge_state_status = "CLEAN"
    pull.check_state = "SUCCESS"
    plan = governance_plan("subactor", "run-1", [snapshot], archive_unmerged=True)
    assert not plan.actions
    assert [item.code for item in plan.blockers] == ["PR_GREEN_REQUIRES_MERGE"]
    assert plan.blockers[0].evidence["repository"] == "subactor/core"


def test_requested_changes_are_not_treated_as_green_merge_authority() -> None:
    snapshot = remote_snapshot()
    snapshot.branches[1].merged_into_main = False
    pull = snapshot.open_pull_requests[0]
    pull.mergeable = "MERGEABLE"
    pull.merge_state_status = "CLEAN"
    pull.check_state = "SUCCESS"
    pull.review_decision = "CHANGES_REQUESTED"

    plan = governance_plan("subactor", "run-1", [snapshot])

    assert "PR_GREEN_REQUIRES_MERGE" not in {item.code for item in plan.blockers}
    assert "OPEN_PR_REQUIRES_VALIDATION" in {item.code for item in plan.blockers}


def test_plan_digest_detects_tampering(tmp_path: Path) -> None:
    path = tmp_path / "plan.json"
    write_plan(repair_plan(repository_id="subactor/core", task_id="repair-code", instruction="Fix it"), path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["actions"][0]["parameters"]["instruction"] = "Different"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ControlPlanError, match="digest"):
        load_plan(path)


def test_aql_denial_fails_closed_even_with_recomputed_digest(tmp_path: Path) -> None:
    path = tmp_path / "plan.json"
    plan = repair_plan(repository_id="subactor/core", task_id="repair-code", instruction="Fix it")
    plan.process_envelope.aql[0].allow.clear()
    write_plan(finalize_plan(plan), path)
    with pytest.raises(ControlPlanError, match="AQL denies"):
        load_plan(path)


def test_authority_is_private_expiring_and_bound_to_plan(tmp_path: Path) -> None:
    plan = repair_plan(repository_id="subactor/core", task_id="repair-code", instruction="Fix it")
    grant = tmp_path / "grant.json"
    grant.write_text(
        json.dumps(
            {
                "schema": AUTHORITY_SCHEMA,
                "grant_id": "grant-1",
                "approved_by": "human:founder",
                "organization": "subactor",
                "plan_digest": plan.digest,
                "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
                "actions": ["CONTROL_ACTION_SUBMIT_REPAIR"],
            }
        ),
        encoding="utf-8",
    )
    grant.chmod(0o600)
    assert load_authority(grant, plan)["grant_id"] == "grant-1"
    grant.chmod(0o644)
    with pytest.raises(ControlPlanError, match="group or others"):
        load_authority(grant, plan)


def test_restore_plan_is_authority_gated_and_exact_sha_bound() -> None:
    plan = restore_plan(
        repository_id="subactor/core",
        branch="fix/recover",
        tag="diagit/archive/fix/recover-abc123",
        expected_head="d" * 40,
    )
    assert plan.actions[0].kind == audit_pb2.CONTROL_ACTION_RESTORE_BRANCH
    assert plan.actions[0].parameters["expected_head"] == "d" * 40
    assert plan.process_envelope.aql[0].allow == ["github.branch.restore"]
