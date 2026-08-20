"""Versioned desired repository inventory and deterministic reconciliation."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from diagit.domain import finding
from diagit.v1 import audit_pb2

INVENTORY_SCHEMA = "diagit.desired-repository-inventory/v1"
_IDENTIFIER = re.compile(r"[a-z][a-z0-9]*(?:[._:-][a-z0-9]+)*")
_SEMVER = re.compile(r"[1-9][0-9]*\.[0-9]+\.[0-9]+")
_ORGANIZATION = re.compile(r"[A-Za-z0-9_.-]+")
_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_BRANCH = re.compile(r"[A-Za-z0-9._/-]+")
_PROFILE = re.compile(r"profile://[A-Za-z0-9._:/-]+")
_SHA256 = re.compile(r"[a-f0-9]{64}")


class DesiredInventoryError(ValueError):
    pass


def canonical_digest(value: Any) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class DesiredRepository:
    repository_id: str
    required: bool
    lifecycle: str
    visibility: str
    default_branch: str
    profile_ref: str
    desired_state_digest: str


@dataclass(frozen=True)
class DesiredInventory:
    inventory_id: str
    version: str
    organization: str
    coverage: str
    repositories: tuple[DesiredRepository, ...]
    digest: str

    @property
    def by_repository(self) -> dict[str, DesiredRepository]:
        return {item.repository_id: item for item in self.repositories}


def _text(value: Any, pattern: re.Pattern[str], label: str, maximum: int = 320) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > maximum
        or pattern.fullmatch(value) is None
    ):
        raise DesiredInventoryError(f"invalid {label}")
    return value


def load_desired_inventory(path: Path) -> DesiredInventory:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DesiredInventoryError(f"invalid desired repository inventory: {exc}") from exc
    required = {
        "schema",
        "inventory_id",
        "version",
        "organization",
        "coverage",
        "repositories",
    }
    if not isinstance(payload, dict) or set(payload) != required:
        raise DesiredInventoryError("desired repository inventory has an open or incomplete shape")
    if payload.get("schema") != INVENTORY_SCHEMA:
        raise DesiredInventoryError("unsupported desired repository inventory schema")
    inventory_id = _text(payload.get("inventory_id"), _IDENTIFIER, "inventory id", 160)
    version = _text(payload.get("version"), _SEMVER, "inventory version", 40)
    organization = _text(payload.get("organization"), _ORGANIZATION, "organization", 100)
    coverage = payload.get("coverage")
    if coverage not in {"selected", "complete"}:
        raise DesiredInventoryError("inventory coverage must be selected or complete")
    rows = payload.get("repositories")
    if not isinstance(rows, list):
        raise DesiredInventoryError("inventory repositories must be a list")
    repositories: list[DesiredRepository] = []
    seen: set[str] = set()
    repository_keys = {
        "repository_id",
        "required",
        "lifecycle",
        "visibility",
        "default_branch",
        "profile_ref",
        "desired_state_digest",
    }
    for row in rows:
        if not isinstance(row, dict) or set(row) != repository_keys:
            raise DesiredInventoryError("inventory repository has an open or incomplete shape")
        repository_id = _text(row.get("repository_id"), _REPOSITORY, "repository id", 200)
        if repository_id.split("/", 1)[0].lower() != organization.lower():
            raise DesiredInventoryError("inventory repository owner differs from organization")
        if repository_id in seen:
            raise DesiredInventoryError(f"duplicate inventory repository: {repository_id}")
        seen.add(repository_id)
        required_value = row.get("required")
        if not isinstance(required_value, bool):
            raise DesiredInventoryError("repository required must be boolean")
        lifecycle = row.get("lifecycle")
        if lifecycle not in {"active", "archived"}:
            raise DesiredInventoryError("repository lifecycle must be active or archived")
        visibility = row.get("visibility")
        if visibility not in {"private", "internal", "public"}:
            raise DesiredInventoryError("repository visibility is invalid")
        default_branch = _text(row.get("default_branch"), _BRANCH, "default branch", 160)
        if default_branch.startswith("/") or ".." in default_branch.split("/"):
            raise DesiredInventoryError("default branch escapes its reference namespace")
        profile_ref = _text(row.get("profile_ref"), _PROFILE, "profile reference")
        desired_state_digest = _text(
            row.get("desired_state_digest"), _SHA256, "desired state digest", 64
        )
        repositories.append(
            DesiredRepository(
                repository_id=repository_id,
                required=required_value,
                lifecycle=str(lifecycle),
                visibility=str(visibility),
                default_branch=default_branch,
                profile_ref=profile_ref,
                desired_state_digest=desired_state_digest,
            )
        )
    return DesiredInventory(
        inventory_id=inventory_id,
        version=version,
        organization=organization,
        coverage=str(coverage),
        repositories=tuple(sorted(repositories, key=lambda item: item.repository_id)),
        digest=canonical_digest(payload),
    )


def _evidence(inventory: DesiredInventory, desired: DesiredRepository) -> dict[str, str]:
    return {
        "repository": desired.repository_id,
        "inventory_id": inventory.inventory_id,
        "inventory_version": inventory.version,
        "inventory_digest": inventory.digest,
        "desired_state_digest": desired.desired_state_digest,
        "visibility": desired.visibility,
        "default_branch": desired.default_branch,
        "profile_ref": desired.profile_ref,
    }


def reconcile_remote_inventory(
    inventory: DesiredInventory,
    snapshots: list[audit_pb2.RemoteRepositorySnapshot],
) -> list[audit_pb2.RemoteRepositorySnapshot]:
    if inventory.organization.lower() not in {
        snapshot.repository_id.split("/", 1)[0].lower() for snapshot in snapshots
    } and snapshots:
        raise DesiredInventoryError("inventory organization differs from observed snapshots")
    observed = {snapshot.repository_id: snapshot for snapshot in snapshots}
    desired_by_repository = inventory.by_repository
    for desired in inventory.repositories:
        snapshot = observed.get(desired.repository_id)
        evidence = _evidence(inventory, desired)
        if snapshot is None:
            if desired.required and desired.lifecycle == "active":
                missing = audit_pb2.RemoteRepositorySnapshot(
                    repository_id=desired.repository_id,
                    default_branch=desired.default_branch,
                )
                missing.findings.append(finding("EXPECTED_REPOSITORY_MISSING", evidence=evidence))
                snapshots.append(missing)
            continue
        if desired.required and desired.lifecycle == "active" and snapshot.archived:
            snapshot.findings.append(
                finding("EXPECTED_REPOSITORY_ARCHIVED", evidence=evidence)
            )
        drift: list[str] = []
        if snapshot.default_branch != desired.default_branch:
            drift.append("default_branch")
            evidence["observed_default_branch"] = snapshot.default_branch
        if desired.lifecycle == "archived" and not snapshot.archived:
            drift.append("lifecycle")
            evidence["observed_lifecycle"] = "active"
        if drift:
            evidence["drift"] = ",".join(drift)
            snapshot.findings.append(
                finding("EXPECTED_REPOSITORY_POLICY_DIVERGENT", evidence=evidence)
            )
    if inventory.coverage == "complete":
        for repository_id in sorted(set(observed) - set(desired_by_repository)):
            observed[repository_id].findings.append(
                finding(
                    "UNMANAGED_REPOSITORY",
                    evidence={
                        "repository": repository_id,
                        "inventory_id": inventory.inventory_id,
                        "inventory_version": inventory.version,
                        "inventory_digest": inventory.digest,
                    },
                )
            )
    snapshots.sort(key=lambda item: item.repository_id)
    return snapshots


def reconcile_local_inventory(
    inventories: tuple[DesiredInventory, ...],
    snapshots: list[audit_pb2.RepositorySnapshot],
) -> list[audit_pb2.RepositorySnapshot]:
    observed = {snapshot.repository_id: snapshot for snapshot in snapshots}
    for inventory in inventories:
        desired = inventory.by_repository
        for item in inventory.repositories:
            if item.repository_id not in observed and item.required and item.lifecycle == "active":
                missing = audit_pb2.RepositorySnapshot(repository_id=item.repository_id)
                missing.findings.append(
                    finding("EXPECTED_REPOSITORY_MISSING", evidence=_evidence(inventory, item))
                )
                snapshots.append(missing)
        if inventory.coverage == "complete":
            scoped = {
                repository_id
                for repository_id in observed
                if repository_id.split("/", 1)[0].lower() == inventory.organization.lower()
            }
            for repository_id in sorted(scoped - set(desired)):
                observed[repository_id].findings.append(
                    finding(
                        "UNMANAGED_REPOSITORY",
                        evidence={
                            "repository": repository_id,
                            "inventory_id": inventory.inventory_id,
                            "inventory_version": inventory.version,
                            "inventory_digest": inventory.digest,
                        },
                    )
                )
    snapshots.sort(key=lambda item: item.repository_id)
    return snapshots
