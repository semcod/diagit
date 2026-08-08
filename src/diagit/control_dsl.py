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
PROCESS_ENVELOPE_SCHEMA = "subactor.process-envelope.v2"
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,199}")

_ACTION_OPERATIONS = {
    audit_pb2.CONTROL_ACTION_CLOSE_PULL_REQUEST: "github.pull_request.close",
    audit_pb2.CONTROL_ACTION_DELETE_BRANCH: "github.branch.delete",
    audit_pb2.CONTROL_ACTION_SUBMIT_REPAIR: "onedev.repair.delegate",
}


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


def _process_envelope(
    plan_id: str,
    actions: list[audit_pb2.ControlAction],
    *,
    reason: str,
    requested_by: str,
) -> audit_pb2.ProcessEnvelope:
    operations: list[audit_pb2.OqlOperation] = []
    processes: list[audit_pb2.UriProcess] = []
    expectations: list[audit_pb2.EqlExpectation] = []
    allowed: list[str] = []
    for index, action in enumerate(actions, start=1):
        operation = _ACTION_OPERATIONS.get(action.kind)
        if operation is None:
            raise ControlPlanError(f"unsupported action in process envelope: {action.kind}")
        step_id = f"execute-{index}"
        allowed.append(operation)
        operations.append(
            audit_pb2.OqlOperation(
                id=step_id,
                op=operation,
                target=action.repository_id,
            )
        )
        processes.append(
            audit_pb2.UriProcess(
                id=step_id,
                uri=action.process_uri,
                actor="bot:diagit",
                payload={"action_id": action.action_id, "repository_id": action.repository_id},
                human_approval=False,
            )
        )
        expectation = "doctor_repair_validator_completed" if action.kind == audit_pb2.CONTROL_ACTION_SUBMIT_REPAIR else "remote_state_read_back_verified"
        controls = ["onedev-agent:validator-agent"] if action.kind == audit_pb2.CONTROL_ACTION_SUBMIT_REPAIR else ["github:independent-read-back"]
        expectations.append(
            audit_pb2.EqlExpectation(
                id=f"verify-{index}",
                expected=expectation,
                verified_by=[step_id],
                verified_by_control=controls,
            )
        )
    return audit_pb2.ProcessEnvelope(
        schema=PROCESS_ENVELOPE_SCHEMA,
        plan_id=plan_id,
        reason=reason,
        requested_by=requested_by,
        idempotency_key=plan_id,
        aql=[
            audit_pb2.AqlAuthority(
                model=(
                    "diagit-repair-delegation.pl.aql"
                    if set(allowed) == {"onedev.repair.delegate"}
                    else "diagit-github-governance.pl.aql"
                ),
                actor="bot:diagit",
                allow=sorted(set(allowed)),
                deny=[
                    "authority.infer",
                    "policy.bypass",
                    "validator.bypass",
                ],
            )
        ],
        eql=expectations,
        oql=operations,
        uri=processes,
    )


def process_envelope_dict(plan: audit_pb2.ControlPlan) -> dict[str, Any]:
    return cast(
        dict[str, Any],
        MessageToDict(plan.process_envelope, preserving_proto_field_name=True),
    )


def validate_process_envelope(plan: audit_pb2.ControlPlan) -> None:
    envelope = plan.process_envelope
    if envelope.schema != PROCESS_ENVELOPE_SCHEMA or envelope.plan_id != plan.plan_id:
        raise ControlPlanError("control plan has an invalid process envelope")
    if not envelope.reason or not envelope.requested_by or envelope.idempotency_key != plan.plan_id:
        raise ControlPlanError("process envelope identity is incomplete")
    if not envelope.aql or not envelope.eql or not envelope.oql or not envelope.uri:
        raise ControlPlanError("process envelope requires AQL, EQL, OQL, and URI definitions")

    operations = {operation.id: operation for operation in envelope.oql}
    processes = {process.id: process for process in envelope.uri}
    if len(operations) != len(envelope.oql) or len(processes) != len(envelope.uri):
        raise ControlPlanError("process envelope contains duplicate step identifiers")
    if set(operations) != set(processes):
        raise ControlPlanError("OQL and URI process steps do not match")
    if len(processes) != len(plan.actions):
        raise ControlPlanError("every URI process must bind exactly one control action")

    for action in plan.actions:
        matching = [process for process in envelope.uri if process.uri == action.process_uri]
        if len(matching) != 1 or matching[0].payload.get("action_id") != action.action_id:
            raise ControlPlanError("control action is not bound to one exact URI process")
        process = matching[0]
        operation = operations[process.id]
        expected_operation = _ACTION_OPERATIONS.get(action.kind)
        if operation.op != expected_operation or operation.target != action.repository_id:
            raise ControlPlanError("control action does not match its OQL operation")
        authorities = [authority for authority in envelope.aql if authority.actor == process.actor]
        if not authorities or not any(
            operation.op in authority.allow and operation.op not in authority.deny
            for authority in authorities
        ):
            raise ControlPlanError("AQL denies the requested OQL operation")

    step_ids = set(processes)
    for process in envelope.uri:
        if any(dependency not in step_ids for dependency in process.depends_on):
            raise ControlPlanError("URI process has an unknown dependency")
    for operation in envelope.oql:
        if any(dependency not in step_ids for dependency in operation.depends_on):
            raise ControlPlanError("OQL operation has an unknown dependency")
    if any(
        not expectation.verified_by and not expectation.verified_by_control
        for expectation in envelope.eql
    ):
        raise ControlPlanError("EQL expectation has no verifier")
    if any(
        verifier not in step_ids
        for expectation in envelope.eql
        for verifier in expectation.verified_by
    ):
        raise ControlPlanError("EQL expectation references an unknown URI process")
    if plan.independent_validation_required and not any(
        expectation.verified_by_control for expectation in envelope.eql
    ):
        raise ControlPlanError("independent EQL validation is not declared")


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
    plan = audit_pb2.ControlPlan(
            schema=PLAN_SCHEMA,
            plan_id=plan_id,
            source_run_id=source_run_id,
            organization=organization,
            actions=actions,
            authority_required=True,
            independent_validation_required=True,
            blockers=blockers,
    )
    if actions:
        plan.process_envelope.CopyFrom(
            _process_envelope(
                plan_id,
                actions,
                reason=f"Apply safe remote Git governance actions for {organization}.",
                requested_by="human:founder",
            )
        )
        validate_process_envelope(plan)
    return finalize_plan(plan)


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
    plan = audit_pb2.ControlPlan(
            schema=PLAN_SCHEMA,
            plan_id=plan_id,
            source_run_id=source_run_id,
            organization=repository_id.split("/", 1)[0],
            actions=[action],
            authority_required=True,
            independent_validation_required=True,
            process_envelope=_process_envelope(
                plan_id,
                [action],
                reason=f"Delegate governed Doctor, Repair, and Validator lifecycle for {repository_id}.",
                requested_by="human:founder",
            ),
    )
    validate_process_envelope(plan)
    return finalize_plan(plan)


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
    if plan.actions:
        validate_process_envelope(plan)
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
