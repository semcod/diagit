"""Bounded near-real-time audit and repair-plan preparation."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from diagit.application.control_service import ControlService
from diagit.application.service import AuditService
from diagit.desired_inventory import load_desired_inventory
from diagit.messages import AuditFleet


@dataclass(frozen=True)
class WatchRequest:
    source: str
    output_dir: Path
    root: Path
    layout: str = "auto"
    workers: int = 8
    organizations: tuple[str, ...] = ()
    repositories: tuple[str, ...] = ()
    excluded_repositories: tuple[str, ...] = ()
    codes: tuple[str, ...] = ()
    check_registries: bool = False
    interval_seconds: float = 30.0
    max_cycles: int = 1
    inventories: tuple[Path, ...] = ()
    org_aliases: tuple[str, ...] = ()


class WatchService:
    """Repeat observation and plan preparation without granting mutations.

    ``max_cycles=0`` means run until interrupted. Every repair remains a normal
    Diagit control plan: a separate digest-bound authority grant is required by
    ``diagit apply`` before OneDev may run Doctor, Repair and Validator.
    """

    def __init__(
        self,
        audit: AuditService,
        control: ControlService,
        *,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.audit = audit
        self.control = control
        self.sleep = sleep

    def run(self, request: WatchRequest) -> dict[str, Any]:
        self._validate(request)
        output_root = request.output_dir.expanduser().resolve()
        output_root.mkdir(parents=True, exist_ok=True)
        cycles: list[dict[str, Any]] = []
        interrupted = False
        cycle_number = 0
        try:
            while request.max_cycles == 0 or cycle_number < request.max_cycles:
                cycle_number += 1
                cycle_dir = output_root / f"cycle-{cycle_number:06d}"
                cycles.append(self._cycle(request, cycle_dir, cycle_number))
                if request.max_cycles != 0 and cycle_number >= request.max_cycles:
                    break
                self.sleep(request.interval_seconds)
        except KeyboardInterrupt:
            interrupted = True
        return {
            "status": "interrupted" if interrupted else "complete",
            "source": request.source,
            "cycle_count": len(cycles),
            "new_plan_count": sum(int(item["new_plan_count"]) for item in cycles),
            "deduplicated_plan_count": sum(
                int(item["deduplicated_plan_count"]) for item in cycles
            ),
            "authority_required": True,
            "next_process": "diagit apply -> OneDev doctor/repair/validator",
            "cycles": cycles,
        }

    def _cycle(
        self, request: WatchRequest, cycle_dir: Path, cycle_number: int
    ) -> dict[str, Any]:
        if request.source == "local":
            audit = self.audit.execute(
                AuditFleet(
                    root=request.root,
                    workers=request.workers,
                    organizations=request.organizations,
                    repositories=request.repositories,
                    excluded_repositories=request.excluded_repositories,
                    check_registries=request.check_registries,
                    layout=request.layout,
                    inventories=request.inventories,
                    org_aliases=request.org_aliases,
                )
            )
            plans = self.control.generate_local_repair_plans_from_findings(
                cycle_dir / "plans",
                codes=list(request.codes) or None,
                organizations=list(request.organizations) or None,
                repositories=list(request.repositories) or None,
                excluded_repositories=list(request.excluded_repositories) or None,
            )
            return self._cycle_result(cycle_number, [audit], [plans])

        audits: list[dict[str, Any]] = []
        plan_sets: list[dict[str, Any]] = []
        inventory_by_organization = {
            inventory.organization.lower(): path
            for path in request.inventories
            for inventory in [load_desired_inventory(path)]
        }
        if len(inventory_by_organization) != len(request.inventories):
            raise ValueError("only one desired inventory may govern an organization")
        for organization in request.organizations:
            audits.append(
                self.control.audit_organization(
                    organization, inventory_by_organization.get(organization.lower())
                )
            )
            plan_sets.append(
                self.control.generate_repair_plans_from_findings(
                    organization,
                    cycle_dir / organization / "plans",
                    codes=list(request.codes) or None,
                )
            )
        return self._cycle_result(cycle_number, audits, plan_sets)

    @staticmethod
    def _cycle_result(
        cycle_number: int,
        audits: list[dict[str, Any]],
        plan_sets: list[dict[str, Any]],
    ) -> dict[str, Any]:
        return {
            "cycle": cycle_number,
            "audits": audits,
            "plan_sets": plan_sets,
            "new_plan_count": sum(int(item["plan_count"]) for item in plan_sets),
            "deduplicated_plan_count": sum(
                int(item.get("deduplicated_plan_count", 0)) for item in plan_sets
            ),
        }

    @staticmethod
    def _validate(request: WatchRequest) -> None:
        if request.source not in {"local", "github"}:
            raise ValueError("watch source must be local or github")
        if request.source == "github" and not request.organizations:
            raise ValueError("github watch requires at least one organization")
        if request.interval_seconds < 1:
            raise ValueError("watch interval must be at least one second")
        if request.max_cycles < 0:
            raise ValueError("watch max cycles cannot be negative")
