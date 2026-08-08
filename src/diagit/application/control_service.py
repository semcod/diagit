"""Remote diagnosis, plan generation, and authority-gated control handlers."""

from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Any

from diagit.control_dsl import (
    governance_plan,
    load_authority,
    load_plan,
    process_envelope_dict,
    repair_plan,
    restore_plan,
    write_plan,
)
from diagit.domain import finding
from diagit.infrastructure.event_store import EventStore
from diagit.infrastructure.github import GitHubProvider
from diagit.infrastructure.onedev_control import OneDevControlProvider
from diagit.infrastructure.projection import Projection
from diagit.v1 import audit_pb2


class ControlService:
    def __init__(
        self,
        state_dir: Path,
        github: GitHubProvider,
        onedev: OneDevControlProvider | None = None,
    ) -> None:
        state_dir = state_dir.expanduser().resolve()
        self.store = EventStore(state_dir / "events.pb")
        self.projection = Projection(state_dir / "projection.sqlite3")
        self.projection.apply(self.store.events(after_sequence=self.projection.last_sequence))
        self.github = github
        self.onedev = onedev

    def close(self) -> None:
        self.projection.close()

    def _record(self, events: list[audit_pb2.AuditEvent]) -> None:
        self.projection.apply(self.store.append(events))

    def audit_organization(self, organization: str) -> dict[str, Any]:
        started = time.monotonic()
        run_id = str(uuid.uuid4())
        self._record(
            [
                audit_pb2.AuditEvent(
                    stream_id=run_id,
                    organization_run_started=audit_pb2.OrganizationAuditStarted(
                        run_id=run_id, organization=organization
                    ),
                )
            ]
        )
        snapshots = self.github.audit_organization(organization)
        finding_count = sum(len(snapshot.findings) for snapshot in snapshots)
        duration_ms = int((time.monotonic() - started) * 1000)
        events = [
            audit_pb2.AuditEvent(
                stream_id=run_id,
                remote_repository_audited=audit_pb2.RemoteRepositoryAudited(run_id=run_id, snapshot=snapshot),
            )
            for snapshot in snapshots
        ]
        events.append(
            audit_pb2.AuditEvent(
                stream_id=run_id,
                organization_run_completed=audit_pb2.OrganizationAuditCompleted(
                    run_id=run_id,
                    repository_count=len(snapshots),
                    finding_count=finding_count,
                    duration_ms=duration_ms,
                ),
            )
        )
        self._record(events)
        return {
            "status": "complete",
            "run_id": run_id,
            "organization": organization,
            "repository_count": len(snapshots),
            "finding_count": finding_count,
            "duration_ms": duration_ms,
        }

    def organization_summary(self, organization: str) -> dict[str, Any]:
        return self.projection.organization_summary(organization)

    def generate_governance_plan(
        self,
        organization: str,
        output: Path,
        *,
        archive_unmerged: bool = False,
        rename_default_to_main: bool = False,
    ) -> dict[str, Any]:
        latest = self.projection.latest_organization(organization)
        if latest is None:
            raise ValueError(f"organization has no completed audit: {organization}")
        run_id, snapshots = latest
        plan = governance_plan(
            organization,
            run_id,
            snapshots,
            archive_unmerged=archive_unmerged,
            rename_default_to_main=rename_default_to_main,
        )
        write_plan(plan, output)
        self._record(
            [
                audit_pb2.AuditEvent(
                    stream_id=plan.plan_id,
                    control_plan_generated=audit_pb2.ControlPlanGenerated(plan=plan),
                )
            ]
        )
        return {
            "status": "generated",
            "plan_id": plan.plan_id,
            "digest": plan.digest,
            "action_count": len(plan.actions),
            "blocker_count": len(plan.blockers),
            "output": str(output.resolve()),
        }

    def generate_restore_plan(
        self, repository_id: str, branch: str, tag: str, expected_head: str, output: Path
    ) -> dict[str, Any]:
        plan = restore_plan(
            repository_id=repository_id,
            branch=branch,
            tag=tag,
            expected_head=expected_head,
        )
        write_plan(plan, output)
        self._record(
            [
                audit_pb2.AuditEvent(
                    stream_id=plan.plan_id,
                    control_plan_generated=audit_pb2.ControlPlanGenerated(plan=plan),
                )
            ]
        )
        return {
            "status": "generated",
            "plan_id": plan.plan_id,
            "digest": plan.digest,
            "action_count": 1,
            "output": str(output.resolve()),
        }

    def generate_repair_plan(
        self, repository_id: str, task_id: str, instruction: str, output: Path
    ) -> dict[str, Any]:
        plan = repair_plan(repository_id=repository_id, task_id=task_id, instruction=instruction)
        write_plan(plan, output)
        self._record(
            [
                audit_pb2.AuditEvent(
                    stream_id=plan.plan_id,
                    control_plan_generated=audit_pb2.ControlPlanGenerated(plan=plan),
                )
            ]
        )
        return {
            "status": "generated",
            "plan_id": plan.plan_id,
            "digest": plan.digest,
            "action_count": 1,
            "output": str(output.resolve()),
        }

    def audit_onedev(self) -> dict[str, Any]:
        if self.onedev is None:
            raise RuntimeError("OneDev control adapter is not configured")
        payload = self.onedev.status()
        repositories = payload.get("repositories", [])
        rows = repositories if isinstance(repositories, list) else []
        eligible = sorted(
            str(row.get("full_name"))
            for row in rows
            if isinstance(row, dict) and row.get("execution_eligible") is True
        )
        task_available = payload.get("task_control_available") is True
        snapshot = audit_pb2.OneDevControlSnapshot(
            endpoint="onedev-agent://control",
            repository_count=len(rows),
            execution_eligible_count=len(eligible),
            task_control_available=task_available,
            task_control_error=str(payload.get("task_control_error") or ""),
            execution_eligible_repositories=eligible,
        )
        if not task_available:
            snapshot.findings.append(
                finding(
                    "ONEDEV_TASK_CONTROL_UNAVAILABLE",
                    audit_pb2.SEVERITY_CRITICAL,
                    "OneDev Doctor/Repair/Validator task control is unavailable.",
                    {"detail": snapshot.task_control_error[:500]},
                )
            )
        if not eligible:
            snapshot.findings.append(
                finding(
                    "ONEDEV_NO_EXECUTION_ELIGIBLE_REPOSITORIES",
                    audit_pb2.SEVERITY_WARNING,
                    "OneDev has no repository with complete execution authority and validation gates.",
                )
            )
        self._record(
            [
                audit_pb2.AuditEvent(
                    stream_id="onedev-control",
                    onedev_control_audited=audit_pb2.OneDevControlAudited(snapshot=snapshot),
                )
            ]
        )
        return {
            "status": "ready" if task_available and eligible else "blocked",
            "repository_count": len(rows),
            "execution_eligible_count": len(eligible),
            "execution_eligible_repositories": eligible,
            "task_control_available": task_available,
            "task_control_error": snapshot.task_control_error,
            "findings": [item.code for item in snapshot.findings],
        }

    def apply_plan(self, plan_path: Path, authority_path: Path) -> dict[str, Any]:
        plan = load_plan(plan_path)
        known = self.projection.control_plan_state(plan.plan_id)
        if known is None or known[0] != plan.digest:
            raise ValueError("control plan is not registered in this event store")
        if known[1] in {"submitted", "validated"}:
            raise ValueError(f"control plan is already {known[1]}")
        grant = load_authority(authority_path, plan)
        receipts: list[audit_pb2.ActionReceipt] = []
        for action in plan.actions:
            try:
                detail, evidence_uri, status = self._apply_action(plan, action, grant)
            except (RuntimeError, ValueError) as exc:
                receipts.append(
                    audit_pb2.ActionReceipt(
                        action_id=action.action_id,
                        status="failed",
                        detail=f"{type(exc).__name__}: {str(exc)[:500]}",
                        evidence_uri=action.process_uri,
                    )
                )
                break
            receipts.append(
                audit_pb2.ActionReceipt(
                    action_id=action.action_id,
                    status=status,
                    detail=detail,
                    evidence_uri=evidence_uri,
                )
            )
        event = audit_pb2.AuditEvent(
            stream_id=plan.plan_id,
            control_plan_applied=audit_pb2.ControlPlanApplied(
                plan_id=plan.plan_id, grant_id=str(grant["grant_id"]), receipts=receipts
            ),
        )
        self._record([event])
        statuses = {receipt.status for receipt in receipts}
        overall = (
            "failed" if "failed" in statuses else ("submitted" if "submitted" in statuses else "validated")
        )
        return {
            "status": overall,
            "plan_id": plan.plan_id,
            "grant_id": grant["grant_id"],
            "receipts": [
                {
                    "action_id": receipt.action_id,
                    "status": receipt.status,
                    "detail": receipt.detail,
                    "evidence_uri": receipt.evidence_uri,
                }
                for receipt in receipts
            ],
        }

    def _apply_action(
        self,
        plan: audit_pb2.ControlPlan,
        action: audit_pb2.ControlAction,
        grant: dict[str, Any],
    ) -> tuple[str, str, str]:
        if action.kind == audit_pb2.CONTROL_ACTION_CLOSE_PULL_REQUEST:
            number = int(action.parameters["number"])
            result = self.github.close_pull_request(
                action.repository_id, number, action.parameters["expected_head"]
            )
            return result, f"github://{action.repository_id}/pull/{number}?state=closed", "validated"
        if action.kind == audit_pb2.CONTROL_ACTION_DELETE_BRANCH:
            branch = action.parameters["branch"]
            result = self.github.delete_branch(
                action.repository_id, branch, action.parameters["expected_head"]
            )
            return result, f"github://{action.repository_id}/branch/{branch}?state=absent", "validated"
        if action.kind == audit_pb2.CONTROL_ACTION_RENAME_BRANCH_TO_MAIN:
            branch = action.parameters["branch"]
            result = self.github.rename_branch_to_main(
                action.repository_id, branch, action.parameters["expected_head"]
            )
            return result, f"github://{action.repository_id}/branch/main?state=default", "validated"
        if action.kind == audit_pb2.CONTROL_ACTION_ARCHIVE_BRANCH:
            branch = action.parameters["branch"]
            tag = action.parameters["tag"]
            result = self.github.archive_branch(
                action.repository_id,
                branch,
                action.parameters["expected_head"],
                tag,
            )
            return result, f"github://{action.repository_id}/tag/{tag}?state=present", "validated"
        if action.kind == audit_pb2.CONTROL_ACTION_RESTORE_BRANCH:
            branch = action.parameters["branch"]
            tag = action.parameters["tag"]
            result = self.github.restore_branch(
                action.repository_id,
                branch,
                action.parameters["expected_head"],
                tag,
            )
            return result, f"github://{action.repository_id}/branch/{branch}?state=present", "validated"
        if action.kind == audit_pb2.CONTROL_ACTION_SUBMIT_REPAIR:
            if self.onedev is None:
                raise RuntimeError("OneDev control adapter is not configured")
            request_id = self.onedev.submit_repair(
                action.repository_id,
                action.parameters["task_id"],
                action.parameters["instruction"],
                process_envelope_dict(plan),
                plan.digest,
                str(grant["grant_id"]),
                str(grant["approved_by"]),
            )
            return request_id, f"onedev://execution/{request_id}", "submitted"
        raise ValueError(f"unsupported control action: {action.kind}")
