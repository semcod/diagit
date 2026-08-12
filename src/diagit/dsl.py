"""Deterministic parser for the GBNF-constrained Diagit request DSL."""

from __future__ import annotations

import re
import shlex
from importlib.resources import files
from pathlib import Path
from typing import Any

from diagit.application.service import AuditService
from diagit.messages import AuditFleet, Findings, FleetSummary, RebuildProjection, RepositoryReport

DslMessage = AuditFleet | RebuildProjection | FleetSummary | RepositoryReport | Findings
_REPOSITORY = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class DslError(ValueError):
    code = "DIAGIT-REQUEST-INVALID"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code


def grammar_text() -> str:
    return (
        files("diagit")
        .joinpath("grammars/diagit-request.v1.gbnf")
        .read_text(encoding="utf-8")
    )


def _integer(value: str, *, name: str, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise DslError(f"{name} must be an integer") from exc
    if not minimum <= parsed <= maximum:
        raise DslError(f"{name} must be between {minimum} and {maximum}")
    return parsed


def parse_dsl(source: str) -> DslMessage:
    lines = source.splitlines()
    if len(lines) != 3 or lines[0] != "```diagitdsl" or lines[2] != "```":
        raise DslError("request must be one fenced diagitdsl statement")
    try:
        tokens = shlex.split(lines[1], posix=True)
    except ValueError as exc:
        raise DslError("invalid quoted DSL value") from exc
    if tokens == ["COMMAND", "REBUILD"]:
        return RebuildProjection()
    if tokens == ["QUERY", "SUMMARY"]:
        return FleetSummary()
    if len(tokens) == 8 and tokens[:3] == ["COMMAND", "AUDIT", "ROOT"]:
        if tokens[4] != "WORKERS" or tokens[6] != "REGISTRIES":
            raise DslError("invalid COMMAND AUDIT field order")
        if tokens[7] not in {"true", "false"}:
            raise DslError("REGISTRIES must be true or false")
        return AuditFleet(
            root=Path(tokens[3]),
            workers=_integer(tokens[5], name="WORKERS", minimum=1, maximum=64),
            check_registries=tokens[7] == "true",
        )
    if len(tokens) == 4 and tokens[:3] == ["QUERY", "REPOSITORY", "ID"]:
        if not _REPOSITORY.fullmatch(tokens[3]):
            raise DslError("repository ID must be owner/name")
        return RepositoryReport(tokens[3])
    if len(tokens) == 10 and tokens[:3] == ["QUERY", "FINDINGS", "CODE"]:
        if tokens[4] != "SEVERITY" or tokens[6] != "LIMIT" or tokens[8] != "OFFSET":
            raise DslError("invalid QUERY FINDINGS field order")
        return Findings(
            code=None if tokens[3] == "*" else tokens[3],
            severity=None if tokens[5] == "*" else tokens[5],
            limit=_integer(tokens[7], name="LIMIT", minimum=1, maximum=1000),
            offset=_integer(tokens[9], name="OFFSET", minimum=0, maximum=10_000_000),
        )
    raise DslError("statement is not in the Diagit DSL command/query catalog")


def restrict_audit_root(message: DslMessage, allowed_root: Path) -> DslMessage:
    if not isinstance(message, AuditFleet):
        return message
    root = message.root.expanduser().resolve()
    boundary = allowed_root.expanduser().resolve()
    if root != boundary and boundary not in root.parents:
        raise DslError(
            "audit root escapes the configured execution boundary",
            code="DIAGIT-ROOT-ESCAPE",
        )
    return AuditFleet(
        root=root,
        workers=message.workers,
        organizations=message.organizations,
        repositories=message.repositories,
        excluded_repositories=message.excluded_repositories,
        check_registries=message.check_registries,
        layout=message.layout,
    )


def dispatch_dsl(service: AuditService, message: DslMessage) -> dict[str, Any] | list[dict[str, Any]] | None:
    if isinstance(message, (AuditFleet, RebuildProjection)):
        return service.execute(message)
    return service.query(message)
