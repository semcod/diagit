from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, TypedDict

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

    def audit_repositories(
        self, organization: str, repository_ids: Sequence[str]
    ) -> list[audit_pb2.RemoteRepositorySnapshot]:
        requested = set(repository_ids)
        return [
            snapshot
            for snapshot in self.audit_organization(organization)
            if snapshot.repository_id in requested
        ]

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

    def count_commits(
        self,
        repository_id: str,
        actor: str,
        since: datetime,
        until: datetime,
    ) -> tuple[int, list[dict[str, Any]]]:
        return 0, []

    def rename_branch_to_main(
        self, repository_id: str, branch: str, expected_head: str
    ) -> str:
        self.renamed.append((repository_id, branch, expected_head))
        return "renamed"


class Submission(TypedDict):
    repository_id: str
    task_id: str
    instruction: str
    process_envelope: dict[str, object]
    plan_digest: str
    grant_id: str
    approved_by: str
    governance_bindings: dict[str, str]
    authority_grant: dict[str, object]


class FakeOneDev:
    def __init__(self) -> None:
        self.submissions: list[Submission] = []
        self.status_payload: dict[str, object] = {
            "task_control_available": True,
            "tasks": [
                {
                    "task_id": "0018_governed-repository-remediation",
                    "status": "ready",
                },
                {"task_id": "repair-code", "status": "ready"},
            ],
            "repositories": [
                {"full_name": "subactor/core", "execution_eligible": True},
                {"full_name": "subactor/views", "execution_eligible": False},
            ],
            "executions": [],
        }

    def submit_repair(
        self,
        repository_id: str,
        task_id: str,
        instruction: str,
        process_envelope: dict[str, object],
        plan_digest: str,
        grant_id: str,
        approved_by: str,
        governance_bindings: dict[str, str],
        authority_grant: dict[str, object],
    ) -> str:
        self.submissions.append(
            {
                "repository_id": repository_id,
                "task_id": task_id,
                "instruction": instruction,
                "process_envelope": process_envelope,
                "plan_digest": plan_digest,
                "grant_id": grant_id,
                "approved_by": approved_by,
                "governance_bindings": governance_bindings,
                "authority_grant": authority_grant,
            }
        )
        return "web-20260808-test"

    def status(self) -> dict[str, object]:
        return self.status_payload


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
    provider._run(("api", "user"))
    provider._run(("api", "user"))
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
    assert submission["repository_id"] == "subactor/core"
    assert submission["task_id"] == "repair-code"
    assert submission["instruction"] == "Repair the diagnosed invariant."
    assert submission["process_envelope"]["schema"] == "subactor.process-envelope.v2"
    assert submission["plan_digest"] == generated["digest"]
    assert submission["grant_id"] == "grant-test"
    assert submission["approved_by"] == "human:test"
    assert submission["governance_bindings"] == {}
    assert submission["authority_grant"]["plan_digest"] == generated["digest"]
    assert service.audit_onedev() == {
        "status": "ready",
        "repository_count": 2,
        "execution_eligible_count": 1,
        "execution_eligible_repositories": ["subactor/core"],
        "task_control_available": True,
        "task_control_error": "",
        "ready_task_ids": ["0018_governed-repository-remediation", "repair-code"],
        "findings": [],
    }
    service.close()


def test_repair_submission_rejects_unknown_or_non_ready_task(tmp_path: Path) -> None:
    onedev = FakeOneDev()
    onedev.status_payload["tasks"] = [{"task_id": "repair-code", "status": "blocked"}]
    service = ControlService(tmp_path / "state", FakeGitHub(), onedev)
    plan_path = tmp_path / "repair.json"
    generated = service.generate_repair_plan(
        "subactor/core", "repair-code", "Repair the diagnosed invariant.", plan_path
    )
    grant_path = tmp_path / "grant.json"
    authority(grant_path, generated["digest"], ["CONTROL_ACTION_SUBMIT_REPAIR"])

    result = service.apply_plan(plan_path, grant_path)

    assert result["status"] == "failed"
    assert "not ready" in result["receipts"][0]["detail"]
    assert onedev.submissions == []
    service.close()


