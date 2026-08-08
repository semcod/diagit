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
        audit_pb2.CONTROL_ACTION_CLOSE_PULL_REQUEST,
        audit_pb2.CONTROL_ACTION_DELETE_BRANCH,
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
