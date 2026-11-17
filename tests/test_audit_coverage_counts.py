"""Inventory-only observations must not make `scanned` exceed `total` (ticket-081)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from diagit.application.service import AuditService
from diagit.messages import AuditFleet


def _git(repo: Path, *args: str) -> None:
    subprocess.run(("git", "-C", str(repo), *args), check=True, capture_output=True, text=True)


def _create_repo(root: Path, owner: str, name: str) -> None:
    repo = root / owner / name
    repo.mkdir(parents=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Tester")
    _git(repo, "config", "user.email", "tester@example.com")
    (repo / "README.md").write_text(f"# {name}\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")


def _entry(repository_id: str, digit: str) -> dict[str, object]:
    return {
        "repository_id": repository_id,
        "required": True,
        "lifecycle": "active",
        "visibility": "private",
        "default_branch": "main",
        "profile_ref": "profile://subactor/repository/private-v1",
        "desired_state_digest": digit * 64,
    }


def test_missing_expected_repository_is_reported_but_not_counted_as_scanned(tmp_path: Path) -> None:
    fleet_root = tmp_path / "fleet"
    _create_repo(fleet_root, "subactor", "alpha")
    inventory = tmp_path / "inventory.json"
    inventory.write_text(
        json.dumps(
            {
                "schema": "diagit.desired-repository-inventory/v1",
                "inventory_id": "subactor.repositories",
                "version": "1.0.0",
                "organization": "subactor",
                "coverage": "complete",
                "repositories": [_entry("subactor/alpha", "1"), _entry("subactor/missing", "2")],
            }
        ),
        encoding="utf-8",
    )

    service = AuditService(tmp_path / "state")
    try:
        result = service.execute(
            AuditFleet(fleet_root, workers=1, layout="fleet", inventories=(inventory,))
        )
        findings, _, _ = service.run_findings(result["run_id"])
    finally:
        service.close()

    assert result["status"] == "complete"
    assert result["total"] == 1
    assert result["scanned"] == 1
    assert result["coverage"]["inventory_only"] == 1
    assert result["scanned"] <= result["total"]
    assert any(
        item["repository_id"] == "subactor/missing" and item["code"] == "EXPECTED_REPOSITORY_MISSING"
        for item in findings
    )