def test_monitor_accepts_only_terminal_exact_head_eql_receipt(tmp_path: Path) -> None:
    onedev = FakeOneDev()
    service = ControlService(tmp_path / "state", FakeGitHub(), onedev)
    plan_path = tmp_path / "repair.json"
    generated = service.generate_repair_plan(
        "subactor/core", "repair-code", "Repair the diagnosed invariant.", plan_path
    )
    grant_path = tmp_path / "grant.json"
    authority(grant_path, generated["digest"], ["CONTROL_ACTION_SUBMIT_REPAIR"])
    assert service.apply_plan(plan_path, grant_path)["status"] == "submitted"
    onedev.status_payload["executions"] = [
        {
            "request_id": "web-20260808-test",
            "plan_digest": generated["digest"],
            "stage": "done",
            "status": "done",
            "terminal_receipt": {
                "schema": "diagit.onedev-terminal-receipt/v1",
                "plan_digest": generated["digest"],
                "state": "succeeded",
                "receipt_ref": "artifact://subactor.dev/poa/test/receipt/r1",
                "receipt_hash": "a" * 64,
                "validator": {
                    "identity": "validator-agent",
                    "independent": True,
                    "exact_head_sha": "b" * 40,
                },
                "eql": {
                    "outcome": "satisfied",
                    "evidence_ref": "evidence://onedev/subactor/core/readback",
                },
                "read_back": True,
                "secret_material_included": False,
            },
        }
    ]

    monitored = service.monitor_onedev()

    assert monitored["terminal_count"] == 1
    assert monitored["pending_count"] == 0
    assert monitored["terminal"][0]["status"] == "validated"
    plan_state = service.projection.control_plan_state(generated["plan_id"])
    assert plan_state is not None
    assert plan_state[1] == "validated"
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
    if hasattr(os, "name") and os.name != "nt":
        assert (output_dir / "manifest.json").stat().st_mode & 0o077 == 0
    plan = load_plan(output_dir / "subactor--core.repair.json")
    assert plan.source_run_id == audit["run_id"]
    instruction = plan.actions[0].parameters["instruction"]
    assert "DIAGIT-GOV-003 UNMERGED_REMOTE_BRANCH x1" in instruction
    assert "branch=fix/broken" in instruction
    assert len(instruction) <= 2000
    assert plan.process_envelope.aql[0].model == "diagit-repair-delegation.pl.aql"
    service.close()


