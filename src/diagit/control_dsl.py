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

from diagit.domain import finding
from diagit.v1 import audit_pb2

PLAN_SCHEMA = "diagit.control-plan/v1"
AUTHORITY_SCHEMA = "diagit.authority-grant/v1"
PROCESS_ENVELOPE_SCHEMA = "subactor.process-envelope.v2"
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,199}")
_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_GIT_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}")

_ACTION_OPERATIONS = {
    audit_pb2.CONTROL_ACTION_CLOSE_PULL_REQUEST: "github.pull_request.close",
    audit_pb2.CONTROL_ACTION_DELETE_BRANCH: "github.branch.delete",
    audit_pb2.CONTROL_ACTION_SUBMIT_REPAIR: "onedev.repair.delegate",
    audit_pb2.CONTROL_ACTION_RENAME_BRANCH_TO_MAIN: "github.branch.rename_main",
    audit_pb2.CONTROL_ACTION_ARCHIVE_BRANCH: "github.branch.archive",
    audit_pb2.CONTROL_ACTION_RESTORE_BRANCH: "github.branch.restore",
    audit_pb2.CONTROL_ACTION_PRUNE_WORKTREE_REGISTRATION: "git.worktree.prune_registration",
}
_LOCAL_ACTIONS = frozenset({audit_pb2.CONTROL_ACTION_PRUNE_WORKTREE_REGISTRATION})


class ControlPlanError(ValueError):
    pass


def _authority_model(allowed: set[str]) -> str:
    if allowed == {"onedev.repair.delegate"}:
        return "diagit-repair-delegation.pl.aql"
    if allowed and all(operation.startswith("git.") for operation in allowed):
        return "diagit-local-git-governance.pl.aql"
    return "diagit-github-governance.pl.aql"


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
    action_steps = {action.action_id: f"execute-{index}" for index, action in enumerate(actions, start=1)}
    for index, action in enumerate(actions, start=1):
        operation = _ACTION_OPERATIONS.get(action.kind)
        if operation is None:
            raise ControlPlanError(f"unsupported action in process envelope: {action.kind}")
        step_id = f"execute-{index}"
        dependency_action = action.parameters.get("depends_on_action_id", "")
        if dependency_action and dependency_action not in action_steps:
            raise ControlPlanError("control action references an unknown dependency action")
        dependencies = [action_steps[dependency_action]] if dependency_action else []
        allowed.append(operation)
        operations.append(
            audit_pb2.OqlOperation(
                id=step_id,
                op=operation,
                target=action.repository_id,
                depends_on=dependencies,
            )
        )
        processes.append(
            audit_pb2.UriProcess(
                id=step_id,
                uri=action.process_uri,
                actor="bot:diagit",
                payload={"action_id": action.action_id, "repository_id": action.repository_id},
                depends_on=dependencies,
                human_approval=False,
            )
        )
        if action.kind == audit_pb2.CONTROL_ACTION_SUBMIT_REPAIR:
            expectation = "doctor_repair_validator_completed"
            controls = ["onedev-agent:validator-agent"]
        elif action.kind in _LOCAL_ACTIONS:
            # The effect is local, so the read-back is local too: the forge
            # knows nothing about a worktree registration.
            expectation = "local_state_read_back_verified"
            controls = ["git:independent-read-back"]
        else:
            expectation = "remote_state_read_back_verified"
            controls = ["github:independent-read-back"]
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
                model=_authority_model(set(allowed)),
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
    step_order = {process.id: index for index, process in enumerate(envelope.uri, start=1)}
    for process in envelope.uri:
        if any(dependency not in step_ids for dependency in process.depends_on):
            raise ControlPlanError("URI process has an unknown dependency")
        if any(step_order[dependency] >= step_order[process.id] for dependency in process.depends_on):
            raise ControlPlanError("URI process dependency must precede the dependent step")
    for operation in envelope.oql:
        if any(dependency not in step_ids for dependency in operation.depends_on):
            raise ControlPlanError("OQL operation has an unknown dependency")
        if any(step_order[dependency] >= step_order[operation.id] for dependency in operation.depends_on):
            raise ControlPlanError("OQL operation dependency must precede the dependent step")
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


