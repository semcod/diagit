"""Canonical control-plan DSL, authority grants, and deterministic planning."""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from google.protobuf.json_format import MessageToDict, ParseDict

from diagit.v1 import audit_pb2

PLAN_SCHEMA = "diagit.control-plan/v1"
AUTHORITY_SCHEMA = "diagit.authority-grant/v1"
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,199}")


class ControlPlanError(ValueError):
    pass


def _canonical(value: dict[str, Any]) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def _plan_dict(plan: audit_pb2.ControlPlan, *, include_digest: bool) -> dict[str, Any]:
    result = cast(dict[str, Any], MessageToDict(plan, preserving_proto_field_name=True))
    if not include_digest:
        result.pop("digest", None)
    return result


def plan_digest(plan: audit_pb2.ControlPlan) -> str:
    return hashlib.sha256(_canonical(_plan_dict(plan, include_digest=False))).hexdigest()


def finalize_plan(plan: audit_pb2.ControlPlan) -> audit_pb2.ControlPlan:
    plan.digest = plan_digest(plan)
    return plan


def action_id(kind: str, repository_id: str, parameters: dict[str, str]) -> str:
    material = _canonical({"kind": kind, "repository_id": repository_id, "parameters": parameters})
    return hashlib.sha256(material).hexdigest()


def governance_plan(
    organization: str,
    source_run_id: str,
    snapshots: list[audit_pb2.RemoteRepositorySnapshot],
) -> audit_pb2.ControlPlan:
    actions: list[audit_pb2.ControlAction] = []
    blockers: list[audit_pb2.Finding] = []
    for snapshot in sorted(snapshots, key=lambda item: item.repository_id):
        if snapshot.archived or snapshot.default_branch != "main":
            blockers.extend(item for item in snapshot.findings if item.code == "DEFAULT_BRANCH_NOT_MAIN")
            continue
        merged_branches = {branch.name: branch for branch in snapshot.branches if branch.merged_into_main}
        for pull in sorted(snapshot.open_pull_requests, key=lambda item: item.number):
            if pull.head_branch not in merged_branches:
                blockers.append(
                    audit_pb2.Finding(
                        code="OPEN_PR_REQUIRES_VALIDATION",
                        severity=audit_pb2.SEVERITY_ERROR,
                        message="Open pull request head is not contained in main.",
                        fingerprint=action_id(
                            "blocked_pull_request",
                            snapshot.repository_id,
                            {"number": str(pull.number), "head_sha": pull.head_sha},
                        ),
                        evidence={"repository": snapshot.repository_id, "number": str(pull.number)},
                    )
                )
                continue
            parameters = {"number": str(pull.number), "expected_head": pull.head_sha}
            actions.append(
                audit_pb2.ControlAction(
                    action_id=action_id("close_pull_request", snapshot.repository_id, parameters),
                    kind=audit_pb2.CONTROL_ACTION_CLOSE_PULL_REQUEST,
                    repository_id=snapshot.repository_id,
                    process_uri=f"diagit://github/{snapshot.repository_id}/pull-request/{pull.number}/close",
                    parameters=parameters,
                )
            )
        for branch in sorted(snapshot.branches, key=lambda item: item.name):
            if branch.name == "main":
                continue
            if not branch.merged_into_main:
                blockers.extend(
                    item
                    for item in snapshot.findings
                    if item.code == "UNMERGED_REMOTE_BRANCH" and item.evidence.get("branch") == branch.name
                )
                continue
            parameters = {"branch": branch.name, "expected_head": branch.head_sha}
            actions.append(
                audit_pb2.ControlAction(
                    action_id=action_id("delete_branch", snapshot.repository_id, parameters),
                    kind=audit_pb2.CONTROL_ACTION_DELETE_BRANCH,
                    repository_id=snapshot.repository_id,
                    process_uri=f"diagit://github/{snapshot.repository_id}/branch/{branch.name}/delete",
                    parameters=parameters,
                )
            )
    plan_id = "governance-" + hashlib.sha256(f"{organization}\0{source_run_id}".encode()).hexdigest()[:20]
    return finalize_plan(
        audit_pb2.ControlPlan(
            schema=PLAN_SCHEMA,
            plan_id=plan_id,
            source_run_id=source_run_id,
            organization=organization,
            actions=actions,
            authority_required=True,
            independent_validation_required=True,
            blockers=blockers,
        )
    )


