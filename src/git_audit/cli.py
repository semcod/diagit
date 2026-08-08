"""Command-line and Git external-command interface."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from git_audit.application.service import AuditService
from git_audit.messages import AuditFleet, Findings, FleetSummary, RebuildProjection, RepositoryReport
from git_audit.uri import parse_process_uri


def default_state_dir() -> Path:
    base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
    return Path(os.environ.get("GIT_AUDIT_STATE_DIR", base / "git-audit"))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="git-audit", description="Read-only audit of a local Git fleet")
    parser.add_argument("--state-dir", type=Path, default=default_state_dir())
    subparsers = parser.add_subparsers(dest="command", required=True)
    audit = subparsers.add_parser("audit")
    audit.add_argument("--root", type=Path, default=Path.home() / "github")
    audit.add_argument("--workers", type=int, default=min(32, (os.cpu_count() or 4) * 2))
    query = subparsers.add_parser("query")
    queries = query.add_subparsers(dest="query", required=True)
    queries.add_parser("summary")
    repo = queries.add_parser("repo")
    repo.add_argument("repository_id")
    findings = queries.add_parser("findings")
    findings.add_argument("--code")
    findings.add_argument("--severity")
    findings.add_argument("--limit", type=int, default=100)
    uri = subparsers.add_parser("uri")
    uri.add_argument("process_uri")
    subparsers.add_parser("rebuild")
    return parser


def _dispatch(
    service: AuditService, args: argparse.Namespace
) -> dict[str, Any] | list[dict[str, Any]] | None:
    if args.command == "audit":
        return service.execute(AuditFleet(root=args.root, workers=args.workers))
    if args.command == "rebuild":
        return service.execute(RebuildProjection())
    if args.command == "query":
        query: FleetSummary | RepositoryReport | Findings
        if args.query == "summary":
            query = FleetSummary()
        elif args.query == "repo":
            query = RepositoryReport(args.repository_id)
        else:
            query = Findings(args.code, args.severity, args.limit)
        return service.query(query)
    process = parse_process_uri(args.process_uri)
    if isinstance(process, (AuditFleet, RebuildProjection)):
        return service.execute(process)
    return service.query(process)


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    service = AuditService(args.state_dir)
    try:
        result = _dispatch(service, args)
    finally:
        service.close()
    if result is None:
        print(json.dumps({"status": "not_found"}, sort_keys=True))
        return 4
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0