def _plan_blocker(
    item: audit_pb2.Finding, repository_id: str
) -> audit_pb2.Finding:
    blocker = audit_pb2.Finding()
    blocker.CopyFrom(item)
    blocker.evidence["repository"] = repository_id
    return blocker


def _plan_default_branch(
    snapshot: audit_pb2.RemoteRepositorySnapshot,
    rename_default_to_main: bool,
    actions: list[audit_pb2.ControlAction],
    blockers: list[audit_pb2.Finding],
) -> None:
    default = next(
        (branch for branch in snapshot.branches if branch.name == snapshot.default_branch),
        None,
    )
    main_exists = any(branch.name == "main" for branch in snapshot.branches)
    if rename_default_to_main and default is not None and not main_exists:
        parameters = {"branch": default.name, "expected_head": default.head_sha}
        actions.append(
            audit_pb2.ControlAction(
                action_id=action_id("rename_branch_to_main", snapshot.repository_id, parameters),
                kind=audit_pb2.CONTROL_ACTION_RENAME_BRANCH_TO_MAIN,
                repository_id=snapshot.repository_id,
                process_uri=f"diagit://github/{snapshot.repository_id}/branch/{default.name}/rename-main",
                parameters=parameters,
            )
        )
    else:
        blockers.extend(
            _plan_blocker(item, snapshot.repository_id)
            for item in snapshot.findings
            if item.code == "DEFAULT_BRANCH_NOT_MAIN"
        )


def _plan_branches(
    snapshot: audit_pb2.RemoteRepositorySnapshot,
    archive_unmerged: bool,
    green_pull_keys: set[tuple[str, str]],
    actions: list[audit_pb2.ControlAction],
    blockers: list[audit_pb2.Finding],
) -> dict[tuple[str, str], str]:
    archive_actions: dict[tuple[str, str], str] = {}
    for branch in sorted(snapshot.branches, key=lambda item: item.name):
        if branch.name == "main":
            continue
        if not branch.merged_into_main:
            if (branch.name, branch.head_sha) in green_pull_keys:
                continue
            if not archive_unmerged:
                blockers.extend(
                    _plan_blocker(item, snapshot.repository_id)
                    for item in snapshot.findings
                    if item.code == "UNMERGED_REMOTE_BRANCH"
                    and item.evidence.get("branch") == branch.name
                )
                continue
            tag = f"diagit/archive/{branch.name}-{branch.head_sha[:12]}"
            archive_parameters = {
                "branch": branch.name,
                "expected_head": branch.head_sha,
                "tag": tag,
            }
            archive_id = action_id("archive_branch", snapshot.repository_id, archive_parameters)
            actions.append(
                audit_pb2.ControlAction(
                    action_id=archive_id,
                    kind=audit_pb2.CONTROL_ACTION_ARCHIVE_BRANCH,
                    repository_id=snapshot.repository_id,
                    process_uri=f"diagit://github/{snapshot.repository_id}/branch/{branch.name}/archive",
                    parameters=archive_parameters,
                )
            )
            archive_actions[(branch.name, branch.head_sha)] = archive_id
        parameters = {"branch": branch.name, "expected_head": branch.head_sha}
        dependency = archive_actions.get((branch.name, branch.head_sha))
        if dependency:
            parameters["depends_on_action_id"] = dependency
        actions.append(
            audit_pb2.ControlAction(
                action_id=action_id("delete_branch", snapshot.repository_id, parameters),
                kind=audit_pb2.CONTROL_ACTION_DELETE_BRANCH,
                repository_id=snapshot.repository_id,
                process_uri=f"diagit://github/{snapshot.repository_id}/branch/{branch.name}/delete",
                parameters=parameters,
            )
        )
    return archive_actions


