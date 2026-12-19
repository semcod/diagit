"""Remote diagnosis, plan generation, and authority-gated control handlers."""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import time
import uuid
from collections import Counter
from collections.abc import Iterable
from datetime import timedelta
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
from diagit.desired_inventory import load_desired_inventory, reconcile_remote_inventory
from diagit.diagnostics import diagnostic
from diagit.domain import finding
from diagit.infrastructure.event_store import EventStore
from diagit.infrastructure.github import GitHubProvider
from diagit.infrastructure.local_git_control import LocalGitControl
from diagit.infrastructure.onedev_control import OneDevControlProvider
from diagit.infrastructure.projection import Projection
from diagit.infrastructure.subllm_review import review_plan
from diagit.infrastructure.worktree_probe import stale_registrations
from diagit.skill_registry import SkillRoute, resolve_skill_route
from diagit.urtlog_bridge import (
    DEFAULT_AUDIT_PERIOD,
    DEFAULT_VALIDITY_MARGIN,
    diagnostic_record_validity,
    record_diagit_snapshots,
)
from diagit.v1 import audit_pb2

# The daily timer runs one audit per day. Incident records must remain current
# until the next run and through a margin for a delayed or restarted timer.
DIAGNOSTIC_AUDIT_PERIOD = DEFAULT_AUDIT_PERIOD
DIAGNOSTIC_VALIDITY_MARGIN = DEFAULT_VALIDITY_MARGIN


def diagnostic_validity_for_audit(
    audit_period: timedelta | None = None,
    *,
    margin: timedelta | None = None,
) -> timedelta:
    """Return incident validity as the audit period plus a margin, set by the caller."""
    return diagnostic_record_validity(
        DIAGNOSTIC_AUDIT_PERIOD if audit_period is None else audit_period,
        margin=DIAGNOSTIC_VALIDITY_MARGIN if margin is None else margin,
    )


def _canonical_digest(value: Any) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _finding_digest(findings: list[audit_pb2.Finding]) -> str:
    return _canonical_digest(
        [
            {
                "diagnostic_id": item.diagnostic_id,
                "code": item.code,
                "error_class": item.error_class,
                "fingerprint": item.fingerprint,
                "evidence": dict(sorted(item.evidence.items())),
            }
            for item in sorted(findings, key=lambda finding: finding.fingerprint)
        ]
    )


def _desired_state_digest(
    repository_id: str, findings: list[audit_pb2.Finding]
) -> str:
    declared: set[str] = {
        str(item.evidence.get("desired_state_digest", ""))
        for item in findings
        if item.evidence.get("desired_state_digest")
    }
    if len(declared) == 1:
        return declared.pop()
    return _canonical_digest(
        {
            "repository": repository_id,
            "finding_digest": _finding_digest(findings),
            "profile": "current-governed-repair",
        }
    )


def _exact_desired_value(
    findings: list[audit_pb2.Finding], key: str
) -> str:
    declared = {
        str(item.evidence.get(key, ""))
        for item in findings
        if item.evidence.get(key)
    }
    if len(declared) != 1:
        raise ValueError(f"repository bootstrap requires one exact desired-state {key}")
    return declared.pop()


