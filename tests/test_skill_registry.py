from __future__ import annotations

import pytest

from diagit.diagnostics import registry
from diagit.skill_registry import SkillRegistryError, resolve_skill_route


def test_missing_repository_resolves_to_exact_ready_bootstrap_task() -> None:
    route = resolve_skill_route("EXPECTED_REPOSITORY_MISSING")

    assert route.operation_id == "repository:bootstrap"
    assert route.skill_id == "skill.repository.bootstrap.v1"
    assert route.task_id == "0018_governed-repository-remediation"
    assert route.source_revision == "d14c9238a82478aa6aa0032e2e763716b513a849"
    assert len(route.catalog_digest) == 64
    assert len(route.task_bindings_digest) == 64


def test_unknown_diagnostic_cannot_invent_a_skill_route() -> None:
    with pytest.raises(SkillRegistryError, match="one registered governed skill"):
        resolve_skill_route("NOT_REGISTERED")


def test_every_onedev_diagnostic_has_one_governed_skill_route() -> None:
    delegated = [
        item.code
        for item in registry().values()
        if item.repair_uri.startswith("diagit://onedev/")
    ]

    assert delegated
    for code in delegated:
        resolve_skill_route(code)


def test_validator_merge_boundary_cannot_be_routed_as_a_repair_skill() -> None:
    with pytest.raises(SkillRegistryError, match="one registered governed skill"):
        resolve_skill_route("PR_GREEN_REQUIRES_MERGE")
