"""CQRS command and query messages."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AuditFleet:
    root: Path
    workers: int = 8
    organizations: tuple[str, ...] = ()
    repositories: tuple[str, ...] = ()
    excluded_repositories: tuple[str, ...] = ()
    check_registries: bool = False
    layout: str = "auto"
    inventories: tuple[Path, ...] = ()
    org_aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class ObserveWorktrees:
    """Observe the working state of every linked checkout under a root."""

    root: Path
    workers: int = 8
    organizations: tuple[str, ...] = ()
    repositories: tuple[str, ...] = ()
    excluded_repositories: tuple[str, ...] = ()
    layout: str = "auto"


@dataclass(frozen=True)
class WorktreeReport:
    repository_id: str | None = None
    dirty_only: bool = False
    limit: int = 200
    offset: int = 0
    present: str = "present"

    def __post_init__(self) -> None:
        if self.present not in {"present", "missing", "all"}:
            raise ValueError("worktree present filter must be present, missing, or all")


@dataclass(frozen=True)
class RebuildProjection:
    pass


@dataclass(frozen=True)
class FleetSummary:
    pass


@dataclass(frozen=True)
class RepositoryReport:
    repository_id: str


@dataclass(frozen=True)
class Findings:
    code: str | None = None
    severity: str | None = None
    limit: int = 100
    offset: int = 0


@dataclass(frozen=True)
class WindowComparison:
    since: str
    until: str
    repositories: tuple[str, ...] = ()
    root: str | None = None


@dataclass(frozen=True)
class AuditOrganization:
    organization: str


@dataclass(frozen=True)
class OrganizationSummary:
    organization: str


@dataclass(frozen=True)
class OrganizationFindings:
    organization: str
    code: str | None = None
    severity: str | None = None
    limit: int = 100
    offset: int = 0


@dataclass(frozen=True)
class GenerateGovernancePlan:
    organization: str
    output: Path


@dataclass(frozen=True)
class GenerateRepairPlan:
    repository_id: str
    task_id: str
    instruction: str
    output: Path


@dataclass(frozen=True)
class ApplyControlPlan:
    plan_path: Path
    authority_path: Path


@dataclass(frozen=True)
class AuditForgeAccounts:
    providers: tuple[str, ...] = ("github", "gitlab", "gitea", "bitbucket")
    max_items: int = 1000


@dataclass(frozen=True)
class RecommendForgeProvider:
    required_features: tuple[str, ...] = ()
    visibility: str = ""
    prefer_self_managed: bool = False