def repair_plan(
    *, repository_id: str, task_id: str, instruction: str, source_run_id: str = "manual"
) -> audit_pb2.ControlPlan:
    if not _IDENTIFIER.fullmatch(task_id) or "/" not in repository_id:
        raise ControlPlanError("invalid repository or task identifier")
    instruction = instruction.strip()
    if not instruction or len(instruction) > 2000:
        raise ControlPlanError("repair instruction must contain 1-2000 characters")
    parameters = {"task_id": task_id, "instruction": instruction}
    action = audit_pb2.ControlAction(
        action_id=action_id("submit_repair", repository_id, parameters),
        kind=audit_pb2.CONTROL_ACTION_SUBMIT_REPAIR,
        repository_id=repository_id,
        process_uri=f"diagit://onedev/{repository_id}/doctor-repair-validator",
        parameters=parameters,
    )
    plan_id = "repair-" + action.action_id[:20]
    return finalize_plan(
        audit_pb2.ControlPlan(
            schema=PLAN_SCHEMA,
            plan_id=plan_id,
            source_run_id=source_run_id,
            organization=repository_id.split("/", 1)[0],
            actions=[action],
            authority_required=True,
            independent_validation_required=True,
        )
    )


def write_plan(plan: audit_pb2.ControlPlan, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(descriptor, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(_plan_dict(plan, include_digest=True), handle, indent=2, sort_keys=True)
        handle.write("\n")


def load_plan(path: Path) -> audit_pb2.ControlPlan:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        plan = cast(audit_pb2.ControlPlan, ParseDict(payload, audit_pb2.ControlPlan()))
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        raise ControlPlanError(f"invalid control plan: {exc}") from exc
    if plan.schema != PLAN_SCHEMA or not plan.plan_id or not plan.digest:
        raise ControlPlanError("control plan has an invalid envelope")
    if plan_digest(plan) != plan.digest:
        raise ControlPlanError("control plan digest does not match its content")
    if len({action.action_id for action in plan.actions}) != len(plan.actions):
        raise ControlPlanError("control plan contains duplicate action identifiers")
    return plan


def load_authority(path: Path, plan: audit_pb2.ControlPlan) -> dict[str, Any]:
    try:
        if path.stat().st_mode & 0o077:
            raise ControlPlanError("authority file must not be accessible by group or others")
        grant = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ControlPlanError(f"invalid authority grant: {exc}") from exc
    required = ("schema", "grant_id", "approved_by", "organization", "plan_digest", "expires_at", "actions")
    if not isinstance(grant, dict) or not all(grant.get(key) for key in required):
        raise ControlPlanError("authority grant is incomplete")
    if grant["schema"] != AUTHORITY_SCHEMA or grant["plan_digest"] != plan.digest:
        raise ControlPlanError("authority grant is not bound to this plan")
    if grant["organization"] != plan.organization:
        raise ControlPlanError("authority organization does not match the plan")
    try:
        expires_at = datetime.fromisoformat(str(grant["expires_at"]))
    except ValueError as exc:
        raise ControlPlanError("authority expiry is invalid") from exc
    if expires_at.tzinfo is None or expires_at <= datetime.now(UTC):
        raise ControlPlanError("authority grant is expired")
    allowed = set(grant["actions"] if isinstance(grant["actions"], list) else [])
    requested = {audit_pb2.ControlActionKind.Name(action.kind) for action in plan.actions}
    if not requested <= allowed:
        raise ControlPlanError(f"authority does not allow actions: {sorted(requested - allowed)}")
    return grant
