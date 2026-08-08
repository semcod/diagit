from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from diagit.application.control_service import ControlService
from diagit.control_dsl import AUTHORITY_SCHEMA
from diagit.infrastructure.github import GitHubCliProvider, remote_findings
from diagit.v1 import audit_pb2


class FakeGitHub:
    def __init__(self) -> None:
        self.closed: list[tuple[str, int, str]] = []
        self.deleted: list[tuple[str, str, str]] = []

    @staticmethod
    def audit_organization(organization: str) -> list[audit_pb2.RemoteRepositorySnapshot]:
        snapshot = audit_pb2.RemoteRepositorySnapshot(
            repository_id=f"{organization}/core",
            default_branch="main",
            branches=[
                audit_pb2.BranchSnapshot(name="main", head_sha="a" * 40, merged_into_main=True),
                audit_pb2.BranchSnapshot(name="fix/test", head_sha="b" * 40, merged_into_main=True),
            ],
            open_pull_requests=[
                audit_pb2.PullRequestSnapshot(number=7, head_branch="fix/test", head_sha="b" * 40)
            ],
        )
        snapshot.findings.extend(remote_findings(snapshot))
        return [snapshot]

    def close_pull_request(self, repository_id: str, number: int, expected_head: str) -> str:
        self.closed.append((repository_id, number, expected_head))
        return "closed"

    def delete_branch(self, repository_id: str, branch: str, expected_head: str) -> str:
        self.deleted.append((repository_id, branch, expected_head))
        return "deleted"


class FakeOneDev:
    def __init__(self) -> None:
        self.submissions: list[tuple[str, str, str, dict[str, object], str, str, str]] = []

    def submit_repair(
        self,
        repository_id: str,
        task_id: str,
        instruction: str,
        process_envelope: dict[str, object],
        plan_digest: str,
        grant_id: str,
        approved_by: str,
    ) -> str:
        self.submissions.append(
            (
                repository_id,
                task_id,
                instruction,
                process_envelope,
                plan_digest,
                grant_id,
                approved_by,
            )
        )
        return "web-20260808-test"

    @staticmethod
    def status() -> dict[str, object]:
        return {
            "task_control_available": True,
            "repositories": [
                {"full_name": "subactor/core", "execution_eligible": True},
                {"full_name": "subactor/views", "execution_eligible": False},
            ],
        }


def authority(path: Path, digest: str, actions: list[str]) -> None:
    path.write_text(
        json.dumps(
            {
                "schema": AUTHORITY_SCHEMA,
                "grant_id": "grant-test",
                "approved_by": "human:test",
                "organization": "subactor",
                "plan_digest": digest,
                "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
                "actions": actions,
            }
        ),
        encoding="utf-8",
    )
    path.chmod(0o600)


def test_remote_audit_plan_apply_and_rebuild(tmp_path: Path) -> None:
    github = FakeGitHub()
    service = ControlService(tmp_path / "state", github)
    audited = service.audit_organization("subactor")
    assert audited["repository_count"] == 1
    summary = service.organization_summary("subactor")
    assert summary["extra_branch_count"] == 1
    assert summary["open_pull_request_count"] == 1
    plan_path = tmp_path / "governance.json"
    generated = service.generate_governance_plan("subactor", plan_path)
    assert generated["action_count"] == 2
    grant_path = tmp_path / "grant.json"
    authority(
        grant_path,
        generated["digest"],
        ["CONTROL_ACTION_CLOSE_PULL_REQUEST", "CONTROL_ACTION_DELETE_BRANCH"],
    )
    applied = service.apply_plan(plan_path, grant_path)
    assert applied["status"] == "validated"
    assert github.closed == [("subactor/core", 7, "b" * 40)]
    assert github.deleted == [("subactor/core", "fix/test", "b" * 40)]
    with pytest.raises(ValueError, match="already validated"):
        service.apply_plan(plan_path, grant_path)
    service.projection.rebuild(service.store.events())
    assert service.organization_summary("subactor")["repository_count"] == 1
    service.close()


