from __future__ import annotations

import json
import tomllib
from importlib.resources import files
from pathlib import Path

import diagit
from diagit.cli import main
from diagit.diagnostics import diagnostic, diagnostics_catalog, registry, responsibility_boundary
from diagit.domain import finding
from diagit.v1 import audit_pb2


def test_registry_has_unique_stable_ids_and_packaged_schema() -> None:
    definitions = registry()
    assert len(definitions) == 60
    assert definitions["PYTHON_UV_LOCK_VERSION_DRIFT"].diagnostic_id == "DIAGIT-REL-013"
    assert len({item.diagnostic_id for item in definitions.values()}) == len(definitions)
    assert files("diagit").joinpath("diagnostics.v1.json").is_file()
    assert files("diagit").joinpath("diagnostics.v2.json").is_file()
    schema = json.loads(
        files("diagit").joinpath("schemas/diagnostic-registry.v1.schema.json").read_text()
    )
    assert schema["$id"] == "diagit://schema/diagnostic-registry/v1"
    current_schema = json.loads(
        files("diagit").joinpath("schemas/diagnostic-registry.v2.schema.json").read_text()
    )
    assert current_schema["$id"] == "diagit://schema/diagnostic-registry/v2"
    error_classes = current_schema["properties"]["diagnostics"]["items"]["properties"][
        "error_class"
    ]["enum"]
    assert "security" in error_classes
    plan_set_schema = json.loads(
        files("diagit").joinpath("schemas/repair-plan-set.v1.schema.json").read_text()
    )
    assert plan_set_schema["$id"] == "diagit://schema/repair-plan-set/v1"
    inventory_schema = json.loads(
        files("diagit").joinpath("schemas/desired-repository-inventory.v1.schema.json").read_text()
    )
    assert inventory_schema["$id"] == "diagit://schema/desired-repository-inventory/v1"


def test_finding_is_enriched_from_registry() -> None:
    item = finding("DETACHED_HEAD", audit_pb2.SEVERITY_ERROR, "Repository has a detached HEAD.")
    assert item.diagnostic_id == "DIAGIT-GIT-002"
    assert item.category == "git-state"
    assert item.error_class == "integrity"
    assert item.retryable is False


def test_catalog_is_sorted_and_machine_readable() -> None:
    catalog = diagnostics_catalog()
    assert catalog == sorted(catalog, key=lambda item: item["id"])
    assert diagnostic("PROBE_FAILED").severity_name == "CRITICAL"
    missing = diagnostic("EXPECTED_REPOSITORY_MISSING")
    assert missing.diagnostic_id == "DIAGIT-CTL-003"
    assert missing.error_class == "state"
    assert missing.repair_uri == "diagit://onedev/{repository}/doctor-repair-validator"
    green_pull = diagnostic("PR_GREEN_REQUIRES_MERGE")
    assert green_pull.repair_uri == "diagit://validator/{repository}/exact-head-approval"
    assert diagnostic("STANDARD_CONFORMANCE_AUDIT_REQUIRED").error_class == "policy"
    assert diagnostic("ADOPTION_CONFORMANCE_VALIDATION_REQUIRED").error_class == "integrity"
    assert diagnostic("REPOSITORY_PROFILE_VALIDATION_REQUIRED").error_class == "configuration"
    assert (
        diagnostic("REPOSITORY_RESPONSIBILITY_BOUNDARY_REVIEW_REQUIRED").error_class
        == "policy"
    )
    assert diagnostic("RESOLUTION_TICKET_CURRENCY_AUDIT_REQUIRED").error_class == "state"
    assert diagnostic("SECRET_INTAKE_REQUIRED").error_class == "security"
    assert diagnostic("SECRET_INTAKE_REQUIRED").repair_uri == ""


def test_package_versions_are_consistent() -> None:
    root = Path(__file__).parents[1]
    declared = (root / "VERSION").read_text(encoding="utf-8").strip()
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    assert diagit.__version__ == declared == project["project"]["version"]


def test_responsibility_boundary_separates_diagit_from_monag_and_exposes_cli(
    tmp_path: Path,
) -> None:
    from io import StringIO
    from unittest.mock import patch

    boundary = responsibility_boundary()
    assert boundary["owner"] == "diagit"
    assert "git-repository-state" in boundary["owns"]
    assert "linked-worktree-topology" in boundary["owns"]
    assert "remote-origin-path-identity-and-org-aliases" in boundary["owns"]
    assert "systemd-service-unit-liveness" in boundary["excludes"]
    assert "http-daemon-health-endpoints" in boundary["excludes"]

    monag = boundary["peer_boundaries"]["monag"]
    assert "systemd-user-executor-liveness" in monag["owns"]
    assert "live-agent-process-supervision" in monag["owns"]
    assert "operational-autonomy-queue-and-stall-telemetry" in monag["owns"]

    contract = boundary["daemon_polling_contract"]
    assert "--findings" in contract["recommended_invocation"]
    assert "--budget-seconds" in contract["recommended_invocation"]
    assert "--org-alias" in contract["recommended_invocation"]
    assert contract["workspace_alias_config"] == ".diagit-aliases.json"
    assert contract["exit_codes"] == {"0": "complete", "1": "incomplete_cancelled_or_failed"}

    out = StringIO()
    with patch("sys.stdout", out):
        rc = main(["--state-dir", str(tmp_path / "state"), "diagnostics", "boundary"])
    assert rc == 0
    assert json.loads(out.getvalue()) == boundary
