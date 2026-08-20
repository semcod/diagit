"""Remote diagnosis, plan generation, and authority-gated control handlers."""

from __future__ import annotations

import fnmatch
import json
import os
import time
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

from diagit.control_dsl import (
    governance_plan,
    load_authority,
    load_plan,
    process_envelope_dict,
    repair_plan,
    restore_plan,
    worktree_prune_plan,
    write_plan,
)
from diagit.diagnostics import diagnostic
from diagit.domain import finding
from diagit.infrastructure.event_store import EventStore
from diagit.infrastructure.github import GitHubProvider
from diagit.infrastructure.local_git_control import LocalGitControl
from diagit.infrastructure.onedev_control import OneDevControlProvider
from diagit.infrastructure.projection import Projection
from diagit.infrastructure.subllm_review import review_plan
from diagit.infrastructure.worktree_probe import stale_registrations
from diagit.v1 import audit_pb2

_SKILL_BY_TRAIT = {
    "python": "0003_python-domain-tickets",
    "node": "0004_node-domain-tickets",
    "go": "0005_go-domain-tickets",
    "rust": "0006_rust-domain-tickets",
    "php": "0007_php-domain-tickets",
    "java": "0008_java-domain-tickets",
    "docker": "0009_docker-domain-tickets",
    "make": "0010_make-domain-tickets",
}
_SKILL_BY_SUFFIX = (
    ((".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"), _SKILL_BY_TRAIT["node"]),
    ((".py",), _SKILL_BY_TRAIT["python"]),
    ((".go",), _SKILL_BY_TRAIT["go"]),
    ((".rs",), _SKILL_BY_TRAIT["rust"]),
    ((".php",), _SKILL_BY_TRAIT["php"]),
    ((".java",), _SKILL_BY_TRAIT["java"]),
)


def _repair_skill(
    snapshot: audit_pb2.RepositorySnapshot | audit_pb2.RemoteRepositorySnapshot,
    findings: list[audit_pb2.Finding],
) -> str:
    usage_files = ",".join(item.evidence.get("usage_files", "") for item in findings).lower()
    for suffixes, skill_id in _SKILL_BY_SUFFIX:
        if any(suffix in usage_files for suffix in suffixes):
            return skill_id
    for trait in getattr(snapshot, "traits", ()):
        if trait in _SKILL_BY_TRAIT:
            return _SKILL_BY_TRAIT[trait]
    return "0002_integration-selfcheck"