def test_repair_plan_submits_to_onedev_lifecycle(tmp_path: Path) -> None:
    onedev = FakeOneDev()
    service = ControlService(tmp_path / "state", FakeGitHub(), onedev)
    plan_path = tmp_path / "repair.json"
    generated = service.generate_repair_plan(
        "subactor/core", "repair-code", "Repair the diagnosed invariant.", plan_path
    )
    grant_path = tmp_path / "grant.json"
    authority(grant_path, generated["digest"], ["CONTROL_ACTION_SUBMIT_REPAIR"])
    result = service.apply_plan(plan_path, grant_path)
    assert result["status"] == "submitted"
    submission = onedev.submissions[0]
    assert submission[:3] == ("subactor/core", "repair-code", "Repair the diagnosed invariant.")
    assert submission[3]["schema"] == "subactor.process-envelope.v2"
    assert submission[4] == generated["digest"]
    assert submission[5:] == ("grant-test", "human:test")
    assert service.audit_onedev() == {
        "status": "ready",
        "repository_count": 2,
        "execution_eligible_count": 1,
        "execution_eligible_repositories": ["subactor/core"],
        "task_control_available": True,
        "task_control_error": "",
        "findings": [],
    }
    service.close()


def test_branch_delete_tolerates_bounded_eventual_consistency(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("diagit.infrastructure.github.time.sleep", lambda _: None)

    class EventuallyConsistentGitHub(GitHubCliProvider):
        def __init__(self) -> None:
            self.reads = 0

        def _run(self, args: tuple[str, ...], *, allow_failure: bool = False) -> str:
            if "DELETE" in args:
                return ""
            self.reads += 1
            if self.reads <= 2:
                return json.dumps({"object": {"sha": "b" * 40}})
            return ""

    github = EventuallyConsistentGitHub()
    assert github.delete_branch("subactor/core", "fix/test", "b" * 40) == "deleted"
    assert github.reads == 3


def test_remote_audit_paginates_branches_and_keeps_disconnected_history() -> None:
    class PaginatedGitHub(GitHubCliProvider):
        def _run(self, args: tuple[str, ...], *, allow_failure: bool = False) -> str:
            endpoint = next((arg for arg in args if arg.startswith("repos/")), "")
            if endpoint:
                assert allow_failure is True
                return ""
            query = next(arg.removeprefix("query=") for arg in args if arg.startswith("query="))
            if "organization(login:" in query:
                return json.dumps(
                    {
                        "data": {
                            "organization": {
                                "repositories": {
                                    "pageInfo": {"hasNextPage": False},
                                    "nodes": [
                                        {
                                            "name": "core",
                                            "isArchived": False,
                                            "defaultBranchRef": {"name": "main"},
                                            "refs": {
                                                "pageInfo": {
                                                    "hasNextPage": True,
                                                    "endCursor": "cursor-1",
                                                },
                                                "nodes": [
                                                    {"name": "main", "target": {"oid": "a" * 40}}
                                                ],
                                            },
                                            "pullRequests": {
                                                "pageInfo": {"hasNextPage": False},
                                                "nodes": [],
                                            },
                                        }
                                    ],
                                }
                            }
                        }
                    }
                )
            return json.dumps(
                {
                    "data": {
                        "repository": {
                            "refs": {
                                "pageInfo": {"hasNextPage": False, "endCursor": None},
                                "nodes": [
                                    {"name": "orphan", "target": {"oid": "b" * 40}}
                                ],
                            }
                        }
                    }
                }
            )

    snapshots = PaginatedGitHub().audit_organization("subactor")
    assert [branch.name for branch in snapshots[0].branches] == ["main", "orphan"]
    orphan = snapshots[0].branches[1]
    assert orphan.merged_into_main is False
    assert orphan.ahead_of_main == 1
    assert "UNMERGED_REMOTE_BRANCH" in {item.code for item in snapshots[0].findings}
