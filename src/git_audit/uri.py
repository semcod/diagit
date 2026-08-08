"""Allowlisted URI adapters to CQRS messages."""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from urllib.parse import parse_qs, unquote, urlsplit

from git_audit.messages import AuditFleet, Findings, FleetSummary, RebuildProjection, RepositoryReport

Process = AuditFleet | RebuildProjection | FleetSummary | RepositoryReport | Findings


class InvalidProcessUri(ValueError):
    pass


def parse_process_uri(uri: str) -> Process:
    parsed = urlsplit(uri)
    if parsed.scheme != "git-audit" or parsed.fragment:
        raise InvalidProcessUri("URI must use git-audit:// and must not contain a fragment")
    path = PurePosixPath(unquote(parsed.path))
    parts = tuple(part for part in path.parts if part != "/")
    query = parse_qs(parsed.query, strict_parsing=True)
    if parsed.netloc == "fleet" and parts == ("audit",):
        if set(query) - {"root", "workers"}:
            raise InvalidProcessUri("unsupported audit query parameter")
        root = Path(query.get("root", [str(Path.home() / "github")])[0])
        workers = int(query.get("workers", ["8"])[0])
        return AuditFleet(root=root, workers=workers)
    if parsed.netloc == "fleet" and parts == ("query", "summary") and not query:
        return FleetSummary()
    if parsed.netloc == "fleet" and parts == ("query", "findings"):
        if set(query) - {"code", "severity", "limit"}:
            raise InvalidProcessUri("unsupported findings query parameter")
        return Findings(
            code=query.get("code", [None])[0],
            severity=query.get("severity", [None])[0],
            limit=int(query.get("limit", ["100"])[0]),
        )
    if parsed.netloc == "repository" and len(parts) == 4 and parts[2:] == ("query", "report") and not query:
        return RepositoryReport(repository_id=f"{parts[0]}/{parts[1]}")
    if parsed.netloc == "projection" and parts == ("rebuild",) and not query:
        return RebuildProjection()
    raise InvalidProcessUri("URI is not in the git-audit process catalog")
