from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from diagit.application.control_service import ControlService
from diagit.application.service import AuditService
from diagit.cli import main
from diagit.control_dsl import AUTHORITY_SCHEMA, load_plan
from diagit.infrastructure.github import GitHubCliProvider, remote_findings
from diagit.messages import AuditFleet
from diagit.v1 import audit_pb2


class FakeGitHub:
    def __init__(self) -> None:
        self.closed: list[tuple[str, int, str]] = []
        self.deleted: list[tuple[str, str, str]] = []
        self.archived: list[tuple[str, str, str, str]] = []
        self.restored: list[tuple[str, str, str, str]] = []
        self.renamed: list[tuple[str, str, str]] = []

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

    def archive_branch(
        self, repository_id: str, branch: str, expected_head: str, tag: str
    ) -> str:
        self.archived.append((repository_id, branch, expected_head, tag))
        return "archived"

    def restore_branch(
        self, repository_id: str, branch: str, expected_head: str, tag: str
    ) -> str:
        self.restored.append((repository_id, branch, expected_head, tag))
        return "restored"

    def rename_branch_to_main(
        self, repository_id: str, branch: str, expected_head: str
    ) -> str:
        self.renamed.append((repository_id, branch, expected_head))
        return "renamed"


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


def test_github_provider_injects_a_cached_vault_lease_only_into_process_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    leases: list[str] = []
    environments: list[dict[str, str]] = []
    commands: list[object] = []

    def credential() -> str:
        leases.append("requested")
        return "provider-token"

    def run(command: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        environments.append(kwargs["env"])
        return subprocess.CompletedProcess(command, 0, "{}", "")

    monkeypatch.setattr(subprocess, "run", run)
    provider = GitHubCliProvider(credential_provider=credential)
    provider._run(("api", "graphql"))
    provider._run(("api", "graphql"))
    assert leases == ["requested"]
    assert [environment["GH_TOKEN"] for environment in environments] == [
        "provider-token", "provider-token"
    ]
    assert "provider-token" not in repr(commands)


def test_remote_audit_plan_apply_and_rebuild(tmp_path: Path) -> None:
    github = FakeGitHub()
    service = ControlService(tmp_path / "state", github)
    audited = service.audit_organization("subactor")
    assert audited["repository_count"] == 1
    summary = service.organization_summary("subactor")
    assert summary["extra_branch_count"] == 1
    assert summary["open_pull_request_count"] == 1
    assert summary["finding_count"] == 4
    assert summary["finding_codes"] == {
        "EXTRA_REMOTE_BRANCHES": 1,
        "OPEN_PULL_REQUEST": 1,
        "PR_CHECKS_MISSING": 1,
        "PR_MERGEABILITY_UNKNOWN": 1,
    }
    assert summary["diagnostic_ids"]["DIAGIT-PR-006"] == 1
    findings = service.organization_findings("subactor")
    assert [item["code"] for item in findings] == [
        "EXTRA_REMOTE_BRANCHES",
        "OPEN_PULL_REQUEST",
        "PR_CHECKS_MISSING",
        "PR_MERGEABILITY_UNKNOWN",
    ]
    assert all(item["repository_id"] == "subactor/core" for item in findings)
    assert service.organization_findings(
        "subactor", severity="SEVERITY_WARNING", limit=1, offset=1
    )[0]["code"] == "OPEN_PULL_REQUEST"
    assert service.organization_findings("subactor", code="OPEN_PULL_REQUEST")[0][
        "diagnostic_id"
    ] == "DIAGIT-PR-001"
    with pytest.raises(ValueError, match="unknown severity"):
        service.organization_findings("subactor", severity="urgent")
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


def test_remote_findings_cli_reads_projected_audit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    state_dir = tmp_path / "state"
    service = ControlService(state_dir, FakeGitHub())
    service.audit_organization("subactor")
    service.close()

    assert main(
        [
            "--state-dir",
            str(state_dir),
            "remote",
            "findings",
            "--organization",
            "subactor",
            "--code",
            "OPEN_PULL_REQUEST",
        ]
    ) == 0
    payload = json.loads(capsys.readouterr().out)
    assert len(payload) == 1
    assert payload[0]["repository_id"] == "subactor/core"
    assert payload[0]["code"] == "OPEN_PULL_REQUEST"

    assert main(
        [
            "--state-dir",
            str(state_dir),
            "uri",
            "diagit://github/subactor/query/findings?code=PR_CHECKS_MISSING",
        ]
    ) == 0
    payload = json.loads(capsys.readouterr().out)
    assert len(payload) == 1
    assert payload[0]["code"] == "PR_CHECKS_MISSING"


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


def test_repair_plans_are_derived_from_registered_findings(tmp_path: Path) -> None:
    class RepairableGitHub(FakeGitHub):
        @staticmethod
        def audit_organization(organization: str) -> list[audit_pb2.RemoteRepositorySnapshot]:
            snapshot = audit_pb2.RemoteRepositorySnapshot(
                repository_id=f"{organization}/core",
                default_branch="main",
                branches=[
                    audit_pb2.BranchSnapshot(
                        name="main", head_sha="a" * 40, merged_into_main=True
                    ),
                    audit_pb2.BranchSnapshot(
                        name="fix/broken", head_sha="b" * 40, merged_into_main=False
                    ),
                ],
            )
            snapshot.findings.extend(remote_findings(snapshot))
            return [snapshot]

    service = ControlService(tmp_path / "state", RepairableGitHub())
    audit = service.audit_organization("subactor")
    output_dir = tmp_path / "repairs"
    result = service.generate_repair_plans_from_findings("subactor", output_dir)
    assert result["source_run_id"] == audit["run_id"]
    assert result["plan_count"] == 1
    assert result["finding_count"] == 1
    assert result["plans"][0]["diagnostic_ids"] == ["DIAGIT-GOV-003"]
    manifest = json.loads((output_dir / "manifest.json").read_text())
    assert manifest["schema"] == "diagit.repair-plan-set/v1"
    assert (output_dir / "manifest.json").stat().st_mode & 0o077 == 0
    plan = load_plan(output_dir / "subactor--core.repair.json")
    assert plan.source_run_id == audit["run_id"]
    instruction = plan.actions[0].parameters["instruction"]
    assert "DIAGIT-GOV-003 UNMERGED_REMOTE_BRANCH x1" in instruction
    assert "branch=fix/broken" in instruction
    assert len(instruction) <= 2000
    assert plan.process_envelope.aql[0].model == "diagit-repair-delegation.pl.aql"
    service.close()


def test_repair_plan_set_rejects_non_delegable_diagnostic(tmp_path: Path) -> None:
    service = ControlService(tmp_path / "state", FakeGitHub())
    service.audit_organization("subactor")
    with pytest.raises(ValueError, match="not delegable"):
        service.generate_repair_plans_from_findings(
            "subactor", tmp_path / "repairs", codes=["OPEN_PULL_REQUEST"]
        )
    service.close()


def test_local_repair_plan_set_filters_repository_and_diagnostic(
    fleet: Path, tmp_path: Path
) -> None:
    repo = fleet / "example" / "demo"
    (repo / "client.py").write_text(
        'import requests\nendpoint = "https://openrouter.ai/api/v1"\n'
        "requests.post(endpoint)\n",
        encoding="utf-8",
    )
    subprocess.run(("git", "-C", str(repo), "add", "client.py"), check=True)
    subprocess.run(("git", "-C", str(repo), "commit", "-m", "openrouter"), check=True)
    state = tmp_path / "state"
    audit = AuditService(state)
    audited = audit.execute(AuditFleet(fleet, workers=1))
    audit.close()

    service = ControlService(state, FakeGitHub())
    result = service.generate_local_repair_plans_from_findings(
        tmp_path / "plans",
        codes=["OPENROUTER_APP_IDENTITY_MISSING"],
        organizations=["example"],
        repositories=["example/d*"],
    )
    assert result["source_run_id"] == audited["run_id"]
    assert result["organization"] == "example"
    assert result["plan_count"] == 1
    assert result["plans"][0]["repository_id"] == "example/demo"
    plan = load_plan(tmp_path / "plans" / "example--demo.repair.json")
    instruction = plan.actions[0].parameters["instruction"]
    assert plan.actions[0].parameters["task_id"] == "0003_python-domain-tickets"
    assert "DIAGIT-LLM-001 OPENROUTER_APP_IDENTITY_MISSING" in instruction
    assert "default_app_name=demo" in instruction
    service.close()


def test_branch_delete_tolerates_bounded_eventual_consistency(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("diagit.infrastructure.github.time.sleep", lambda _: None)

    class EventuallyConsistentGitHub(GitHubCliProvider):
        def __init__(self) -> None:
            self.reads = 0

        def _run(self, args: Sequence[str], *, allow_failure: bool = False) -> str:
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
        def _run(self, args: Sequence[str], *, allow_failure: bool = False) -> str:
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


def test_remote_audit_captures_pull_request_review_decision() -> None:
    class ReviewDecisionGitHub(GitHubCliProvider):
        def _run(self, args: Sequence[str], *, allow_failure: bool = False) -> str:
            endpoint = next((arg for arg in args if arg.startswith("repos/")), "")
            if endpoint:
                assert allow_failure is True
                return json.dumps({"ahead_by": 1, "behind_by": 0})
            query = next(arg.removeprefix("query=") for arg in args if arg.startswith("query="))
            if "organization(login:" in query:
                assert "reviewDecision" in query
                return json.dumps(
                    {
                        "data": {
                            "organization": {
                                "repositories": {
                                    "pageInfo": {"hasNextPage": False},
                                    "nodes": [
                                        {
                                            "name": "account-runtime",
                                            "isArchived": False,
                                            "defaultBranchRef": {"name": "main"},
                                            "refs": {
                                                "pageInfo": {"hasNextPage": False},
                                                "nodes": [
                                                    {"name": "main", "target": {"oid": "a" * 40}},
                                                    {"name": "ticket/001", "target": {"oid": "b" * 40}},
                                                ],
                                            },
                                            "pullRequests": {
                                                "pageInfo": {"hasNextPage": False},
                                                "nodes": [
                                                    {
                                                        "number": 1,
                                                        "headRefName": "ticket/001",
                                                        "headRefOid": "b" * 40,
                                                        "baseRefName": "main",
                                                        "mergeable": "MERGEABLE",
                                                        "mergeStateStatus": "CLEAN",
                                                        "reviewDecision": "CHANGES_REQUESTED",
                                                    }
                                                ],
                                            },
                                        }
                                    ],
                                }
                            }
                        }
                    }
                )
            assert "statusCheckRollup" in query
            return json.dumps(
                {
                    "data": {
                        "repository": {
                            "pullRequests": {
                                "pageInfo": {"hasNextPage": False, "endCursor": None},
                                "nodes": [
                                    {
                                        "number": 1,
                                        "commits": {
                                            "nodes": [
                                                {
                                                    "commit": {
                                                        "statusCheckRollup": {"state": "SUCCESS"}
                                                    }
                                                }
                                            ]
                                        },
                                    }
                                ],
                            }
                        }
                    }
                }
            )

    snapshot = ReviewDecisionGitHub().audit_organization("wellmanifest")[0]

    assert snapshot.open_pull_requests[0].review_decision == "CHANGES_REQUESTED"
    codes = {item.code for item in snapshot.findings}
    assert "PR_CHANGES_REQUESTED" in codes
    assert "PR_GREEN_MERGEABLE" not in codes


def test_archive_branch_requires_exact_head_and_validates_tag_readback() -> None:
    class ArchiveGitHub(GitHubCliProvider):
        def __init__(self) -> None:
            self.created = False

        def _run(self, args: Sequence[str], *, allow_failure: bool = False) -> str:
            endpoint = next((item for item in args if item.startswith("repos/")), "")
            if "/git/ref/heads/" in endpoint:
                return json.dumps({"ref": "refs/heads/fix/test", "object": {"sha": "b" * 40}})
            if "/git/ref/tags/" in endpoint:
                if not self.created:
                    return ""
                return json.dumps(
                    {
                        "ref": f"refs/tags/diagit/archive/fix/test-{'b' * 12}",
                        "object": {"sha": "b" * 40},
                    }
                )
            if endpoint.endswith("/git/refs") and "POST" in args:
                self.created = True
                return "{}"
            raise AssertionError(args)

    tag = f"diagit/archive/fix/test-{'b' * 12}"
    github = ArchiveGitHub()
    assert github.archive_branch("subactor/core", "fix/test", "b" * 40, tag) == "archived"
    assert github.created is True


def test_archive_governance_applies_archive_before_delete_and_close(tmp_path: Path) -> None:
    class UnmergedGitHub(FakeGitHub):
        @staticmethod
        def audit_organization(organization: str) -> list[audit_pb2.RemoteRepositorySnapshot]:
            snapshot = audit_pb2.RemoteRepositorySnapshot(
                repository_id=f"{organization}/core",
                default_branch="main",
                branches=[
                    audit_pb2.BranchSnapshot(name="main", head_sha="a" * 40, merged_into_main=True),
                    audit_pb2.BranchSnapshot(
                        name="fix/test", head_sha="b" * 40, ahead_of_main=1
                    ),
                ],
                open_pull_requests=[
                    audit_pb2.PullRequestSnapshot(
                        number=7, head_branch="fix/test", head_sha="b" * 40
                    )
                ],
            )
            snapshot.findings.extend(remote_findings(snapshot))
            return [snapshot]

    github = UnmergedGitHub()
    service = ControlService(tmp_path / "state", github)
    service.audit_organization("subactor")
    plan_path = tmp_path / "archive.json"
    generated = service.generate_governance_plan(
        "subactor", plan_path, archive_unmerged=True
    )
    grant_path = tmp_path / "grant.json"
    authority(
        grant_path,
        generated["digest"],
        [
            "CONTROL_ACTION_ARCHIVE_BRANCH",
            "CONTROL_ACTION_DELETE_BRANCH",
            "CONTROL_ACTION_CLOSE_PULL_REQUEST",
        ],
    )
    result = service.apply_plan(plan_path, grant_path)
    assert result["status"] == "validated"
    assert github.archived == [
        ("subactor/core", "fix/test", "b" * 40, f"diagit/archive/fix/test-{'b' * 12}")
    ]
    assert github.deleted == [("subactor/core", "fix/test", "b" * 40)]
    assert github.closed == [("subactor/core", 7, "b" * 40)]
    service.close()


def test_restore_plan_applies_through_control_service(tmp_path: Path) -> None:
    github = FakeGitHub()
    service = ControlService(tmp_path / "state", github)
    plan_path = tmp_path / "restore.json"
    generated = service.generate_restore_plan(
        "subactor/core",
        "fix/recover",
        "diagit/archive/fix/recover-abc123",
        "d" * 40,
        plan_path,
    )
    grant_path = tmp_path / "grant.json"
    authority(grant_path, generated["digest"], ["CONTROL_ACTION_RESTORE_BRANCH"])
    assert service.apply_plan(plan_path, grant_path)["status"] == "validated"
    assert github.restored == [
        ("subactor/core", "fix/recover", "d" * 40, "diagit/archive/fix/recover-abc123")
    ]
    service.close()


def test_default_branch_rename_applies_through_control_service(tmp_path: Path) -> None:
    class LegacyGitHub(FakeGitHub):
        @staticmethod
        def audit_organization(organization: str) -> list[audit_pb2.RemoteRepositorySnapshot]:
            snapshot = audit_pb2.RemoteRepositorySnapshot(
                repository_id=f"{organization}/legacy",
                default_branch="master",
                branches=[audit_pb2.BranchSnapshot(name="master", head_sha="e" * 40)],
            )
            snapshot.findings.extend(remote_findings(snapshot))
            return [snapshot]

    github = LegacyGitHub()
    service = ControlService(tmp_path / "state", github)
    service.audit_organization("subactor")
    plan_path = tmp_path / "rename.json"
    generated = service.generate_governance_plan(
        "subactor", plan_path, rename_default_to_main=True
    )
    grant_path = tmp_path / "grant.json"
    authority(grant_path, generated["digest"], ["CONTROL_ACTION_RENAME_BRANCH_TO_MAIN"])
    assert service.apply_plan(plan_path, grant_path)["status"] == "validated"
    assert github.renamed == [("subactor/legacy", "master", "e" * 40)]
    service.close()


@pytest.mark.parametrize(
    (
        "mergeable",
        "merge_state",
        "check_state",
        "review_decision",
        "draft",
        "expected",
    ),
    [
        ("MERGEABLE", "CLEAN", "SUCCESS", "APPROVED", False, "PR_GREEN_MERGEABLE"),
        ("MERGEABLE", "UNSTABLE", "FAILURE", "", False, "PR_CHECKS_FAILED"),
        ("MERGEABLE", "BLOCKED", "PENDING", "", False, "PR_CHECKS_PENDING"),
        ("MERGEABLE", "BLOCKED", "", "", False, "PR_CHECKS_MISSING"),
        ("CONFLICTING", "DIRTY", "SUCCESS", "", False, "PR_MERGE_CONFLICT"),
        ("UNKNOWN", "UNKNOWN", "", "", False, "PR_MERGEABILITY_UNKNOWN"),
        ("MERGEABLE", "CLEAN", "SUCCESS", "CHANGES_REQUESTED", False, "PR_CHANGES_REQUESTED"),
        ("MERGEABLE", "CLEAN", "SUCCESS", "REVIEW_REQUIRED", False, "PR_REVIEW_REQUIRED"),
    ],
)
def test_pull_request_diagnostics_are_standardized(
    mergeable: str,
    merge_state: str,
    check_state: str,
    review_decision: str,
    draft: bool,
    expected: str,
) -> None:
    snapshot = audit_pb2.RemoteRepositorySnapshot(
        repository_id="subactor/core",
        default_branch="main",
        branches=[audit_pb2.BranchSnapshot(name="main", head_sha="a" * 40)],
        open_pull_requests=[
            audit_pb2.PullRequestSnapshot(
                number=1,
                head_branch="fix/test",
                head_sha="b" * 40,
                mergeable=mergeable,
                merge_state_status=merge_state,
                check_state=check_state,
                review_decision=review_decision,
                draft=draft,
            )
        ],
    )
    findings = remote_findings(snapshot, now=datetime(2026, 8, 8, tzinfo=UTC))
    item = next(item for item in findings if item.code == expected)
    assert item.diagnostic_id.startswith("DIAGIT-PR-")


def test_requested_changes_cannot_be_reported_as_green() -> None:
    snapshot = audit_pb2.RemoteRepositorySnapshot(
        repository_id="wellmanifest/account-runtime",
        default_branch="main",
        branches=[audit_pb2.BranchSnapshot(name="main", head_sha="a" * 40)],
        open_pull_requests=[
            audit_pb2.PullRequestSnapshot(
                number=1,
                head_branch="ticket/001-account-runtime-standard",
                head_sha="b" * 40,
                mergeable="MERGEABLE",
                merge_state_status="CLEAN",
                check_state="SUCCESS",
                review_decision="CHANGES_REQUESTED",
            )
        ],
    )

    codes = {item.code for item in remote_findings(snapshot)}

    assert "PR_CHANGES_REQUESTED" in codes
    assert "PR_GREEN_MERGEABLE" not in codes


def test_stale_draft_uses_bounded_age_rule() -> None:
    snapshot = audit_pb2.RemoteRepositorySnapshot(
        repository_id="subactor/core",
        default_branch="main",
        branches=[audit_pb2.BranchSnapshot(name="main", head_sha="a" * 40)],
        open_pull_requests=[
            audit_pb2.PullRequestSnapshot(
                number=1,
                head_branch="fix/test",
                head_sha="b" * 40,
                draft=True,
                updated_at="2026-06-01T00:00:00Z",
            )
        ],
    )
    codes = {
        item.code
        for item in remote_findings(snapshot, now=datetime(2026, 8, 8, tzinfo=UTC))
    }
    assert "PR_DRAFT_STALE" in codes


def test_pull_check_details_are_fetched_in_bounded_pages() -> None:
    class PullDetailsGitHub(GitHubCliProvider):
        def __init__(self) -> None:
            self.calls = 0

        def _run(self, args: Sequence[str], *, allow_failure: bool = False) -> str:
            self.calls += 1
            second = any(item == "after=cursor-1" for item in args)
            number = 2 if second else 1
            state = "FAILURE" if second else "SUCCESS"
            return json.dumps(
                {
                    "data": {
                        "repository": {
                            "pullRequests": {
                                "pageInfo": {
                                    "hasNextPage": not second,
                                    "endCursor": None if second else "cursor-1",
                                },
                                "nodes": [
                                    {
                                        "number": number,
                                        "commits": {
                                            "nodes": [
                                                {
                                                    "commit": {
                                                        "statusCheckRollup": {"state": state}
                                                    }
                                                }
                                            ]
                                        },
                                    }
                                ],
                            }
                        }
                    }
                }
            )

    github = PullDetailsGitHub()
    assert github._pull_check_states(owner="subactor", repository="core") == {
        1: "SUCCESS",
        2: "FAILURE",
    }
    assert github.calls == 2
