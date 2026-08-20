"""Exact Skills-agent catalog adoption and executable task resolution."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from importlib.resources import files
from typing import Any

from diagit.desired_inventory import canonical_digest

ADOPTION_SCHEMA = "diagit.skills-agent-adoption/v1"
CATALOG_SCHEMA = "wellmanifest.skill-catalog/v1"
BINDINGS_SCHEMA = "skills-agent.governed-execution-task-bindings/v1"
_COMMIT = re.compile(r"[a-f0-9]{40}")
_SHA256 = re.compile(r"[a-f0-9]{64}")
_OPERATIONS = {
    "skill.repository.bootstrap.v1": "repository:bootstrap",
    "skill.repository.register-mirror.v1": "repository:register-mirror",
    "skill.repository.profile-validate.v1": "repository:profile-validate",
    "skill.repository.profile-apply.v1": "repository:profile-apply",
    "skill.repository.repair.v1": "repository:repair",
    "skill.repository.update.v1": "repository:update",
}


class SkillRegistryError(ValueError):
    pass


@dataclass(frozen=True)
class SkillRoute:
    operation_id: str
    skill_id: str
    task_id: str
    skill_digest: str
    catalog_digest: str
    policy_digest: str
    priority_profile_digest: str
    task_bindings_digest: str
    source_revision: str


def _object(name: str) -> tuple[dict[str, Any], bytes]:
    resource = files("diagit").joinpath("governance", name)
    raw = resource.read_bytes()
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SkillRegistryError(f"invalid packaged skills artifact {name}: {exc}") from exc
    if not isinstance(value, dict):
        raise SkillRegistryError(f"packaged skills artifact {name} must be an object")
    return value, raw


def _artifact(
    lock: dict[str, Any], name: str, expected_source: str, expected_local: str
) -> dict[str, Any]:
    artifacts = lock.get("artifacts")
    binding = artifacts.get(name) if isinstance(artifacts, dict) else None
    if (
        not isinstance(binding, dict)
        or set(binding) != {"sourcePath", "localPath", "sha256"}
        or binding.get("sourcePath") != expected_source
        or binding.get("localPath") != expected_local
        or not isinstance(binding.get("sha256"), str)
        or _SHA256.fullmatch(binding["sha256"]) is None
    ):
        raise SkillRegistryError(f"invalid skills-agent artifact binding: {name}")
    return binding


def _control_plane() -> tuple[
    dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any], str
]:
    lock, _ = _object("skills-agent-adoption-v1.json")
    if set(lock) != {"schema", "source", "artifacts"} or lock.get("schema") != ADOPTION_SCHEMA:
        raise SkillRegistryError("unknown or open skills-agent adoption lock")
    source = lock.get("source")
    if (
        not isinstance(source, dict)
        or set(source) != {"repository", "revision", "reviewState"}
        or source.get("repository") != "subactor/skills-agent"
        or source.get("reviewState") != "merged"
        or not isinstance(source.get("revision"), str)
        or _COMMIT.fullmatch(source["revision"]) is None
    ):
        raise SkillRegistryError("skills-agent adoption must use an exact merged revision")
    specs = {
        "catalog": ("SKILLS/catalog.json", "skills-agent-catalog-v1.json"),
        "policy": (
            "config/repository-remediation-policy-v1.json",
            "skills-agent-remediation-policy-v1.json",
        ),
        "priorityProfile": (
            "config/repository-priority-profile-v1.json",
            "skills-agent-priority-profile-v1.json",
        ),
        "taskBindings": (
            "config/governed-execution-task-bindings-v1.json",
            "skills-agent-execution-task-bindings-v1.json",
        ),
    }
    loaded: dict[str, dict[str, Any]] = {}
    for name, (source_path, local_path) in specs.items():
        binding = _artifact(lock, name, source_path, f"governance/{local_path}")
        value, raw = _object(local_path)
        if hashlib.sha256(raw).hexdigest() != binding["sha256"]:
            raise SkillRegistryError(f"packaged skills-agent artifact digest mismatch: {name}")
        loaded[name] = value
    catalog = loaded["catalog"]
    bindings = loaded["taskBindings"]
    if catalog.get("schema") != CATALOG_SCHEMA or bindings.get("schema") != BINDINGS_SCHEMA:
        raise SkillRegistryError("unsupported skills-agent control-plane schema")
    if bindings.get("catalogDigest") != canonical_digest(catalog):
        raise SkillRegistryError("execution task bindings differ from the exact catalog")
    return (
        catalog,
        loaded["policy"],
        loaded["priorityProfile"],
        bindings,
        source["revision"],
    )


def resolve_skill_route(diagnostic_code: str) -> SkillRoute:
    catalog, policy, priority, task_bindings, revision = _control_plane()
    candidates = [
        entry
        for entry in catalog.get("entries", [])
        if isinstance(entry, dict) and diagnostic_code in entry.get("diagnosticCodes", [])
    ]
    if len(candidates) != 1:
        raise SkillRegistryError(
            f"diagnostic must resolve to one registered governed skill: {diagnostic_code}"
        )
    entry = candidates[0]
    skill_id = entry.get("skillId")
    operation_id = _OPERATIONS.get(str(skill_id))
    if operation_id is None:
        raise SkillRegistryError(f"governed skill has no registered operation: {skill_id}")
    task_candidates = [
        binding
        for binding in task_bindings.get("bindings", [])
        if isinstance(binding, dict)
        and binding.get("operationId") == operation_id
        and binding.get("skillId") == skill_id
    ]
    if len(task_candidates) != 1:
        raise SkillRegistryError(f"governed skill has no exact execution task: {skill_id}")
    definition = entry.get("definition")
    if (
        not isinstance(definition, dict)
        or not isinstance(definition.get("sha256"), str)
        or _SHA256.fullmatch(definition["sha256"]) is None
    ):
        raise SkillRegistryError(f"governed skill definition digest is invalid: {skill_id}")
    task_id = task_candidates[0].get("taskId")
    if not isinstance(task_id, str) or not task_id:
        raise SkillRegistryError(f"governed skill task id is invalid: {skill_id}")
    return SkillRoute(
        operation_id=operation_id,
        skill_id=str(skill_id),
        task_id=task_id,
        skill_digest=definition["sha256"],
        catalog_digest=canonical_digest(catalog),
        policy_digest=canonical_digest(policy),
        priority_profile_digest=canonical_digest(priority),
        task_bindings_digest=canonical_digest(task_bindings),
        source_revision=revision,
    )