class ControlService:
    def __init__(
        self,
        state_dir: Path,
        github: GitHubProvider,
        onedev: OneDevControlProvider | None = None,
        local_git: LocalGitControl | None = None,
    ) -> None:
        state_dir = state_dir.expanduser().resolve()
        self.store = EventStore(state_dir / "events.pb")
        self.projection = Projection(state_dir / "projection.sqlite3")
        self.projection.apply(self.store.events(after_sequence=self.projection.last_sequence))
        self.github = github
        self.onedev = onedev
        self.local_git = local_git or LocalGitControl()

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

    def organization_findings(
        self,
        organization: str,
        *,
        code: str | None = None,
        severity: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        return self.projection.organization_findings(
            organization,
            code=code,
            severity=severity,
            limit=limit,
            offset=offset,
        )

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

    def generate_repair_plans_from_findings(
        self,
        organization: str,
        output_dir: Path,
        *,
        codes: list[str] | None = None,
    ) -> dict[str, Any]:
        latest = self.projection.latest_organization(organization)
        if latest is None:
            raise ValueError(f"organization has no completed audit: {organization}")
        run_id, snapshots = latest
        return self._generate_repair_plan_set(
            organization, run_id, snapshots, output_dir, codes=codes
        )

    def generate_local_repair_plans_from_findings(
        self,
        output_dir: Path,
        *,
        codes: list[str] | None = None,
        organizations: list[str] | None = None,
        repositories: list[str] | None = None,
        excluded_repositories: list[str] | None = None,
    ) -> dict[str, Any]:
        latest = self.projection.latest_fleet()
        if latest is None:
            raise ValueError("fleet has no completed local audit")
        run_id, snapshots = latest
        allowed_organizations = set(organizations or [])
        patterns = repositories or []
        excluded_patterns = excluded_repositories or []
        selected = [
            snapshot
            for snapshot in snapshots
            if (not allowed_organizations or snapshot.repository_id.split("/", 1)[0] in allowed_organizations)
            and (not patterns or any(fnmatch.fnmatchcase(snapshot.repository_id, pattern) for pattern in patterns))
            and not any(
                fnmatch.fnmatchcase(snapshot.repository_id, pattern)
                for pattern in excluded_patterns
            )
        ]
        scope = ",".join(sorted(allowed_organizations)) or "fleet"
        return self._generate_repair_plan_set(
            scope, run_id, selected, output_dir, codes=codes
        )

    def generate_worktree_plans(
        self,
        output_dir: Path,
        *,
        organizations: list[str] | None = None,
        repositories: list[str] | None = None,
        advisory: bool = False,
    ) -> dict[str, Any]:
        """Plan the removal of dead worktree registrations found by the last audit.

        One plan per repository. The registration names are re-derived from the
        repository itself rather than from the finding, because the finding is
        a snapshot and the plan must pin what is true now; execution then
        refuses if even that has moved.
        """
        latest = self.projection.latest_fleet()
        if latest is None:
            raise ValueError("fleet has no completed local audit")
        run_id, snapshots = latest
        allowed = set(organizations or [])
        patterns = repositories or []
        output_dir = output_dir.expanduser().resolve()
        output_dir.mkdir(parents=True, exist_ok=True)

        generated: list[dict[str, Any]] = []
        events: list[audit_pb2.AuditEvent] = []
        for snapshot in sorted(snapshots, key=lambda item: item.repository_id):
            if allowed and snapshot.repository_id.split("/", 1)[0] not in allowed:
                continue
            if patterns and not any(
                fnmatch.fnmatchcase(snapshot.repository_id, pattern) for pattern in patterns
            ):
                continue
            stale = [
                item for item in snapshot.findings
                if item.code == "WORKTREE_STALE_REGISTRATION"
            ]
            if not stale or not snapshot.path:
                continue
            repository = Path(snapshot.path)
            names = sorted(entry.path.name for entry in stale_registrations(repository))
            if not names:
                continue
            plan = worktree_prune_plan(
                repository_id=snapshot.repository_id,
                repository_path=str(repository),
                registrations=names,
                source_run_id=run_id,
            )
            plan_path = output_dir / f"{plan.plan_id}.json"
            write_plan(plan, plan_path)
            # apply_plan refuses a plan the event store never saw, so the
            # generation has to be recorded, not just written to disk.
            events.append(
                audit_pb2.AuditEvent(
                    stream_id=plan.plan_id,
                    control_plan_generated=audit_pb2.ControlPlanGenerated(plan=plan),
                )
            )
            record: dict[str, Any] = {
                "repository_id": snapshot.repository_id,
                "plan_id": plan.plan_id,
                "digest": plan.digest,
                "path": str(plan_path),
                "registrations": names,
            }
            if advisory:
                record["advisory"] = review_plan(
                    process_envelope_dict(plan),
                    [{"code": item.code, "evidence": dict(item.evidence)} for item in stale],
                ).as_dict()
            generated.append(record)
        self._record(events)
        return {"run_id": run_id, "plans": generated, "count": len(generated)}

    def _generate_repair_plan_set(
        self,
        scope: str,
        run_id: str,
        snapshots: list[audit_pb2.RepositorySnapshot | audit_pb2.RemoteRepositorySnapshot],
        output_dir: Path,
        *,
        codes: list[str] | None = None,
    ) -> dict[str, Any]:
        requested_codes = set(codes or [])
        for code in requested_codes:
            definition = diagnostic(code)
            if not definition.repair_uri.startswith("diagit://onedev/"):
                raise ValueError(f"diagnostic is not delegable to OneDev: {code}")

        output_dir = output_dir.expanduser().resolve()
        output_dir.mkdir(parents=True, exist_ok=True)
        generated: list[dict[str, Any]] = []
        deduplicated: list[dict[str, Any]] = []
        events: list[audit_pb2.AuditEvent] = []
        for snapshot in sorted(snapshots, key=lambda item: item.repository_id):
            selected = [
                item
                for item in snapshot.findings
                if (not requested_codes or item.code in requested_codes)
                and diagnostic(item.code).repair_uri.startswith("diagit://onedev/")
            ]
            if not selected:
                continue
            counts = Counter(item.code for item in selected)
            definitions = [diagnostic(code) for code in sorted(counts)]
            instruction_lines = [
                f"Resolve current Diagit findings for {snapshot.repository_id}.",
                "Preserve unrelated changes. Run the repository verification gate and return independent validator evidence.",
                "Findings:",
            ]
            for definition in definitions:
                matches = sorted(
                    (item for item in selected if item.code == definition.code),
                    key=lambda item: item.fingerprint,
                )
                samples = [
                    ", ".join(f"{key}={value}" for key, value in sorted(item.evidence.items()))
                    for item in matches[:3]
                    if item.evidence
                ]
                evidence = f" Evidence: {'; '.join(samples)}." if samples else ""
                if len(matches) > len(samples):
                    evidence += f" Additional occurrences: {len(matches) - len(samples)}."
                instruction_lines.append(
                    f"- {definition.diagnostic_id} {definition.code} x{counts[definition.code]}: "
                    f"{definition.message}{evidence}"
                )
            instruction = "\n".join(instruction_lines)
            if len(instruction) > 2000:
                instruction = instruction[:1960].rstrip() + "\n[Evidence truncated; re-audit current state.]"
            task_id = _repair_skill(snapshot, selected)
            plan = repair_plan(
                repository_id=snapshot.repository_id,
                task_id=task_id,
                instruction=instruction,
                source_run_id=run_id,
            )
            known = self.projection.control_plan_state(plan.plan_id)
            if known is not None and known[1] in {"submitted", "validated"}:
                deduplicated.append(
                    {
                        "repository_id": snapshot.repository_id,
                        "diagnostic_ids": [definition.diagnostic_id for definition in definitions],
                        "finding_count": len(selected),
                        "plan_id": plan.plan_id,
                        "status": known[1],
                    }
                )
                continue
            filename = snapshot.repository_id.replace("/", "--") + ".repair.json"
            plan_path = output_dir / filename
            write_plan(plan, plan_path)
            events.append(
                audit_pb2.AuditEvent(
                    stream_id=plan.plan_id,
                    control_plan_generated=audit_pb2.ControlPlanGenerated(plan=plan),
                )
            )
            generated.append(
                {
                    "repository_id": snapshot.repository_id,
                    "diagnostic_ids": [definition.diagnostic_id for definition in definitions],
                    "finding_count": len(selected),
                    "plan_id": plan.plan_id,
                    "digest": plan.digest,
                    "path": filename,
                }
            )
        if events:
            self._record(events)
        manifest = {
            "schema": "diagit.repair-plan-set/v1",
            "organization": scope,
            "source_run_id": run_id,
            "plan_count": len(generated),
            "finding_count": sum(
                int(item["finding_count"]) for item in [*generated, *deduplicated]
            ),
            "deduplicated_plan_count": len(deduplicated),
            "deduplicated_plans": deduplicated,
            "plans": generated,
        }
        manifest_path = output_dir / "manifest.json"
        descriptor = os.open(manifest_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle, indent=2, sort_keys=True)
            handle.write("\n")
        return {**manifest, "output": str(manifest_path)}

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
        if action.kind == audit_pb2.CONTROL_ACTION_PRUNE_WORKTREE_REGISTRATION:
            expected = [
                name for name in action.parameters["registrations"].split(",") if name
            ]
            if len(expected) != int(action.parameters["expected_count"]):
                raise ValueError("worktree prune plan declares an inconsistent count")
            receipt, read_back = self.local_git.prune_worktree_registrations(
                action.parameters["repository_path"], expected
            )
            return receipt, read_back, "validated"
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