def _plan_pull_requests(
    snapshot: audit_pb2.RemoteRepositorySnapshot,
    merged_branches: set[str],
    green_pull_keys: set[tuple[str, str]],
    archive_actions: dict[tuple[str, str], str],
    actions: list[audit_pb2.ControlAction],
    blockers: list[audit_pb2.Finding],
) -> None:
    for pull in sorted(snapshot.open_pull_requests, key=lambda item: item.number):
        dependency = archive_actions.get((pull.head_branch, pull.head_sha), "")
        if (pull.head_branch, pull.head_sha) in green_pull_keys:
            blockers.append(
                finding(
                    "PR_GREEN_REQUIRES_MERGE",
                    evidence={
                        "repository": snapshot.repository_id,
                        "number": str(pull.number),
                        "head_sha": pull.head_sha,
                    },
                )
            )
            continue
        if pull.head_branch not in merged_branches and not dependency:
            blockers.append(
                finding(
                    "OPEN_PR_REQUIRES_VALIDATION",
                    evidence={
                        "repository": snapshot.repository_id,
                        "number": str(pull.number),
                        "head_sha": pull.head_sha,
                    },
                )
            )
            continue
        parameters = {"number": str(pull.number), "expected_head": pull.head_sha}
        if dependency:
            parameters["depends_on_action_id"] = dependency
        actions.append(
            audit_pb2.ControlAction(
                action_id=action_id("close_pull_request", snapshot.repository_id, parameters),
                kind=audit_pb2.CONTROL_ACTION_CLOSE_PULL_REQUEST,
                repository_id=snapshot.repository_id,
                process_uri=f"diagit://github/{snapshot.repository_id}/pull-request/{pull.number}/close",
                parameters=parameters,
            )
        )


def governance_plan(
    organization: str,
    source_run_id: str,
    snapshots: list[audit_pb2.RemoteRepositorySnapshot],
    *,
    archive_unmerged: bool = False,
    rename_default_to_main: bool = False,
) -> audit_pb2.ControlPlan:
    actions: list[audit_pb2.ControlAction] = []
    blockers: list[audit_pb2.Finding] = []
    for snapshot in sorted(snapshots, key=lambda item: item.repository_id):
        if snapshot.archived:
            blockers.extend(
                _plan_blocker(item, snapshot.repository_id)
                for item in snapshot.findings
            )
            continue
        if snapshot.default_branch != "main":
            _plan_default_branch(snapshot, rename_default_to_main, actions, blockers)
            continue
        merged_branches = {branch.name for branch in snapshot.branches if branch.merged_into_main}
        green_pull_keys = {
            (pull.head_branch, pull.head_sha)
            for pull in snapshot.open_pull_requests
            if not pull.draft
            and pull.check_state == "SUCCESS"
            and pull.mergeable == "MERGEABLE"
            and pull.merge_state_status == "CLEAN"
            and pull.review_decision in {"", "APPROVED"}
            and pull.head_branch not in merged_branches
        }
        archive_actions = _plan_branches(snapshot, archive_unmerged, green_pull_keys, actions, blockers)
        _plan_pull_requests(snapshot, merged_branches, green_pull_keys, archive_actions, actions, blockers)
    plan_material = (
        f"{organization}\0{source_run_id}\0archive={archive_unmerged}\0"
        f"rename={rename_default_to_main}"
    )
    plan_id = "governance-" + hashlib.sha256(plan_material.encode()).hexdigest()[:20]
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