def test_missing_inventory_repository_produces_one_deduplicated_bootstrap_ticket(
    tmp_path: Path,
) -> None:
    inventory_path = tmp_path / "inventory.json"
    inventory_path.write_text(
        json.dumps(
            {
                "schema": "diagit.desired-repository-inventory/v1",
                "inventory_id": "subactor.required",
                "version": "1.0.0",
                "organization": "subactor",
                "coverage": "selected",
                "repositories": [
                    {
                        "repository_id": "subactor/missing",
                        "required": True,
                        "lifecycle": "active",
                        "visibility": "private",
                        "default_branch": "main",
                        "profile_ref": "profile://subactor/repository/private-v1",
                        "desired_state_digest": "d" * 64,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    onedev = FakeOneDev()
    service = ControlService(tmp_path / "state", FakeGitHub(), onedev)
    service.audit_organization("subactor", inventory_path)
    first = service.generate_repair_plans_from_findings("subactor", tmp_path / "first")

    assert first["plan_count"] == 1
    assert first["finding_count"] == 1
    bootstrap = first["plans"][0]
    assert bootstrap["repository_id"] == "subactor/missing"
    assert bootstrap["diagnostic_ids"] == ["DIAGIT-CTL-003"]
    assert bootstrap["operation_id"] == "repository:bootstrap"
    assert bootstrap["skill_id"] == "skill.repository.bootstrap.v1"
    assert bootstrap["task_id"] == "0018_governed-repository-remediation"
    assert bootstrap["grant_requirements"]["exact_base_sha"] is None
    assert bootstrap["follow_up_operations"] == [
        "repository:register-mirror",
        "repository:profile-validate",
        "repository:profile-apply",
        "diagit:re-audit",
    ]
    plan_path = tmp_path / "first" / "subactor--missing.repair.json"
    plan = load_plan(plan_path)
    assert plan.actions[0].parameters["exact_base_sha"] == "absent"
    assert plan.actions[0].parameters["desired_visibility"] == "private"
    assert plan.actions[0].parameters["desired_default_branch"] == "main"
    assert plan.actions[0].parameters["desired_profile_ref"] == (
        "profile://subactor/repository/private-v1"
    )
    assert plan.actions[0].parameters["grant_single_use"] == "true"
    grant_path = tmp_path / "grant.json"
    authority(
        grant_path,
        bootstrap["digest"],
        ["CONTROL_ACTION_SUBMIT_REPAIR"],
    )
    assert service.apply_plan(plan_path, grant_path)["status"] == "submitted"
    submission = onedev.submissions[0]
    bindings = submission["governance_bindings"]
    authority_grant = submission["authority_grant"]
    assert bindings["desired_state_digest"] == "d" * 64
    assert bindings["desired_visibility"] == "private"
    assert bindings["exact_base_sha"] == "absent"
    assert authority_grant["schema"] == AUTHORITY_SCHEMA
    assert authority_grant["actions"] == ["CONTROL_ACTION_SUBMIT_REPAIR"]

    service.audit_organization("subactor", inventory_path)
    second = service.generate_repair_plans_from_findings("subactor", tmp_path / "second")

    assert second["plan_count"] == 0
    assert second["deduplicated_plan_count"] == 1
    assert second["deduplicated_plans"][0]["plan_id"] == bootstrap["plan_id"]
    assert len(onedev.submissions) == 1
    service.close()

    public_inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
    public_inventory["repositories"][0]["visibility"] = "public"
    inventory_path.write_text(json.dumps(public_inventory), encoding="utf-8")
    blocked = ControlService(tmp_path / "blocked-state", FakeGitHub())
    blocked.audit_organization("subactor", inventory_path)
    with pytest.raises(ValueError, match="explicit private visibility"):
        blocked.generate_repair_plans_from_findings("subactor", tmp_path / "blocked")
    blocked.close()


def test_submitted_repair_plan_is_deduplicated_across_new_audit_runs(
    tmp_path: Path,
) -> None:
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

    onedev = FakeOneDev()
    service = ControlService(tmp_path / "state", RepairableGitHub(), onedev)
    service.audit_organization("subactor")
    first = service.generate_repair_plans_from_findings("subactor", tmp_path / "first")
    plan_path = tmp_path / "first" / "subactor--core.repair.json"
    grant_path = tmp_path / "grant.json"
    authority(grant_path, first["plans"][0]["digest"], ["CONTROL_ACTION_SUBMIT_REPAIR"])
    assert service.apply_plan(plan_path, grant_path)["status"] == "submitted"

    service.audit_organization("subactor")
    second = service.generate_repair_plans_from_findings("subactor", tmp_path / "second")

    assert second["plan_count"] == 0
    assert second["finding_count"] == 1
    assert second["deduplicated_plan_count"] == 1
    assert second["deduplicated_plans"][0]["status"] == "submitted"
    assert len(onedev.submissions) == 1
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
    assert plan.actions[0].parameters["task_id"] == "0018_governed-repository-remediation"
    assert plan.actions[0].parameters["operation_id"] == "repository:repair"
    assert result["plans"][0]["skill_id"] == "skill.repository.repair.v1"
    assert result["plans"][0]["expected_terminal_receipt"]["status"] == "succeeded"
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


def test_remote_audit_paginates_branches_and_keeps_disconnected_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("diagit.infrastructure.github._PAGE_SIZE", 1)
    calls: list[tuple[Sequence[str], bool]] = []

    class PaginatedGitHub(GitHubCliProvider):
        def _run(self, args: Sequence[str], *, allow_failure: bool = False) -> str:
            calls.append((args, allow_failure))
            endpoint = next((arg for arg in args if arg.startswith("repos/")), "")
            if "/compare/" in endpoint:
                assert allow_failure is True
                return ""
            api_endpoint = next(arg for arg in args if "page=" in arg)
            if api_endpoint.startswith("orgs/subactor/repos"):
                if "&page=1" in api_endpoint:
                    return json.dumps(
                        [{"name": "core", "archived": False, "default_branch": "main"}]
                    )
                return "[]"
            if "/branches?" in api_endpoint:
                if "&page=1" in api_endpoint:
                    return json.dumps([{"name": "main", "commit": {"sha": "a" * 40}}])
                if "&page=2" in api_endpoint:
                    return json.dumps([{"name": "orphan", "commit": {"sha": "b" * 40}}])
                return "[]"
            if "/pulls?" in api_endpoint:
                return "[]"
            raise AssertionError(args)

    snapshots = PaginatedGitHub().audit_organization("subactor")
    assert [branch.name for branch in snapshots[0].branches] == ["main", "orphan"]
    orphan = snapshots[0].branches[1]
    assert orphan.merged_into_main is False
    assert orphan.ahead_of_main == 1
    assert "UNMERGED_REMOTE_BRANCH" in {item.code for item in snapshots[0].findings}
    assert all("graphql" not in args for args, _ in calls)


def test_selected_remote_audit_only_observes_declared_repositories() -> None:
    calls: list[str] = []

    class SelectedGitHub(GitHubCliProvider):
        def _run(self, args: Sequence[str], *, allow_failure: bool = False) -> str:
            endpoint = next((arg for arg in args if "page=" in arg), "")
            calls.append(endpoint)
            if endpoint.startswith("orgs/subactor/repos"):
                return json.dumps(
                    [
                        {"name": "core", "archived": False, "default_branch": "main"},
                        {"name": "ignored", "archived": False, "default_branch": "main"},
                    ]
                )
            if endpoint.startswith("repos/subactor/core/branches"):
                return json.dumps([{"name": "main", "commit": {"sha": "a" * 40}}])
            if endpoint.startswith("repos/subactor/core/pulls"):
                return "[]"
            raise AssertionError(args)

    snapshots = SelectedGitHub().audit_repositories(
        "subactor", ("subactor/core", "subactor/missing")
    )

    assert [snapshot.repository_id for snapshot in snapshots] == ["subactor/core"]
    assert not any("subactor/ignored" in endpoint for endpoint in calls)


def test_remote_audit_captures_pull_request_review_decision() -> None:
    calls: list[Sequence[str]] = []

    class ReviewDecisionGitHub(GitHubCliProvider):
        def _run(self, args: Sequence[str], *, allow_failure: bool = False) -> str:
            calls.append(args)
            endpoint = next((arg for arg in args if arg.startswith("repos/")), "")
            if "/compare/" in endpoint:
                assert allow_failure is True
                return json.dumps({"ahead_by": 1, "behind_by": 0})
            if endpoint == "repos/wellmanifest/account-runtime/pulls/1":
                return json.dumps(
                    {
                        "number": 1,
                        "state": "open",
                        "title": "Account runtime",
                        "head": {"ref": "ticket/001", "sha": "b" * 40},
                        "base": {"ref": "main"},
                        "mergeable": True,
                        "mergeable_state": "clean",
                        "requested_reviewers": [],
                        "requested_teams": [],
                    }
                )
            api_endpoint = next((arg for arg in args if "page=" in arg), "")
            if api_endpoint.startswith("orgs/wellmanifest/repos"):
                return json.dumps(
                    [
                        {
                            "name": "account-runtime",
                            "archived": False,
                            "default_branch": "main",
                        }
                    ]
                )
            if "/branches?" in api_endpoint:
                return json.dumps(
                    [
                        {"name": "main", "commit": {"sha": "a" * 40}},
                        {"name": "ticket/001", "commit": {"sha": "b" * 40}},
                    ]
                )
            if "/pulls?state=open" in api_endpoint:
                return json.dumps([{"number": 1}])
            if "/reviews?" in api_endpoint:
                return json.dumps(
                    [
                        {
                            "state": "APPROVED",
                            "user": {"login": "reviewer"},
                        },
                        {
                            "state": "CHANGES_REQUESTED",
                            "user": {"login": "reviewer"},
                        },
                    ]
                )
            if "/check-runs?" in api_endpoint:
                return json.dumps(
                    {
                        "total_count": 1,
                        "check_runs": [{"status": "completed", "conclusion": "success"}],
                    }
                )
            if "/statuses?" in api_endpoint:
                return json.dumps(
                    [
                        {"context": "native/verify", "state": "success"},
                        {"context": "native/verify", "state": "failure"},
                    ]
                )
            raise AssertionError(args)

    snapshot = ReviewDecisionGitHub().audit_organization("wellmanifest")[0]

    assert snapshot.open_pull_requests[0].review_decision == "CHANGES_REQUESTED"
    assert snapshot.open_pull_requests[0].check_state == "SUCCESS"
    codes = {item.code for item in snapshot.findings}
    assert "PR_CHANGES_REQUESTED" in codes
    assert "PR_GREEN_MERGEABLE" not in codes
    assert all("graphql" not in args for args in calls)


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


@pytest.mark.parametrize("configured_default", ["", "main"])
def test_remote_repository_without_refs_is_reported_as_empty(
    configured_default: str,
) -> None:
    snapshot = audit_pb2.RemoteRepositorySnapshot(
        repository_id="subactor/process-identity",
        default_branch=configured_default,
        branches=[],
    )

    findings = remote_findings(snapshot)

    assert [item.code for item in findings] == ["EMPTY_REPOSITORY"]
    assert findings[0].evidence == {"ref_count": "0"}


def test_remote_repository_with_main_ref_is_not_reported_as_empty() -> None:
    snapshot = audit_pb2.RemoteRepositorySnapshot(
        repository_id="subactor/core",
        default_branch="main",
        branches=[audit_pb2.BranchSnapshot(name="main", head_sha="a" * 40)],
    )

    assert "EMPTY_REPOSITORY" not in {item.code for item in remote_findings(snapshot)}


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


def test_pull_check_details_are_fetched_in_bounded_rest_pages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("diagit.infrastructure.github._PAGE_SIZE", 1)

    class PullDetailsGitHub(GitHubCliProvider):
        def __init__(self) -> None:
            self.check_pages: list[int] = []

        def _run(self, args: Sequence[str], *, allow_failure: bool = False) -> str:
            endpoint = next(arg for arg in args if arg.startswith("repos/"))
            if endpoint == "repos/subactor/core/pulls/7":
                return json.dumps(
                    {
                        "number": 7,
                        "state": "open",
                        "head": {"ref": "fix/rest", "sha": "b" * 40},
                        "base": {"ref": "main"},
                        "mergeable": True,
                        "mergeable_state": "clean",
                        "requested_reviewers": [],
                        "requested_teams": [],
                    }
                )
            if "/reviews?" in endpoint or "/statuses?" in endpoint:
                return "[]"
            if "/check-runs?" in endpoint:
                page = int(endpoint.rsplit("&page=", 1)[1])
                self.check_pages.append(page)
                if page == 1:
                    rows = [{"status": "completed", "conclusion": "success"}]
                elif page == 2:
                    rows = [{"status": "completed", "conclusion": "failure"}]
                else:
                    rows = []
                return json.dumps({"total_count": 2, "check_runs": rows})
            raise AssertionError(args)

    github = PullDetailsGitHub()
    snapshot = github._pull_snapshot(owner="subactor", repository="core", number=7)
    assert snapshot is not None
    assert snapshot.check_state == "FAILURE"
    assert github.check_pages == [1, 2, 3]


def test_remote_audit_rejects_organizations_beyond_repository_bound() -> None:
    class OversizedGitHub(GitHubCliProvider):
        def _run(self, args: Sequence[str], *, allow_failure: bool = False) -> str:
            endpoint = next(arg for arg in args if arg.startswith("orgs/"))
            if "&page=1" in endpoint:
                return json.dumps(
                    [
                        {"name": f"repo-{index}", "archived": False, "default_branch": "main"}
                        for index in range(100)
                    ]
                )
            return json.dumps([{"name": "repo-100", "archived": False}])

    with pytest.raises(
        RuntimeError, match="organization exceeds the bounded 100-repository audit window"
    ):
        OversizedGitHub().audit_organization("subactor")


def test_count_commits_paginated() -> None:
    calls: list[Sequence[str]] = []

    class CommitsGitHub(GitHubCliProvider):
        def _run(self, args: Sequence[str], *, allow_failure: bool = False) -> str:
            calls.append(args)
            endpoint = next(arg for arg in args if arg.startswith("repos/"))
            assert "author=alice" in endpoint
            assert "since=2026-08-01T00%3A00%3A00Z" in endpoint or "since=2026-08-01T00:00:00Z" in endpoint
            assert "until=2026-08-08T00%3A00%3A00Z" in endpoint or "until=2026-08-08T00:00:00Z" in endpoint
            if "&page=1" in endpoint:
                return json.dumps([{"sha": f"sha-{i}"} for i in range(100)])
            if "&page=2" in endpoint:
                return json.dumps([{"sha": f"sha-2-{i}"} for i in range(15)])
            return "[]"

    provider = CommitsGitHub()
    since = datetime(2026, 8, 1, 0, 0, 0, tzinfo=UTC)
    until = datetime(2026, 8, 8, 0, 0, 0, tzinfo=UTC)
    total, pages = provider.count_commits("subactor/core", "github:alice", since=since, until=until)

    assert total == 115
    assert len(pages) == 2
    assert pages[0]["count"] == 100
    assert pages[1]["count"] == 15
    assert len(calls) == 2
