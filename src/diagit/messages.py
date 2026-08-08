"""CQRS command and query messages."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AuditFleet:
    root: Path
    workers: int = 8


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
