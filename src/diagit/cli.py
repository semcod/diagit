"""Command-line and Git external-command interface."""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import threading
import time
from datetime import UTC
from pathlib import Path
from typing import Any

from diagit import __version__
from diagit.api import serve_api
from diagit.application.control_service import ControlService
from diagit.application.forge_service import ForgeTwinService
from diagit.application.service import AuditService
from diagit.application.watch_service import WatchRequest, WatchService
from diagit.application.worker_budget import resolve_cli_workers
from diagit.diagnostics import diagnostic, diagnostics_catalog, responsibility_boundary
from diagit.dsl import dispatch_dsl, grammar_text, parse_dsl
from diagit.infrastructure.github import GitHubCliProvider
from diagit.infrastructure.onedev_control import (
    OneDevControlClient,
    OneDevControlError,
    resolve_onedev_password_file,
)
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
    WindowComparison,
    WorktreeReport,
)
from diagit.operator import OperatorService, detect_scope
from diagit.priority_readings import build_priority_readings
from diagit.shell import run_shell
from diagit.uri import parse_process_uri


def default_state_dir() -> Path:
    base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
    return Path(os.environ.get("DIAGIT_STATE_DIR", base / "diagit"))


def _lease_freshness_map(repo_path: Path) -> dict[str, str]:
    from datetime import datetime

    leases_dir = repo_path / ".subactor" / "leases"
    if not leases_dir.is_dir():
        return {}
    now = datetime.now(UTC)
    by_worktree: dict[str, str] = {}
    for lf in leases_dir.glob("*.json"):
        try:
            data = json.loads(lf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        wt_id = str(data.get("worktreeId") or "").strip()
        if not wt_id:
            continue
        phase = str(data.get("phase") or "").lower()
        if phase in {"released", "merged", "closed", "cancelled", "completed"}:
            by_worktree[wt_id] = "terminal"
            continue
        exp = str(data.get("expiresAt") or "").strip()
        if exp:
            try:
                exp_dt = datetime.fromisoformat(exp)
                if exp_dt.tzinfo is None:
                    exp_dt = exp_dt.replace(tzinfo=UTC)
                by_worktree[wt_id] = "expired" if exp_dt < now else "live"
                continue
            except ValueError:
                pass
        by_worktree[wt_id] = "live"
    return by_worktree


def _collect_worktree_details(
    root: Path,
    *,
    layout: str = "auto",
    repositories: tuple[str, ...] = (),
    excluded_repositories: tuple[str, ...] = (),
    dirty_only: bool = False,
) -> dict[str, Any]:
    from diagit.infrastructure.git_probe import discover_repositories
    from diagit.infrastructure.worktree_probe import entries

    repos = discover_repositories(
        root,
        (),
        repositories,
        excluded_repositories,
        layout,
    )
    rows: list[dict[str, Any]] = []
    freshness_counts = {"live": 0, "expired": 0, "terminal": 0, "none": 0}
    for repo_path in repos:
        repo_id = f"{repo_path.parent.name}/{repo_path.name}"
        lease_map = _lease_freshness_map(repo_path)
        for wt in entries(repo_path, None):
            lease_state = lease_map.get(wt.path.name, "none") if wt.path != repo_path else "primary"
            if lease_state in freshness_counts:
                freshness_counts[lease_state] += 1
            if dirty_only and not wt.dirty:
                continue
            rows.append({
                "repository": repo_id,
                "path": str(wt.path),
                "branch": wt.branch,
                "present": wt.present,
                "dirty": wt.dirty,
                "writer": wt.writer,
                "lease_freshness": lease_state,
            })
    return {
        "worktrees": rows,
        "count": len(rows),
        "lease_freshness": freshness_counts,
    }


def _github_provider() -> GitHubCliProvider:
    vault_url = os.environ.get("DIAGIT_VAULT_URL", "").strip()
    if not vault_url:
        return GitHubCliProvider()
    try:
        from subactor_credential_vault import VaultLeaseClient
    except ImportError as error:
        raise RuntimeError("diagit_vault_client_unavailable") from error
    client = VaultLeaseClient(
        vault_url,
        Path(os.environ.get("DIAGIT_VAULT_SERVICE_TOKEN_FILE", "secrets/browser-agent-service-token")),
    )
    entry_id = os.environ.get("DIAGIT_GITHUB_VAULT_ENTRY_ID", "github-cli-runtime")

    def credential() -> str:
        return str(client.lease(
            entry_id=entry_id,
            origin="https://github.com",
            field="api_key",
            actor="bot:diagit",
            purpose="diagit.github.control",
            ticket_id=os.environ.get("DIAGIT_TICKET_ID", ""),
            grant_id=os.environ.get("DIAGIT_GRANT_ID", ""),
        ).value)

    return GitHubCliProvider(credential_provider=credential)


_MAX_QUERY_LIMIT = 1000


def _query_limit(value: str) -> int:
    """argparse type: a page size accepted by the projection (1..1000)."""
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid int value: {value!r}") from None
    if not 1 <= number <= _MAX_QUERY_LIMIT:
        raise argparse.ArgumentTypeError(
            f"must be between 1 and {_MAX_QUERY_LIMIT}; use --offset to page"
        )
    return number


def _query_offset(value: str) -> int:
    """argparse type: a non-negative page offset."""
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid int value: {value!r}") from None
    if number < 0:
        raise argparse.ArgumentTypeError("must not be negative")
    return number


def _add_audit_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    audit = subparsers.add_parser(
        "audit",
        help="audit local Git repositories, worktrees, branches, and remote topology",
    )
    audit.add_argument(
        "--root",
        type=Path,
        default=Path.home() / "github",
        help="fleet root (ROOT/owner/repository) or organization root (ROOT/repository)",
    )
    audit.add_argument(
        "--layout",
        choices=("auto", "fleet", "organization"),
        default="auto",
        help="interpret the audit root using this repository layout",
    )
    audit.add_argument("--workers", type=int, default=min(32, (os.cpu_count() or 4) * 2))
    audit.add_argument(
        "--load-ceiling",
        dest="load_ceiling",
        default=None,
        help="1-minute load average ceiling for automatic worker throttling (default: 24.0, 'off' to disable; overrides DIAGIT_LOAD_CEILING)",
    )
    audit.add_argument(
        "--organization",
        action="append",
        dest="organizations",
        help="include this organization; repeatable",
    )
    audit.add_argument(
        "--org-alias",
        action="append",
        dest="org_aliases",
        metavar="DIR=OWNER",
        help="allow local organization directory DIR to match remote owner OWNER; repeatable",
    )
    audit.add_argument(
        "--repository",
        action="append",
        dest="repositories",
        help="include an owner/name or bare-name glob; repeatable",
    )
    audit.add_argument(
        "--exclude-repository",
        action="append",
        dest="excluded_repositories",
        help="exclude an owner/name or bare-name glob; repeatable",
    )
    audit.add_argument(
        "--check-registries",
        action="store_true",
        help="compare public package manifests with npm and PyPI",
    )
    audit.add_argument(
        "--inventory",
        action="append",
        type=Path,
        dest="inventories",
        help="versioned desired repository inventory; repeatable across organizations",
    )
    audit.add_argument(
        "--findings",
        action="store_true",
        help="include discovered findings in the JSON audit output",
    )
    audit.add_argument(
        "--severity",
        choices=("SEVERITY_ERROR", "SEVERITY_WARNING", "SEVERITY_INFO"),
        help="filter attached findings by severity level",
    )
    audit.add_argument(
        "--fail-on-error",
        action="store_true",
        help="exit with status 1 if any SEVERITY_ERROR findings are discovered",
    )
    audit.add_argument(
        "--budget-seconds",
        dest="budget_seconds",
        default=None,
        help="overall monotonic deadline in seconds for discovery, probing, and post-processing",
    )
    audit.add_argument(
        "--resume",
        dest="resume",
        default=None,
        help="resume an incomplete audit from a persisted <run_id>:<digest> cursor",
    )


def _add_watch_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    watch = subparsers.add_parser(
        "watch", help="repeat audits and prepare deduplicated repair plans"
    )
    watch.add_argument("--source", choices=("local", "github"), default="local")
    watch.add_argument("--root", type=Path, default=Path.home() / "github")
    watch.add_argument("--layout", choices=("auto", "fleet", "organization"), default="auto")
    watch.add_argument("--workers", type=int, default=min(32, (os.cpu_count() or 4) * 2))
    watch.add_argument(
        "--load-ceiling",
        dest="load_ceiling",
        default=None,
        help="1-minute load average ceiling for automatic worker throttling (default: 24.0, 'off' to disable; overrides DIAGIT_LOAD_CEILING)",
    )
    watch.add_argument("--organization", action="append", dest="organizations")
    watch.add_argument(
        "--org-alias",
        action="append",
        dest="org_aliases",
        metavar="DIR=OWNER",
        help="allow local organization directory DIR to match remote owner OWNER; repeatable",
    )
    watch.add_argument("--repository", action="append", dest="repositories")
    watch.add_argument("--exclude-repository", action="append", dest="excluded_repositories")
    watch.add_argument("--check-registries", action="store_true")
    watch.add_argument("--inventory", action="append", type=Path, dest="inventories")
    watch.add_argument("--code", action="append", dest="codes")
    watch.add_argument("--output-dir", type=Path, required=True)
    watch.add_argument("--interval-seconds", type=float, default=30.0)
    watch.add_argument(
        "--max-cycles",
        type=int,
        default=1,
        help="number of cycles; 0 runs until interrupted",
    )


def _add_worktrees_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    worktrees = subparsers.add_parser(
        "worktrees", help="observe the working state of every linked checkout"
    )
    worktrees.add_argument("--root", type=Path, default=Path.home() / "github")
    worktrees.add_argument(
        "--layout", choices=("auto", "fleet", "organization"), default="auto"
    )
    worktrees.add_argument("--workers", type=int, default=min(32, (os.cpu_count() or 4) * 2))
    worktrees.add_argument(
        "--load-ceiling",
        dest="load_ceiling",
        default=None,
        help="1-minute load average ceiling for automatic worker throttling (default: 24.0, 'off' to disable; overrides DIAGIT_LOAD_CEILING)",
    )
    worktrees.add_argument("--repository", action="append", dest="repositories")
    worktrees.add_argument("--exclude-repository", action="append", dest="excluded_repositories")
    worktrees.add_argument("--details", action="store_true", help="include per-worktree details and lease freshness")
    worktrees.add_argument("--dirty-only", action="store_true", help="filter detailed worktrees to dirty checkouts")


def _add_ask_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    ask = subparsers.add_parser(
        "ask", help="read a saved audit via ApiFit (no new audit or state writes)", allow_abbrev=False
    )
    ask.add_argument("prompt", help="e.g. show summary or pokaż to repozytorium")
    ask.add_argument("--preview", action="store_true", help="print the CLI/DSL plan without reading data")
    ask.add_argument("--explain", action="store_true", help="explain the selected query without reading data")
    ask.add_argument("--json", action="store_true", help="emit structured JSON")
    ask.add_argument("--no-fallback", action="store_true", help="disable local model selection")


def _add_query_parsers(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    query = subparsers.add_parser("query")
    queries = query.add_subparsers(dest="query", required=True)
    queries.add_parser("summary")
    repo = queries.add_parser("repo")
    repo.add_argument("repository_id")
    findings = queries.add_parser("findings")
    findings.add_argument("--code")
    findings.add_argument("--severity")
    findings.add_argument("--limit", type=_query_limit, default=100)
    findings.add_argument("--offset", type=_query_offset, default=0)
    priority = subparsers.add_parser(
        "priority", help="emit typed, non-authorizing Wellmanifest priority inputs"
    )
    priority_commands = priority.add_subparsers(dest="priority_command", required=True)
    priority_readings = priority_commands.add_parser("readings")
    priority_readings.add_argument("--document", type=Path, required=True)
    worktree_query = queries.add_parser("worktrees")
    worktree_query.add_argument("--repository")
    worktree_query.add_argument("--dirty-only", action="store_true")
    worktree_query.add_argument(
        "--present", choices=("present", "missing", "all"), default="present"
    )
    worktree_query.add_argument("--limit", type=_query_limit, default=200)
    worktree_query.add_argument("--offset", type=_query_offset, default=0)
    window_query = queries.add_parser("window")
    window_query.add_argument("--since", required=True)
    window_query.add_argument("--until", required=True)
    window_query.add_argument("--repository", action="append", dest="repositories")
    window_query.add_argument("--root")


def _add_uri_parsers(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    uri = subparsers.add_parser("uri")
    uri.add_argument("process_uri")
    subparsers.add_parser("rebuild")


def _add_diagnostics_parsers(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    diagnostics = subparsers.add_parser("diagnostics")
    diagnostic_commands = diagnostics.add_subparsers(dest="diagnostic_command", required=True)
    diagnostic_commands.add_parser("list")
    diagnostic_commands.add_parser(
        "boundary",
        help="print the diagit vs monag responsibility boundary and daemon polling contract",
    )
    diagnostic_show = diagnostic_commands.add_parser("show")
    diagnostic_show.add_argument("code")


def _add_remote_parsers(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    remote = subparsers.add_parser("remote")
    remote_commands = remote.add_subparsers(dest="remote_command", required=True)
    remote_audit = remote_commands.add_parser("audit")
    remote_audit.add_argument("--organization", required=True)
    remote_audit.add_argument("--inventory", type=Path)
    remote_summary = remote_commands.add_parser("summary")
    remote_summary.add_argument("--organization", required=True)
    remote_findings = remote_commands.add_parser("findings")
    remote_findings.add_argument("--organization", required=True)
    remote_findings.add_argument("--code")
    remote_findings.add_argument("--severity")
    remote_findings.add_argument("--limit", type=_query_limit, default=100)
    remote_findings.add_argument("--offset", type=_query_offset, default=0)


def _add_plan_parsers(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    plan = subparsers.add_parser("plan")
    plan_commands = plan.add_subparsers(dest="plan_command", required=True)
    governance = plan_commands.add_parser("governance")
    governance.add_argument("--organization", required=True)
    governance.add_argument("--output", type=Path, required=True)
    governance.add_argument("--archive-unmerged", action="store_true")
    governance.add_argument("--rename-default-to-main", action="store_true")
    repair = plan_commands.add_parser("repair")
    repair.add_argument("--repository", required=True)
    repair.add_argument("--task-id", required=True)
    repair.add_argument("--instruction-file", type=Path, required=True)
    repair.add_argument("--output", type=Path, required=True)
    repairs = plan_commands.add_parser("repairs")
    repairs.add_argument("--organization", required=True)
    repairs.add_argument("--output-dir", type=Path, required=True)
    repairs.add_argument("--code", action="append", dest="codes")
    fleet_repairs = plan_commands.add_parser("fleet-repairs")
    fleet_repairs.add_argument("--output-dir", type=Path, required=True)
    fleet_repairs.add_argument("--organization", action="append", dest="organizations")
    fleet_repairs.add_argument("--repository", action="append", dest="repositories")
    fleet_repairs.add_argument(
        "--exclude-repository", action="append", dest="excluded_repositories"
    )
    fleet_repairs.add_argument("--code", action="append", dest="codes")
    worktrees = plan_commands.add_parser("worktrees")
    worktrees.add_argument("--output-dir", type=Path, required=True)
    worktrees.add_argument("--organization", action="append", dest="organizations")
    worktrees.add_argument("--repository", action="append", dest="repositories")
    worktrees.add_argument(
        "--advisory",
        action="store_true",
        help="Attach an advisory SubLLM review of each plan; never changes the verdict.",
    )
    restore = plan_commands.add_parser("restore")
    restore.add_argument("--repository", required=True)
    restore.add_argument("--branch", required=True)
    restore.add_argument("--tag", required=True)
    restore.add_argument("--expected-head", required=True)
    restore.add_argument("--output", type=Path, required=True)


def _add_apply_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    apply = subparsers.add_parser("apply")
    apply.add_argument("plan", type=Path)
    apply.add_argument("--authority-file", type=Path, required=True)
    apply.add_argument("--confirm-apply", action="store_true", required=True)
    apply.add_argument("--onedev-url", default=os.environ.get("ONEDEV_AGENT_URL", "http://127.0.0.1:6612"))
    apply.add_argument("--onedev-user", default=os.environ.get("ONEDEV_AGENT_USER", "onedev-admin"))
    apply.add_argument(
        "--onedev-password-file",
        type=Path,
        default=None,
    )


def _add_onedev_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    onedev = subparsers.add_parser("onedev")
    onedev.add_argument("action", choices=["status", "monitor"])
    onedev.add_argument("--onedev-url", default=os.environ.get("ONEDEV_AGENT_URL", "http://127.0.0.1:6612"))
    onedev.add_argument("--onedev-user", default=os.environ.get("ONEDEV_AGENT_USER", "onedev-admin"))
    onedev.add_argument(
        "--onedev-password-file",
        type=Path,
        default=None,
    )


def _add_forge_parsers(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    forge = subparsers.add_parser("forge")
    forge_commands = forge.add_subparsers(dest="forge_command", required=True)
    forge_audit = forge_commands.add_parser("audit")
    forge_audit.add_argument("--provider", action="append", dest="providers")
    forge_audit.add_argument("--max-items", type=int, default=1000)
    forge_recommend = forge_commands.add_parser("recommend")
    forge_recommend.add_argument("--require", action="append", dest="required_features")
    forge_recommend.add_argument("--visibility", choices=["public", "private", "internal"], default="")
    forge_recommend.add_argument("--prefer-self-managed", action="store_true")


def _add_dsl_parsers(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    dsl = subparsers.add_parser("dsl", help="execute one fenced GBNF-constrained request")
    dsl_source = dsl.add_mutually_exclusive_group(required=True)
    dsl_source.add_argument("--file", type=Path)
    dsl_source.add_argument("--expression")
    subparsers.add_parser("grammar", help="print the canonical request grammar")


def _add_serve_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    serve = subparsers.add_parser("serve", help="serve the loopback-only CQRS REST API")
    serve.add_argument("--root", type=Path, default=Path.home() / "github")
    serve.add_argument("--bind", default="127.0.0.1")


def _add_fleet_parsers(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    fleet = subparsers.add_parser("fleet", help="fleet-wide multi-repo maintenance commands")
    fleet_commands = fleet.add_subparsers(dest="fleet_command", required=True)
    fleet_reconcile = fleet_commands.add_parser(
        "reconcile-worktrees", help="prune stale worktrees and reconcile merged or unpushed tickets across fleet"
    )
    fleet_reconcile.add_argument("--root", type=Path, default=Path.home() / "github")
    fleet_reconcile.add_argument("--organization", action="append", dest="organizations")
    fleet_reconcile.add_argument("--repository", action="append", dest="repositories")
    fleet_reconcile.add_argument("--exclude-repository", action="append", dest="excluded_repositories")
    fleet_reconcile.add_argument("--dry-run", action="store_true", help="report planned actions without executing")
    fleet_reconcile.add_argument("--publish", action="store_true", help="push finished ticket branches and create PRs")

    fleet_publish = fleet_commands.add_parser(
        "publish-tickets", help="push finished ticket branches and create PRs across fleet"
    )
    fleet_publish.add_argument("--root", type=Path, default=Path.home() / "github")
    fleet_publish.add_argument("--organization", action="append", dest="organizations")
    fleet_publish.add_argument("--repository", action="append", dest="repositories")
    fleet_publish.add_argument("--exclude-repository", action="append", dest="excluded_repositories")
    fleet_publish.add_argument("--dry-run", action="store_true", help="report planned actions without executing")

    fleet_radar = fleet_commands.add_parser(
        "ticket-radar", help="compute multi-axis ticket backlog radar across fleet and organizations"
    )
    fleet_radar.add_argument("--root", type=Path, default=Path.home() / "github")
    fleet_radar.add_argument("--organization", action="append", dest="organizations")
    fleet_radar.add_argument("--repository", action="append", dest="repositories")
    fleet_radar.add_argument(
        "--format", choices=("json", "markdown", "svg"), default="json", help="projection output format"
    )
    fleet_radar.add_argument("--output-dir", type=Path, default=None, help="write radar.json, radar.md, radar.svg, radar.png")
    fleet_radar.add_argument("--willman-db", type=Path, default=None, help="optional path to .willman.sqlite3")
    fleet_radar.add_argument("--summary-only", action="store_true", help="omit per-repository array from JSON output")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="diagit",
        description=(
            "Read-only Git repository, worktree, branch, and remote-topology auditor "
            "(live executor and service liveness belongs to monag)"
        ),
    )
    parser.add_argument("--state-dir", type=Path, default=default_state_dir())
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command")
    _add_audit_parser(subparsers)
    _add_watch_parser(subparsers)
    _add_worktrees_parser(subparsers)
    _add_ask_parser(subparsers)
    _add_query_parsers(subparsers)
    _add_uri_parsers(subparsers)
    _add_diagnostics_parsers(subparsers)
    _add_remote_parsers(subparsers)
    _add_plan_parsers(subparsers)
    _add_apply_parser(subparsers)
    _add_onedev_parser(subparsers)
    _add_forge_parsers(subparsers)
    _add_dsl_parsers(subparsers)
    _add_serve_parser(subparsers)
    _add_fleet_parsers(subparsers)

    subparsers.add_parser("shell", help="open an interactive Diagit DSL shell")
    return parser


def _coerce_budget_seconds(raw: float | str | None) -> float | None:
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("budget_seconds must be a finite positive number") from exc


def _dispatch_audit(args: argparse.Namespace, service: AuditService) -> tuple[bool, dict[str, Any] | list[dict[str, Any]] | None]:
    if args.command == "audit":
        audit_result: dict[str, Any]
        try:
            budget_seconds = _coerce_budget_seconds(getattr(args, "budget_seconds", None))
        except ValueError as exc:
            audit_result = {
                "status": "failed",
                "incomplete": False,
                "code": "invalid_budget",
                "message": str(exc),
            }
        else:
            resume_cursor = getattr(args, "resume", None)
            cancel_event = threading.Event()
            previous_handlers: dict[signal.Signals, Any] = {}
            if threading.current_thread() is threading.main_thread():
                def _handle_cancel(_signum: int, _frame: Any) -> None:
                    cancel_event.set()

                for sig in (signal.SIGINT, signal.SIGTERM):
                    try:
                        previous_handlers[sig] = signal.getsignal(sig)
                        signal.signal(sig, _handle_cancel)
                    except (OSError, ValueError):
                        pass

            last_progress_at = 0.0

            def _emit_progress(completed: int, total: int, repo_id: str) -> None:
                nonlocal last_progress_at
                now = time.monotonic()
                if last_progress_at == 0.0 or (now - last_progress_at) >= 1.0:
                    last_progress_at = now
                    print(
                        f"diagit: audit progress {completed}/{total} ({repo_id})",
                        file=sys.stderr,
                        flush=True,
                    )

            try:
                effective_workers = resolve_cli_workers(
                    args.workers,
                    load_ceiling=getattr(args, "load_ceiling", None),
                )
                audit_result = service.execute(
                    AuditFleet(
                        root=args.root,
                        workers=effective_workers,
                        organizations=tuple(args.organizations or ()),
                        repositories=tuple(args.repositories or ()),
                        excluded_repositories=tuple(args.excluded_repositories or ()),
                        check_registries=args.check_registries,
                        layout=args.layout,
                        inventories=tuple(args.inventories or ()),
                        org_aliases=tuple(getattr(args, "org_aliases", None) or ()),
                    ),
                    progress=_emit_progress
                    if (budget_seconds is not None or resume_cursor is not None)
                    else None,
                    budget_seconds=budget_seconds,
                    resume=resume_cursor,
                    cancel_event=cancel_event,
                )
            except ValueError as exc:
                msg = str(exc)
                if "budget_seconds" in msg:
                    code = "invalid_budget"
                elif "org_alias" in msg:
                    code = "invalid_org_alias"
                else:
                    code = "invalid_argument"
                audit_result = {
                    "status": "failed",
                    "incomplete": False,
                    "code": code,
                    "message": msg,
                }
            finally:
                for sig, handler in previous_handlers.items():
                    try:
                        signal.signal(sig, handler)
                    except (OSError, ValueError):
                        pass

        run_id_val = audit_result.get("run_id")
        has_run_id = isinstance(run_id_val, str) and bool(run_id_val)
        if getattr(args, "findings", False) or getattr(args, "severity", None) is not None:
            if has_run_id:
                findings_data, findings_total, findings_truncated = service.run_findings(
                    str(run_id_val),
                    code=None,
                    severity=args.severity,
                    limit=1000,
                    offset=0,
                )
            else:
                findings_data, findings_total, findings_truncated = [], 0, False
            audit_result["findings"] = findings_data
            audit_result["findings_total"] = findings_total
            audit_result["findings_returned"] = len(findings_data)
            audit_result["findings_truncated"] = findings_truncated
            audit_result["findings_next_offset"] = len(findings_data) if findings_truncated else None
            if findings_truncated:
                print(
                    f"diagit: showing {len(findings_data)} of {findings_total} findings"
                    " (--limit up to 1000, --offset to page, --code/--severity to filter)",
                    file=sys.stderr,
                )
        if getattr(args, "fail_on_error", False):
            if has_run_id:
                err_rows, _, _ = service.run_findings(
                    str(run_id_val),
                    code=None,
                    severity="SEVERITY_ERROR",
                    limit=1,
                    offset=0,
                )
                audit_result["_has_severity_error"] = bool(err_rows)
            else:
                audit_result["_has_severity_error"] = False
        return True, audit_result
    return False, None


def _dispatch_query(args: argparse.Namespace, service: AuditService) -> tuple[bool, dict[str, Any] | list[dict[str, Any]] | None]:
    if args.command == "query":
        query: FleetSummary | RepositoryReport | Findings | WorktreeReport | WindowComparison
        if args.query == "summary":
            query = FleetSummary()
        elif args.query == "repo":
            query = RepositoryReport(args.repository_id)
        elif args.query == "worktrees":
            query = WorktreeReport(
                repository_id=args.repository,
                dirty_only=args.dirty_only,
                limit=args.limit,
                offset=args.offset,
                present=args.present,
            )
        elif args.query == "window":
            query = WindowComparison(
                since=args.since,
                until=args.until,
                repositories=tuple(args.repositories or ()),
                root=args.root,
            )
        else:
            query = Findings(args.code, args.severity, args.limit, args.offset)
        result = service.query(query)
        _warn_if_truncated(service, query, result)
        return True, result
    return False, None


def _dispatch_priority(args: argparse.Namespace, service: AuditService) -> tuple[bool, dict[str, Any] | list[dict[str, Any]] | None]:
    if args.command == "priority":
        document = json.loads(args.document.read_text(encoding="utf-8"))
        if not isinstance(document, dict):
            raise ValueError("priority document must be a JSON object")
        return True, build_priority_readings(document, service)
    return False, None


def _dispatch(
    service: AuditService, args: argparse.Namespace
) -> dict[str, Any] | list[dict[str, Any]] | None:
    found, value_2 = _dispatch_audit(args, service)
    if found:
        return value_2
    if args.command == "worktrees":
        try:
            effective_workers = resolve_cli_workers(
                args.workers,
                load_ceiling=getattr(args, "load_ceiling", None),
            )
        except ValueError as exc:
            return {
                "status": "failed",
                "incomplete": False,
                "code": "invalid_argument",
                "message": str(exc),
            }
        summary = service.execute(
            ObserveWorktrees(
                root=args.root,
                workers=effective_workers,
                repositories=tuple(args.repositories or ()),
                excluded_repositories=tuple(args.excluded_repositories or ()),
                layout=args.layout,
            )
        )
        if (getattr(args, "details", False) or getattr(args, "dirty_only", False)) and isinstance(summary, dict):
            summary["details"] = _collect_worktree_details(
                args.root,
                layout=args.layout,
                repositories=tuple(args.repositories or ()),
                excluded_repositories=tuple(args.excluded_repositories or ()),
                dirty_only=bool(getattr(args, "dirty_only", False)),
            )
        return summary
    if args.command == "rebuild":
        return service.execute(RebuildProjection())
    found, value_2 = _dispatch_query(args, service)
    if found:
        return value_2
    found, value_2 = _dispatch_priority(args, service)
    if found:
        return value_2
    process = parse_process_uri(args.process_uri)
    if isinstance(process, (AuditFleet, RebuildProjection, ObserveWorktrees)):
        return service.execute(process)
    if isinstance(process, (FleetSummary, RepositoryReport, Findings, WorktreeReport)):
        return service.query(process)
    raise ValueError("URI does not identify a local audit process")


def _warn_if_truncated(
    service: AuditService,
    query: FleetSummary | RepositoryReport | Findings | WorktreeReport | WindowComparison,
    result: object,
) -> None:
    """Say so when the answer is a window rather than the whole set.

    `query findings` caps at 100 rows by default and the JSON gives no hint,
    so a truncated answer reads exactly like a complete one.
    """
    if not isinstance(query, Findings) or not isinstance(result, list):
        return
    if len(result) < query.limit:
        return
    total = service.projection.findings_total(query.code, query.severity)
    shown = query.offset + len(result)
    if total > shown:
        print(
            f"diagit: showing {len(result)} of {total} findings"
            f" (--limit up to 1000, --offset to page, --code/--severity to filter)",
            file=sys.stderr,
        )


def _control_dispatch(
    service: ControlService, args: argparse.Namespace
) -> dict[str, Any] | list[dict[str, Any]]:
    if args.command == "remote":
        if args.remote_command == "audit":
            return service.audit_organization(args.organization, args.inventory)
        if args.remote_command == "summary":
            return service.organization_summary(args.organization)
        return service.organization_findings(
            args.organization,
            code=args.code,
            severity=args.severity,
            limit=args.limit,
            offset=args.offset,
        )
    if args.command == "plan":
        if args.plan_command == "governance":
            return service.generate_governance_plan(
                args.organization,
                args.output,
                archive_unmerged=args.archive_unmerged,
                rename_default_to_main=args.rename_default_to_main,
            )
        if args.plan_command == "restore":
            return service.generate_restore_plan(
                args.repository, args.branch, args.tag, args.expected_head, args.output
            )
        if args.plan_command == "repairs":
            return service.generate_repair_plans_from_findings(
                args.organization, args.output_dir, codes=args.codes
            )
        if args.plan_command == "worktrees":
            return service.generate_worktree_plans(
                args.output_dir,
                organizations=args.organizations,
                repositories=args.repositories,
                advisory=args.advisory,
            )
        if args.plan_command == "fleet-repairs":
            return service.generate_local_repair_plans_from_findings(
                args.output_dir,
                codes=args.codes,
                organizations=args.organizations,
                repositories=args.repositories,
                excluded_repositories=args.excluded_repositories,
            )
        instruction = args.instruction_file.read_text(encoding="utf-8")
        return service.generate_repair_plan(args.repository, args.task_id, instruction, args.output)
    if args.command == "apply":
        return service.apply_plan(args.plan, args.authority_file)
    if args.command == "onedev":
        try:
            return service.audit_onedev() if args.action == "status" else service.monitor_onedev()
        except OneDevControlError as exc:
            pw_path = getattr(getattr(service, "onedev", None), "password_file", None)
            return {
                "status": "unconfigured",
                "error_code": "ONEDEV_CONTROL_UNAVAILABLE",
                "message": str(exc),
                "password_file": str(pw_path) if pw_path is not None else None,
            }
    process = parse_process_uri(args.process_uri)
    if isinstance(process, AuditOrganization):
        return service.audit_organization(process.organization)
    if isinstance(process, OrganizationSummary):
        return service.organization_summary(process.organization)
    if isinstance(process, OrganizationFindings):
        return service.organization_findings(
            process.organization,
            code=process.code,
            severity=process.severity,
            limit=process.limit,
            offset=process.offset,
        )
    raise ValueError("URI does not identify a remote control process")


def _main_no_command(args: argparse.Namespace) -> tuple[bool, int | None]:
    if args.command is None:
        audit = AuditService(args.state_dir)
        operator_onedev = OneDevControlClient(
            os.environ.get("ONEDEV_AGENT_URL", "http://127.0.0.1:6612"),
            os.environ.get("ONEDEV_AGENT_USER", "onedev-admin"),
            resolve_onedev_password_file(None),
        )
        control = ControlService(args.state_dir, _github_provider(), operator_onedev)
        try:
            return True, OperatorService(
                detect_scope(Path.cwd()),
                args.state_dir,
                audit,
                control,
                workers=resolve_cli_workers(min(32, (os.cpu_count() or 4) * 2)),
            ).run()
        finally:
            control.close()
            audit.close()
    return False, None


def _main_ask(args: argparse.Namespace) -> tuple[bool, int | None]:
    if args.command == "ask":
        from diagit.ask_read import run as ask_read

        return True, ask_read(
            args.prompt,
            args.state_dir,
            preview_only=args.preview,
            explain=args.explain,
            as_json=args.json,
            no_fallback=args.no_fallback,
        )
    return False, None


def _main_watch(args: argparse.Namespace) -> tuple[bool, int | None]:
    if args.command == "watch":
        audit_service = AuditService(args.state_dir)
        control_service = ControlService(args.state_dir, _github_provider())
        try:
            try:
                effective_workers = resolve_cli_workers(
                    args.workers,
                    load_ceiling=getattr(args, "load_ceiling", None),
                )
            except ValueError as exc:
                print(
                    json.dumps(
                        {
                            "status": "failed",
                            "incomplete": False,
                            "code": "invalid_argument",
                            "message": str(exc),
                        },
                        indent=2,
                        sort_keys=True,
                    )
                )
                return True, 1
            watch_result = WatchService(audit_service, control_service).run(
                WatchRequest(
                    source=args.source,
                    output_dir=args.output_dir,
                    root=args.root,
                    layout=args.layout,
                    workers=effective_workers,
                    organizations=tuple(args.organizations or ()),
                    repositories=tuple(args.repositories or ()),
                    excluded_repositories=tuple(args.excluded_repositories or ()),
                    codes=tuple(args.codes or ()),
                    check_registries=args.check_registries,
                    interval_seconds=args.interval_seconds,
                    max_cycles=args.max_cycles,
                    inventories=tuple(args.inventories or ()),
                    org_aliases=tuple(getattr(args, "org_aliases", None) or ()),
                )
            )
        finally:
            control_service.close()
            audit_service.close()
        print(json.dumps(watch_result, indent=2, sort_keys=True))
        return True, 0
    return False, None


def _main_fleet(args: argparse.Namespace) -> tuple[bool, int | None]:
    if args.command == "fleet":
        if args.fleet_command == "ticket-radar":
            import base64

            from diagit.infrastructure.ticket_radar import (
                build_fleet_ticket_radar,
                render_radar_markdown,
                render_radar_png_base64,
                render_radar_svg,
            )

            report = build_fleet_ticket_radar(
                args.root,
                organizations=tuple(args.organizations or ()),
                repositories=tuple(args.repositories or ()),
                willman_db=args.willman_db,
            )
            if args.output_dir is not None:
                args.output_dir.mkdir(parents=True, exist_ok=True)
                (args.output_dir / "radar.json").write_text(
                    json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
                )
                (args.output_dir / "radar.md").write_text(
                    render_radar_markdown(report), encoding="utf-8"
                )
                (args.output_dir / "radar.svg").write_text(
                    render_radar_svg(report), encoding="utf-8"
                )
                (args.output_dir / "radar.png").write_bytes(
                    base64.b64decode(render_radar_png_base64(report))
                )
            if getattr(args, "summary_only", False):
                report = {k: v for k, v in report.items() if k != "repositories"}
            if args.format == "markdown":
                print(render_radar_markdown(report), end="")
            elif args.format == "svg":
                print(render_radar_svg(report))
            else:
                print(json.dumps(report, indent=2, sort_keys=True))
            return True, 0

        from diagit.infrastructure.fleet_reconciler import FleetReconciler

        publish = getattr(args, "publish", False) or args.fleet_command == "publish-tickets"
        reconciler = FleetReconciler(args.root, dry_run=args.dry_run, publish=publish)
        results = reconciler.reconcile_fleet(
            organizations=tuple(args.organizations or ()),
            repositories=tuple(args.repositories or ()),
            excluded_repositories=tuple(args.excluded_repositories or ()),
        )
        print(json.dumps(reconciler.to_dict(results), indent=2, sort_keys=True))
        return True, 0
    return False, None


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    found_2, value_3 = _main_no_command(args)
    if found_2:
        assert value_3 is not None
        return value_3
    found_2, value_3 = _main_ask(args)
    if found_2:
        assert value_3 is not None
        return value_3
    if args.command == "grammar":
        print(grammar_text(), end="")
        return 0
    if args.command == "serve":
        serve_api(args.state_dir, args.root, args.bind, args.port)
        return 0
    if args.command == "shell":
        return run_shell(args.state_dir)
    found_2, value_3 = _main_watch(args)
    if found_2:
        assert value_3 is not None
        return value_3
    result: dict[str, Any] | list[dict[str, Any]] | None
    if args.command == "dsl":
        source = (
            args.file.read_text(encoding="utf-8")
            if args.file is not None
            else str(args.expression)
        )
        audit_service = AuditService(args.state_dir)
        try:
            result = dispatch_dsl(audit_service, parse_dsl(source))
        finally:
            audit_service.close()
        if result is None:
            print(json.dumps({"status": "not_found"}, sort_keys=True))
            return 4
        print(json.dumps(result, indent=2, sort_keys=True))
        return 1 if isinstance(result, dict) and result.get("status") == "failed" else 0
    if args.command == "diagnostics":
        if args.diagnostic_command == "list":
            result = diagnostics_catalog()
        elif args.diagnostic_command == "boundary":
            result = responsibility_boundary()
        else:
            result = diagnostic(args.code).as_dict()
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    forge_uri = args.command == "uri" and args.process_uri.startswith("diagit://forge/")
    if args.command == "forge" or forge_uri:
        forge_service = ForgeTwinService(args.state_dir)
        try:
            if forge_uri:
                process = parse_process_uri(args.process_uri)
            elif args.forge_command == "audit":
                process = AuditForgeAccounts(tuple(args.providers or ("github", "gitlab", "gitea", "bitbucket")), args.max_items)
            else:
                process = RecommendForgeProvider(tuple(args.required_features or ()), args.visibility, args.prefer_self_managed)
            if isinstance(process, AuditForgeAccounts):
                result = forge_service.execute(process)
            elif isinstance(process, RecommendForgeProvider):
                result = forge_service.query(process)
            else:
                raise TypeError("URI does not identify a forge twin process")
        finally:
            forge_service.close()
        print(json.dumps(result, indent=2, sort_keys=True))
        return 1 if isinstance(result, dict) and result.get("status") == "failed" else 0
    found_2, value_3 = _main_fleet(args)
    if found_2:
        assert value_3 is not None
        return value_3
    remote_uri = args.command == "uri" and args.process_uri.startswith("diagit://github/")
    if args.command in {"remote", "plan", "apply", "onedev"} or remote_uri:
        onedev = None
        if args.command in {"apply", "onedev"}:
            onedev = OneDevControlClient(
                args.onedev_url,
                args.onedev_user,
                resolve_onedev_password_file(getattr(args, "onedev_password_file", None)),
            )
        control = ControlService(args.state_dir, _github_provider(), onedev)
        try:
            result = _control_dispatch(control, args)
        finally:
            control.close()
    else:
        audit_service = AuditService(
            args.state_dir,
            read_only=args.command == "query" and getattr(args, "query", None) == "window",
        )
        try:
            result = _dispatch(audit_service, args)
        finally:
            audit_service.close()
    if result is None:
        print(json.dumps({"status": "not_found"}, sort_keys=True))
        return 4
    has_severity_error = False
    if isinstance(result, dict) and "_has_severity_error" in result:
        has_severity_error = bool(result.pop("_has_severity_error"))
    print(json.dumps(result, indent=2, sort_keys=True))
    if getattr(args, "fail_on_error", False):
        if has_severity_error:
            return 1
        findings_check = result.get("findings") if isinstance(result, dict) else None
        if findings_check is not None and any(
            isinstance(f, dict) and f.get("severity") == "SEVERITY_ERROR" for f in findings_check
        ):
            return 1
    if isinstance(result, dict) and (
        result.get("status") in {"failed", "incomplete", "cancelled", "unconfigured"}
        or bool(result.get("incomplete"))
    ):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