def _exact_base_sha(
    snapshot: audit_pb2.RepositorySnapshot | audit_pb2.RemoteRepositorySnapshot,
) -> str:
    if isinstance(snapshot, audit_pb2.RepositorySnapshot):
        return snapshot.head_sha
    return next(
        (
            branch.head_sha
            for branch in snapshot.branches
            if branch.name == snapshot.default_branch
        ),
        "",
    )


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
        self.diagnostic_validity = diagnostic_validity_for_audit()

    def close(self) -> None:
        self.projection.close()

    def record_diagnostic_snapshots(
        self,
        snapshots: Iterable[Any],
        *,
        observed_at: str | None = None,
    ) -> int:
        """Record audit findings with the validity this service derives for the next audit."""
        return record_diagit_snapshots(
            snapshots, observed_at=observed_at, validity=self.diagnostic_validity
        )

    def _record(self, events: list[audit_pb2.AuditEvent]) -> None:
        self.projection.apply(self.store.append(events))

    def audit_organization(
        self, organization: str, inventory_path: Path | None = None
    ) -> dict[str, Any]:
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
        inventory = load_desired_inventory(inventory_path) if inventory_path is not None else None
        if inventory is not None and inventory.organization.lower() != organization.lower():
            raise ValueError("desired inventory organization differs from audit organization")
        if inventory is not None and inventory.coverage == "selected":
            snapshots = self.github.audit_repositories(
                organization,
                tuple(item.repository_id for item in inventory.repositories),
            )
        else:
            snapshots = self.github.audit_organization(organization)
        inventory_digest = ""
        if inventory is not None:
            snapshots = reconcile_remote_inventory(inventory, snapshots)
            inventory_digest = inventory.digest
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
            "inventory_digest": inventory_digest or None,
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
            grouped: dict[SkillRoute, list[audit_pb2.Finding]] = {}
            for item in selected:
                route = resolve_skill_route(item.code)
                grouped.setdefault(route, []).append(item)
            multiple_routes = len(grouped) > 1
            for route, routed_findings in sorted(
                grouped.items(), key=lambda item: item[0].operation_id
            ):
                counts = Counter(item.code for item in routed_findings)
                definitions = [diagnostic(code) for code in sorted(counts)]
                finding_digest = _finding_digest(routed_findings)
                desired_state_digest = _desired_state_digest(
                    snapshot.repository_id, routed_findings
                )
                base_sha = _exact_base_sha(snapshot)
                if route.operation_id == "repository:bootstrap":
                    visibility = {
                        item.evidence.get("visibility", "") for item in routed_findings
                    }
                    if base_sha or visibility != {"private"}:
                        raise ValueError(
                            "repository bootstrap requires observed absence and explicit private visibility"
                        )
                    desired_default_branch = _exact_desired_value(
                        routed_findings, "default_branch"
                    )
                    if desired_default_branch != "main":
                        raise ValueError(
                            "repository bootstrap requires desired default branch main"
                        )
                    bootstrap_bindings = {
                        "desired_visibility": "private",
                        "desired_default_branch": desired_default_branch,
                        "desired_profile_ref": _exact_desired_value(
                            routed_findings, "profile_ref"
                        ),
                        "desired_inventory_digest": _exact_desired_value(
                            routed_findings, "inventory_digest"
                        ),
                        "grant_single_use": "true",
                        "secret_material_included": "false",
                    }
                else:
                    bootstrap_bindings = {}
                instruction_lines = [
                    f"Resolve current Diagit findings for {snapshot.repository_id}.",
                    "Preserve unrelated changes. Run the repository verification gate and return independent validator evidence.",
                    f"Governed operation: {route.operation_id}.",
                    f"Governed skill: {route.skill_id}.",
                    f"Finding digest: {finding_digest}.",
                    f"Desired-state digest: {desired_state_digest}.",
                    "Findings:",
                ]
                for definition in definitions:
                    matches = sorted(
                        (
                            item
                            for item in routed_findings
                            if item.code == definition.code
                        ),
                        key=lambda item: item.fingerprint,
                    )
                    samples = [
                        ", ".join(
                            f"{key}={value}"
                            for key, value in sorted(item.evidence.items())
                        )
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
                    instruction = (
                        instruction[:1960].rstrip()
                        + "\n[Evidence truncated; re-audit current state.]"
                    )
                governance_bindings = {
                    "operation_id": route.operation_id,
                    "skill_id": route.skill_id,
                    "skill_digest": route.skill_digest,
                    "catalog_digest": route.catalog_digest,
                    "policy_digest": route.policy_digest,
                    "priority_profile_digest": route.priority_profile_digest,
                    "task_bindings_digest": route.task_bindings_digest,
                    "finding_digest": finding_digest,
                    "desired_state_digest": desired_state_digest,
                    "exact_base_sha": base_sha or "absent",
                    "skills_agent_revision": route.source_revision,
                    **bootstrap_bindings,
                }
                plan = repair_plan(
                    repository_id=snapshot.repository_id,
                    task_id=route.task_id,
                    instruction=instruction,
                    source_run_id=run_id,
                    governance_bindings=governance_bindings,
                )
                known = self.projection.control_plan_state(plan.plan_id)
                common = {
                    "repository_id": snapshot.repository_id,
                    "diagnostic_ids": [
                        definition.diagnostic_id for definition in definitions
                    ],
                    "finding_count": len(routed_findings),
                    "plan_id": plan.plan_id,
                    "operation_id": route.operation_id,
                    "skill_id": route.skill_id,
                    "task_id": route.task_id,
                }
                if known is not None and known[1] in {"submitted", "validated"}:
                    deduplicated.append({**common, "status": known[1]})
                    continue
                operation_suffix = route.operation_id.replace(":", "-")
                filename = snapshot.repository_id.replace("/", "--")
                if multiple_routes:
                    filename += f".{operation_suffix}"
                filename += ".repair.json"
                plan_path = output_dir / filename
                write_plan(plan, plan_path)
                events.append(
                    audit_pb2.AuditEvent(
                        stream_id=plan.plan_id,
                        control_plan_generated=audit_pb2.ControlPlanGenerated(
                            plan=plan
                        ),
                    )
                )
                generated.append(
                    {
                        **common,
                        "digest": plan.digest,
                        "path": filename,
                        "follow_up_operations": (
                            [
                                "repository:register-mirror",
                                "repository:profile-validate",
                                "repository:profile-apply",
                                "diagit:re-audit",
                            ]
                            if route.operation_id == "repository:bootstrap"
                            else []
                        ),
                        "grant_requirements": {
                            "external": True,
                            "plan_digest": plan.digest,
                            "operation_id": route.operation_id,
                            "finding_digest": finding_digest,
                            "desired_state_digest": desired_state_digest,
                            "exact_base_sha": base_sha or None,
                            "single_use": True,
                        },
                        "expected_terminal_receipt": {
                            "schema": "diagit.expected-terminal-receipt/v1",
                            "plan_digest": plan.digest,
                            "operation_id": route.operation_id,
                            "target_repository": snapshot.repository_id,
                            "status": "succeeded",
                            "requires": [
                                "external-grant",
                                "doctor-evidence",
                                "repair-receipt",
                                "independent-validator-exact-head",
                                "eql-readback",
                            ],
                        },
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
        tasks_value = payload.get("tasks", [])
        tasks = tasks_value if isinstance(tasks_value, list) else []
        ready_task_ids = sorted(
            str(task.get("task_id"))
            for task in tasks
            if isinstance(task, dict)
            and task.get("status") == "ready"
            and task.get("task_id")
        )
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
            "ready_task_ids": ready_task_ids,
            "findings": [item.code for item in snapshot.findings],
        }

    def monitor_onedev(self) -> dict[str, Any]:
        if self.onedev is None:
            raise RuntimeError("OneDev control adapter is not configured")
        payload = self.onedev.status()
        executions_value = payload.get("executions", [])
        executions = executions_value if isinstance(executions_value, list) else []
        by_digest = {
            str(execution.get("plan_digest")): execution
            for execution in executions
            if isinstance(execution, dict) and execution.get("plan_digest")
        }
        terminal: list[dict[str, Any]] = []
        pending: list[dict[str, Any]] = []
        events: list[audit_pb2.AuditEvent] = []
        for plan_state in self.projection.submitted_control_plans():
            digest = str(plan_state["digest"])
            execution = by_digest.get(digest)
            if execution is None:
                pending.append({"plan_id": plan_state["plan_id"], "reason": "execution-not-visible"})
                continue
            receipt = execution.get("terminal_receipt")
            if not isinstance(receipt, dict):
                pending.append(
                    {
                        "plan_id": plan_state["plan_id"],
                        "reason": "terminal-receipt-pending",
                        "stage": execution.get("stage"),
                        "status": execution.get("status"),
                    }
                )
                continue
            try:
                evidence_uri, state = self._validate_onedev_terminal_receipt(
                    digest, receipt
                )
            except ValueError as exc:
                evidence_uri = f"onedev://execution/{execution.get('request_id', 'unknown')}"
                state = "failed"
                detail = str(exc)
            else:
                detail = "independent Validator exact-head and EQL read-back receipt accepted"
            plan = plan_state["plan"]
            actions = plan.get("actions", []) if isinstance(plan, dict) else []
            action_id = str(actions[0].get("action_id", "")) if actions else ""
            events.append(
                audit_pb2.AuditEvent(
                    stream_id=str(plan_state["plan_id"]),
                    control_plan_applied=audit_pb2.ControlPlanApplied(
                        plan_id=str(plan_state["plan_id"]),
                        grant_id=str(plan_state["grant_id"]),
                        receipts=[
                            audit_pb2.ActionReceipt(
                                action_id=action_id,
                                status="validated" if state == "succeeded" else "failed",
                                detail=detail[:500],
                                evidence_uri=evidence_uri,
                            )
                        ],
                    ),
                )
            )
            terminal.append(
                {
                    "plan_id": plan_state["plan_id"],
                    "status": "validated" if state == "succeeded" else "failed",
                    "evidence_uri": evidence_uri,
                }
            )
        if events:
            self._record(events)
        return {
            "status": "complete",
            "terminal_count": len(terminal),
            "pending_count": len(pending),
            "terminal": terminal,
            "pending": pending,
        }

    @staticmethod
    def _validate_onedev_terminal_receipt(
        plan_digest: str, receipt: dict[str, Any]
    ) -> tuple[str, str]:
        required = {
            "schema",
            "plan_digest",
            "state",
            "receipt_ref",
            "receipt_hash",
            "validator",
            "eql",
            "read_back",
            "secret_material_included",
        }
        if set(receipt) != required or receipt.get("schema") != "diagit.onedev-terminal-receipt/v1":
            raise ValueError("OneDev terminal receipt has an open or unsupported shape")
        if receipt.get("plan_digest") != plan_digest:
            raise ValueError("OneDev terminal receipt differs from the exact plan digest")
        state = receipt.get("state")
        if state not in {"succeeded", "failed", "blocked", "rolled-back"}:
            raise ValueError("OneDev terminal receipt state is invalid")
        receipt_hash = receipt.get("receipt_hash")
        if (
            not isinstance(receipt_hash, str)
            or len(receipt_hash) != 64
            or not set(receipt_hash) <= set("0123456789abcdef")
        ):
            raise ValueError("OneDev terminal receipt hash is invalid")
        receipt_ref = receipt.get("receipt_ref")
        if not isinstance(receipt_ref, str) or not receipt_ref.startswith("artifact://"):
            raise ValueError("OneDev terminal receipt reference is invalid")
        validator = receipt.get("validator")
        eql = receipt.get("eql")
        if (
            not isinstance(validator, dict)
            or set(validator) != {"identity", "independent", "exact_head_sha"}
            or validator.get("identity") != "validator-agent"
            or validator.get("independent") is not True
            or not isinstance(validator.get("exact_head_sha"), str)
            or len(validator["exact_head_sha"]) != 40
            or not set(validator["exact_head_sha"]) <= set("0123456789abcdef")
        ):
            raise ValueError("OneDev terminal receipt lacks independent exact-head validation")
        if (
            not isinstance(eql, dict)
            or set(eql) != {"outcome", "evidence_ref"}
            or eql.get("outcome") != "satisfied"
            or not isinstance(eql.get("evidence_ref"), str)
            or not eql["evidence_ref"].startswith("evidence://")
            or receipt.get("read_back") is not True
        ):
            raise ValueError("OneDev terminal receipt lacks satisfied EQL read-back")
        if receipt.get("secret_material_included") is not False:
            raise ValueError("OneDev terminal receipt includes secret material")
        return receipt_ref, str(state)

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
            task_id = action.parameters["task_id"]
            status = self.onedev.status()
            tasks_value = status.get("tasks", [])
            tasks = tasks_value if isinstance(tasks_value, list) else []
            task = next(
                (
                    item
                    for item in tasks
                    if isinstance(item, dict) and item.get("task_id") == task_id
                ),
                None,
            )
            if task is None:
                raise ValueError(f"OneDev does not register execution task: {task_id}")
            if task.get("status") != "ready":
                raise ValueError(
                    f"OneDev execution task is not ready: {task_id} "
                    f"(status={task.get('status')})"
                )
            request_id = self.onedev.submit_repair(
                action.repository_id,
                task_id,
                action.parameters["instruction"],
                process_envelope_dict(plan),
                plan.digest,
                str(grant["grant_id"]),
                str(grant["approved_by"]),
                {
                    key: value
                    for key, value in action.parameters.items()
                    if key not in {"task_id", "instruction"}
                },
                grant,
            )
            return request_id, f"onedev://execution/{request_id}", "submitted"
        raise ValueError(f"unsupported control action: {action.kind}")
