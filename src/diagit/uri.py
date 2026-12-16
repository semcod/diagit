"""Allowlisted URI adapters to CQRS messages."""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from urllib.parse import SplitResult, parse_qs, unquote, urlsplit

from diagit.messages import (
    AuditFleet,
    AuditForgeAccounts,
    AuditOrganization,
    Findings,
    FleetSummary,
    ObserveWorktrees,
    OrganizationFindings,
    OrganizationSummary,
    RebuildProjection,
    RecommendForgeProvider,
    RepositoryReport,
    WorktreeReport,
)

Process = (
    AuditFleet
    | AuditOrganization
    | RebuildProjection
    | FleetSummary
    | OrganizationFindings
    | OrganizationSummary
    | RepositoryReport
    | Findings
    | AuditForgeAccounts
    | RecommendForgeProvider
    | ObserveWorktrees
    | WorktreeReport
)


class InvalidProcessUri(ValueError):
    pass


def _parse_fleet(
    parsed: SplitResult, parts: tuple[str, ...], query: dict[str, list[str]]
) -> Process | None:
    if parsed.netloc == "fleet" and parts == ("audit",):
        if set(query) - {"root", "workers", "layout"}:
            raise InvalidProcessUri("unsupported audit query parameter")
        root = Path(query.get("root", [str(Path.home() / "github")])[0])
        workers = int(query.get("workers", ["8"])[0])
        layout = query.get("layout", ["auto"])[0]
        if layout not in {"auto", "fleet", "organization"}:
            raise InvalidProcessUri("audit layout must be auto, fleet, or organization")
        return AuditFleet(root=root, workers=workers, layout=layout)
    if parsed.netloc == "fleet" and parts == ("worktrees",):
        if set(query) - {"root", "workers", "layout", "repositories"}:
            raise InvalidProcessUri("unsupported worktree observation query parameter")
        root = Path(query.get("root", [str(Path.home() / "github")])[0])
        workers = int(query.get("workers", ["8"])[0])
        layout = query.get("layout", ["auto"])[0]
        if layout not in {"auto", "fleet", "organization"}:
            raise InvalidProcessUri("worktree layout must be auto, fleet, or organization")
        repositories = tuple(filter(None, query.get("repositories", [""])[0].split(",")))
        return ObserveWorktrees(
            root=root, workers=workers, layout=layout, repositories=repositories
        )
    if parsed.netloc == "fleet" and parts == ("query", "worktrees"):
        if set(query) - {"repository", "dirty_only", "present", "limit", "offset"}:
            raise InvalidProcessUri("unsupported worktree report query parameter")
        present = query.get("present", ["present"])[0]
        if present not in {"present", "missing", "all"}:
            raise InvalidProcessUri("worktree present filter must be present, missing, or all")
        return WorktreeReport(
            repository_id=query.get("repository", [None])[0],
            dirty_only=query.get("dirty_only", ["false"])[0].lower() in {"1", "true", "yes"},
            limit=int(query.get("limit", ["200"])[0]),
            offset=int(query.get("offset", ["0"])[0]),
            present=present,
        )
    if parsed.netloc == "fleet" and parts == ("query", "summary") and not query:
        return FleetSummary()
    if parsed.netloc == "fleet" and parts == ("query", "findings"):
        if set(query) - {"code", "severity", "limit", "offset"}:
            raise InvalidProcessUri("unsupported findings query parameter")
        return Findings(
            code=query.get("code", [None])[0],
            severity=query.get("severity", [None])[0],
            limit=int(query.get("limit", ["100"])[0]),
            offset=int(query.get("offset", ["0"])[0]),
        )
    return None


def _parse_repository(
    parsed: SplitResult, parts: tuple[str, ...], query: dict[str, list[str]]
) -> Process | None:
    if parsed.netloc == "repository" and len(parts) == 4 and parts[2:] == ("query", "report") and not query:
        return RepositoryReport(repository_id=f"{parts[0]}/{parts[1]}")
    return None


def _parse_projection(
    parsed: SplitResult, parts: tuple[str, ...], query: dict[str, list[str]]
) -> Process | None:
    if parsed.netloc == "projection" and parts == ("rebuild",) and not query:
        return RebuildProjection()
    return None


def _parse_forge(
    parsed: SplitResult, parts: tuple[str, ...], query: dict[str, list[str]]
) -> Process | None:
    if parsed.netloc == "forge" and parts == ("audit",):
        if set(query) - {"providers", "max_items"}:
            raise InvalidProcessUri("unsupported forge audit query parameter")
        providers = tuple(filter(None, query.get("providers", ["github,gitlab,gitea,bitbucket"])[0].split(",")))
        return AuditForgeAccounts(providers=providers, max_items=int(query.get("max_items", ["1000"])[0]))
    if parsed.netloc == "forge" and parts == ("query", "recommend"):
        if set(query) - {"requires", "visibility", "prefer_self_managed"}:
            raise InvalidProcessUri("unsupported forge recommendation query parameter")
        required = tuple(filter(None, query.get("requires", [""])[0].split(",")))
        preferred = query.get("prefer_self_managed", ["false"])[0].lower() in {"1", "true", "yes"}
        return RecommendForgeProvider(required, query.get("visibility", [""])[0], preferred)
    return None


def _parse_github(
    parsed: SplitResult, parts: tuple[str, ...], query: dict[str, list[str]]
) -> Process | None:
    if parsed.netloc == "github" and len(parts) == 2 and parts[1] == "audit" and not query:
        return AuditOrganization(parts[0])
    if parsed.netloc == "github" and parts[1:] == ("query", "summary") and len(parts) == 3 and not query:
        return OrganizationSummary(parts[0])
    if parsed.netloc == "github" and parts[1:] == ("query", "findings") and len(parts) == 3:
        if set(query) - {"code", "severity", "limit", "offset"}:
            raise InvalidProcessUri("unsupported findings query parameter")
        return OrganizationFindings(
            organization=parts[0],
            code=query.get("code", [None])[0],
            severity=query.get("severity", [None])[0],
            limit=int(query.get("limit", ["100"])[0]),
            offset=int(query.get("offset", ["0"])[0]),
        )
    return None


def parse_process_uri(uri: str) -> Process:
    parsed = urlsplit(uri)
    if parsed.scheme != "diagit" or parsed.fragment:
        raise InvalidProcessUri("URI must use diagit:// and must not contain a fragment")
    path = PurePosixPath(unquote(parsed.path))
    parts = tuple(part for part in path.parts if part != "/")
    query = parse_qs(parsed.query, strict_parsing=True)
    message = _parse_fleet(parsed, parts, query)
    if message is not None:
        return message
    message = _parse_repository(parsed, parts, query)
    if message is not None:
        return message
    message = _parse_projection(parsed, parts, query)
    if message is not None:
        return message
    message = _parse_forge(parsed, parts, query)
    if message is not None:
        return message
    message = _parse_github(parsed, parts, query)
    if message is not None:
        return message
    raise InvalidProcessUri("URI is not in the diagit process catalog")