def restore_plan(
    *, repository_id: str, branch: str, tag: str, expected_head: str
) -> audit_pb2.ControlPlan:
    if (
        "/" not in repository_id
        or branch == "main"
        or not _GIT_REF.fullmatch(branch)
        or not _GIT_REF.fullmatch(tag)
        or any(token in branch or token in tag for token in ("..", "//"))
        or branch.endswith(("/", ".", ".lock"))
        or tag.endswith(("/", ".", ".lock"))
        or not _SHA.fullmatch(expected_head)
    ):
        raise ControlPlanError("invalid restore identity")
    parameters = {"branch": branch, "tag": tag, "expected_head": expected_head}
    action = audit_pb2.ControlAction(
        action_id=action_id("restore_branch", repository_id, parameters),
        kind=audit_pb2.CONTROL_ACTION_RESTORE_BRANCH,
        repository_id=repository_id,
        process_uri=f"diagit://github/{repository_id}/branch/{branch}/restore",
        parameters=parameters,
    )
    plan_id = "restore-" + action.action_id[:20]
    plan = audit_pb2.ControlPlan(
        schema=PLAN_SCHEMA,
        plan_id=plan_id,
        source_run_id="manual",
        organization=repository_id.split("/", 1)[0],
        actions=[action],
        authority_required=True,
        independent_validation_required=True,
        process_envelope=_process_envelope(
            plan_id,
            [action],
            reason=f"Restore archived branch {branch} in {repository_id}.",
            requested_by="human:founder",
        ),
    )
    validate_process_envelope(plan)
    return finalize_plan(plan)


def repair_plan(
    *,
    repository_id: str,
    task_id: str,
    instruction: str,
    source_run_id: str = "manual",
    governance_bindings: dict[str, str] | None = None,
) -> audit_pb2.ControlPlan:
    if not _IDENTIFIER.fullmatch(task_id) or "/" not in repository_id:
        raise ControlPlanError("invalid repository or task identifier")
    instruction = instruction.strip()
    if not instruction or len(instruction) > 2000:
        raise ControlPlanError("repair instruction must contain 1-2000 characters")
    parameters = {"task_id": task_id, "instruction": instruction}
    if governance_bindings:
        if any(
            not isinstance(key, str)
            or not _IDENTIFIER.fullmatch(key)
            or not isinstance(value, str)
            or not value
            or len(value) > 320
            for key, value in governance_bindings.items()
        ):
            raise ControlPlanError("invalid governed repair binding")
        parameters.update(governance_bindings)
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


def worktree_prune_plan(
    *,
    repository_id: str,
    repository_path: str,
    registrations: list[str],
    source_run_id: str = "manual",
) -> audit_pb2.ControlPlan:
    """Plan the removal of worktree registrations whose directory is gone.

    The registration names and their recorded gitdir targets are pinned into
    the action. Execution re-reads them and refuses if the set no longer
    matches exactly, which is the local equivalent of `expected_head`: a
    worktree that came back, or a new one that appeared, invalidates the plan
    rather than being swept up by it.
    """
    if "/" not in repository_id:
        raise ControlPlanError("invalid repository identity")
    if not registrations:
        raise ControlPlanError("plan must prune at least one registration")
    names = sorted(set(registrations))
    if len(names) != len(registrations):
        raise ControlPlanError("duplicate worktree registration in plan")
    for name in names:
        if not name or "/" in name or name in {".", ".."} or name.startswith("-"):
            raise ControlPlanError(f"invalid worktree registration name: {name}")
    parameters = {
        "repository_path": repository_path,
        "registrations": ",".join(names),
        "expected_count": str(len(names)),
    }
    action = audit_pb2.ControlAction(
        action_id=action_id("prune_worktree_registration", repository_id, parameters),
        kind=audit_pb2.CONTROL_ACTION_PRUNE_WORKTREE_REGISTRATION,
        repository_id=repository_id,
        process_uri=f"diagit://repository/{repository_id}/repair/prune-worktree-registration",
        parameters=parameters,
    )
    plan_id = "worktree-prune-" + action.action_id[:16]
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
            reason=(
                f"Remove {len(names)} worktree registration(s) in {repository_id} "
                "whose directory no longer exists."
            ),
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
        if os.name != "nt" and (path.stat().st_mode & 0o077):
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
