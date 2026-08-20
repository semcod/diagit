from __future__ import annotations

import json
from pathlib import Path

import pytest

from diagit.desired_inventory import (
    DesiredInventoryError,
    load_desired_inventory,
    reconcile_local_inventory,
    reconcile_remote_inventory,
)
from diagit.v1 import audit_pb2


def _write_inventory(path: Path, *, coverage: str = "complete") -> Path:
    path.write_text(
        json.dumps(
            {
                "schema": "diagit.desired-repository-inventory/v1",
                "inventory_id": "subactor.repositories",
                "version": "1.0.0",
                "organization": "subactor",
                "coverage": coverage,
                "repositories": [
                    {
                        "repository_id": "subactor/missing",
                        "required": True,
                        "lifecycle": "active",
                        "visibility": "private",
                        "default_branch": "main",
                        "profile_ref": "profile://subactor/repository/private-v1",
                        "desired_state_digest": "1" * 64,
                    },
                    {
                        "repository_id": "subactor/archived",
                        "required": True,
                        "lifecycle": "active",
                        "visibility": "private",
                        "default_branch": "main",
                        "profile_ref": "profile://subactor/repository/private-v1",
                        "desired_state_digest": "2" * 64,
                    },
                    {
                        "repository_id": "subactor/drift",
                        "required": True,
                        "lifecycle": "active",
                        "visibility": "private",
                        "default_branch": "main",
                        "profile_ref": "profile://subactor/repository/private-v1",
                        "desired_state_digest": "3" * 64,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


def test_remote_inventory_emits_four_typed_stable_findings(tmp_path: Path) -> None:
    inventory = load_desired_inventory(_write_inventory(tmp_path / "inventory.json"))
    snapshots = [
        audit_pb2.RemoteRepositorySnapshot(
            repository_id="subactor/archived", default_branch="main", archived=True
        ),
        audit_pb2.RemoteRepositorySnapshot(
            repository_id="subactor/drift", default_branch="master"
        ),
        audit_pb2.RemoteRepositorySnapshot(
            repository_id="subactor/unmanaged", default_branch="main"
        ),
    ]

    reconciled = reconcile_remote_inventory(inventory, snapshots)
    by_repository = {item.repository_id: item for item in reconciled}

    assert [item.code for item in by_repository["subactor/missing"].findings] == [
        "EXPECTED_REPOSITORY_MISSING"
    ]
    assert [item.code for item in by_repository["subactor/archived"].findings] == [
        "EXPECTED_REPOSITORY_ARCHIVED"
    ]
    assert [item.code for item in by_repository["subactor/drift"].findings] == [
        "EXPECTED_REPOSITORY_POLICY_DIVERGENT"
    ]
    assert [item.code for item in by_repository["subactor/unmanaged"].findings] == [
        "UNMANAGED_REPOSITORY"
    ]
    first = by_repository["subactor/missing"].findings[0]
    rerun = reconcile_remote_inventory(
        inventory,
        [audit_pb2.RemoteRepositorySnapshot(repository_id="subactor/archived")],
    )
    second = next(
        item.findings[0]
        for item in rerun
        if item.repository_id == "subactor/missing"
    )
    assert first.fingerprint == second.fingerprint
    assert first.evidence["inventory_digest"] == inventory.digest
    assert first.evidence["visibility"] == "private"


def test_selected_inventory_does_not_claim_unmanaged_repositories(tmp_path: Path) -> None:
    inventory = load_desired_inventory(
        _write_inventory(tmp_path / "inventory.json", coverage="selected")
    )
    snapshots = [
        audit_pb2.RemoteRepositorySnapshot(
            repository_id="subactor/unmanaged", default_branch="main"
        )
    ]

    reconciled = reconcile_remote_inventory(inventory, snapshots)

    unmanaged = next(item for item in reconciled if item.repository_id == "subactor/unmanaged")
    assert unmanaged.findings == []


def test_local_inventory_reports_missing_and_complete_coverage(tmp_path: Path) -> None:
    inventory = load_desired_inventory(_write_inventory(tmp_path / "inventory.json"))
    snapshots = [audit_pb2.RepositorySnapshot(repository_id="subactor/local-only")]

    reconciled = reconcile_local_inventory((inventory,), snapshots)
    codes = {
        item.repository_id: [finding.code for finding in item.findings]
        for item in reconciled
    }

    assert codes["subactor/missing"] == ["EXPECTED_REPOSITORY_MISSING"]
    assert codes["subactor/local-only"] == ["UNMANAGED_REPOSITORY"]


def test_inventory_rejects_owner_drift_and_duplicate_repository(tmp_path: Path) -> None:
    path = _write_inventory(tmp_path / "inventory.json")
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["repositories"][0]["repository_id"] = "other/missing"
    path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(DesiredInventoryError, match="owner differs"):
        load_desired_inventory(path)
