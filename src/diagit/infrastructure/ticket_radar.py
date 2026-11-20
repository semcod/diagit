"""Fleet and repository ticket backlog radar model and visual projections."""

from __future__ import annotations

import base64
import binascii
import contextlib
import html
import importlib
import json
import math
import re
import sqlite3
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from diagit.infrastructure.lease_state import count_leases

SCHEMA = "wellmanifest.ticket-backlog-radar/v1"
RADAR_AXES = ("closed", "queued", "in_progress", "open", "unblocked", "worktree_hygiene")
AXIS_LABELS = {
    "closed": "Closed",
    "queued": "Queued",
    "in_progress": "Active",
    "open": "Open",
    "unblocked": "Unblocked",
    "worktree_hygiene": "WT-Ready",
}
BLOCKER_KEYS = (
    "governed_primary_checkout",
    "requires_human_input",
    "requires_operator_pipeline",
    "requires_architectural_split",
    "execution_state_blocked",
)
CLOSED_STATUSES = {"done", "closed", "completed", "merged", "cancelled", "resolved"}
ACTIVE_STATUSES = {"in_progress", "active", "running", "review", "validating"}
BLOCKED_STATUSES = {"blocked", "failed", "error", "stalled"}
TICKET_DIR_RE = re.compile(r"^ticket-\d{3,}$")
STATUS_LINE_RE = re.compile(r"^\s*-\s*\*\*Status\*\*:\s*([A-Za-z_]+)", re.MULTILINE)
OWNER_LINE_RE = re.compile(r"^\s*-\s*\*\*Owner\*\*:\s*([^\n]+)", re.MULTILINE)


@dataclass
class TicketCounts:
    total: int = 0
    open: int = 0
    queued: int = 0
    in_progress: int = 0
    blocked: int = 0
    closed: int = 0
    active_worktrees: int = 0
    active_leases: int = 0
    stale_leases: int = 0
    blockers: dict[str, int] = field(default_factory=lambda: {k: 0 for k in BLOCKER_KEYS})

    def add(self, other: TicketCounts) -> None:
        self.total += other.total
        self.open += other.open
        self.queued += other.queued
        self.in_progress += other.in_progress
        self.blocked += other.blocked
        self.closed += other.closed
        self.active_worktrees += other.active_worktrees
        self.active_leases += other.active_leases
        self.stale_leases += other.stale_leases
        for key in BLOCKER_KEYS:
            self.blockers[key] = self.blockers.get(key, 0) + other.blockers.get(key, 0)

    @property
    def unfinished(self) -> int:
        return self.open + self.in_progress

    def radar_axes(self) -> dict[str, dict[str, int | float]]:
        total = max(1, self.total)
        unfinished = max(1, self.unfinished)
        active_cap = max(1, self.queued + self.in_progress + self.active_worktrees)
        gov_blk = self.blockers.get("governed_primary_checkout", 0)
        ratios = {
            "closed": self.closed / total if self.total else 1.0,
            "queued": self.queued / unfinished if self.unfinished else 0.0,
            "in_progress": min(1.0, (self.in_progress + self.active_worktrees) / active_cap)
            if (self.in_progress + self.active_worktrees) > 0
            else 0.0,
            "open": self.open / total if self.total else 0.0,
            "unblocked": (self.queued + self.in_progress) / unfinished if self.unfinished else 1.0,
            "worktree_hygiene": max(0.0, 1.0 - (gov_blk / unfinished)) if self.unfinished else 1.0,
        }
        raw_counts = {
            "closed": self.closed,
            "queued": self.queued,
            "in_progress": self.in_progress + self.active_worktrees,
            "open": self.open,
            "unblocked": self.queued + self.in_progress,
            "worktree_hygiene": max(0, self.unfinished - gov_blk),
        }
        axes: dict[str, dict[str, int | float]] = {}
        for axis in RADAR_AXES:
            ratio = max(0.0, min(1.0, float(ratios[axis])))
            axes[axis] = {
                "count": int(raw_counts[axis]),
                "ratio": round(ratio, 4),
                "percent": round(ratio * 100, 1),
                "level": max(1, min(5, math.ceil(ratio * 5))) if ratio > 0 else 1,
            }
        return axes

    def to_dict(self) -> dict[str, Any]:
        axes = self.radar_axes()
        health_score = round(
            float(axes["closed"]["percent"]) * 0.30
            + float(axes["queued"]["percent"]) * 0.25
            + float(axes["unblocked"]["percent"]) * 0.25
            + float(axes["worktree_hygiene"]["percent"]) * 0.20,
            1,
        )
        return {
            "total": self.total,
            "unfinished": self.unfinished,
            "open": self.open,
            "queued": self.queued,
            "in_progress": self.in_progress,
            "blocked": self.blocked,
            "closed": self.closed,
            "active_worktrees": self.active_worktrees,
            "active_leases": self.active_leases,
            "stale_leases": self.stale_leases,
            "blockers": dict(self.blockers),
            "axes": axes,
            "health_score": health_score,
        }


SPLIT_TITLE_PREFIXES: tuple[str, ...] = (
    "split large module:",
    "split god module:",
    "split oversized ",
    "repair vallm validation findings",
    "pytest collection timed out",
    "fix package import path for pytest",
    "address code smell: shotgun surgery",
    "address code smell: god function:",
    "reduce cyclomatic complexity:",
    "self-repair:",
    "verify and merge pending dependency prs",
    "code2llm refactor:",
)


def _has_valid_git_head(repo_path: Path) -> bool:
    git_dir = repo_path / ".git"
    if git_dir.is_file():
        with contextlib.suppress(OSError):
            raw = git_dir.read_text(encoding="utf-8").strip()
            if raw.startswith("gitdir:"):
                git_dir = (repo_path / raw.split(":", 1)[1].strip()).resolve()
    if not git_dir.is_dir():
        return False
    head_file = git_dir / "HEAD"
    if not head_file.is_file():
        return True
    with contextlib.suppress(OSError):
        head_raw = head_file.read_text(encoding="utf-8").strip()
        if head_raw.startswith("ref:"):
            ref_name = head_raw.split(":", 1)[1].strip()
            if not ref_name:
                return False
            if (git_dir / ref_name).is_file():
                return True
            packed = git_dir / "packed-refs"
            return bool(packed.is_file() and ref_name in packed.read_text(encoding="utf-8", errors="ignore"))
    return True


def _is_architectural_split_ticket(ticket: dict[str, Any], labels: set[str], title_low: str) -> bool:
    complexity = str(ticket.get("complexity") or "").strip().upper()
    if (
        complexity in {"XL", "XXL"}
        or bool(ticket.get("split_recommended"))
        or bool(labels & {"requires_architectural_split", "large-module", "god-module", "auto-health", "planning-only"})
        or title_low.startswith(SPLIT_TITLE_PREFIXES)
    ):
        return True
    if ("duplication" in labels and "duplicate class groups" in title_low) or "test-broken-code/" in title_low:
        return True
    return bool(
        re.match(
            r"^(?:refactor\s+\S+\s+to\s+resolve\s+(?:high\s+cyclomatic\s+complexity|code\s+duplication\s+hotspot|god-module\s+hotspot)|remove\s+\d+\s+duplicated\s+classes)",
            title_low,
        )
    )


def _classify_open_blocker(
    ticket: dict[str, Any],
    *,
    is_governed_primary: bool,
    worktree_names: set[str],
    raw_status: str,
    has_valid_git: bool = True,
    closed_ids: set[str] | None = None,
) -> str | None:
    exec_obj = ticket.get("execution")
    exec_state = (
        str(exec_obj.get("state") or "").strip().lower()
        if isinstance(exec_obj, dict)
        else str(ticket.get("execution_state") or "").strip().lower()
    )
    if raw_status in BLOCKED_STATUSES or exec_state not in {"", "ready", "pending", "queued"}:
        return "execution_state_blocked"
    if isinstance(ticket.get("children"), list) and len(ticket["children"]) > 0:
        return "requires_operator_pipeline"
    exec_raw = ticket.get("executor")
    executor = (
        str(exec_raw.get("kind") or exec_raw.get("type") or "").strip().lower()
        if isinstance(exec_raw, dict)
        else str(exec_raw or "").strip().lower()
    )
    exec_mode = str(exec_raw.get("mode") or "").strip().lower() if isinstance(exec_raw, dict) else ""
    owner = str(ticket.get("owner") or "").strip().lower()
    labels = {str(x).strip().lower() for x in (ticket.get("labels") or ticket.get("tags") or ()) if x}
    title_low = str(ticket.get("name") or ticket.get("title") or "").strip().lower()
    src_obj = ticket.get("source")
    src_tool = str(src_obj.get("tool") if isinstance(src_obj, dict) else (src_obj or "")).strip().lower()
    if (
        executor in {"human", "manual", "user"}
        or exec_mode == "interactive"
        or "unresolved:human" in owner
        or bool(labels & {"requires_human_input", "human-only", "autonomy-frontier", "actor:human"})
        or any(lbl.startswith(("waiting:", "needs-human")) for lbl in labels)
    ):
        return "requires_human_input"
    if (
        executor in {"operator", "pipeline", "ci", "github-actions"}
        or bool(labels & {"requires_operator_pipeline", "operator-pipeline", "auto-pipeline"})
        or {"bootstrap", "gates"} <= labels
        or title_low.startswith("[operator]")
        or src_tool == "koru-operator-pipeline"
        or (
            not (isinstance(exec_obj, dict) and exec_obj.get("queue"))
            and (src_tool == "wup" or "auto-diag" in labels or title_low.startswith("[auto-diag]"))
        )
    ):
        return "requires_operator_pipeline"
    if _is_architectural_split_ticket(ticket, labels, title_low):
        return "requires_architectural_split"
    if not has_valid_git:
        return "execution_state_blocked"
    if is_governed_primary:
        tid = str(ticket.get("id") or "").strip().lower()
        if not any(tid and tid in wt_name.lower() for wt_name in worktree_names):
            return "governed_primary_checkout"
    if not executor or executor not in {"llm", "koru", "subactor", "agent", "auto", "shell", "api"}:
        return "requires_human_input"
    if (
        isinstance(exec_raw, dict)
        and exec_mode
        and exec_mode not in {"automatic", "autonomous", "noninteractive"}
    ):
        return "requires_human_input"
    if closed_ids is not None:
        for dep_field in ("blocked_by", "depends_on"):
            deps = ticket.get(dep_field)
            if isinstance(deps, list):
                for dep in deps:
                    if isinstance(dep, str) and dep.strip() and dep.strip() not in closed_ids:
                        return "execution_state_blocked"
    return None


def _parse_minimal_yaml_tickets(text: str) -> list[dict[str, Any]]:
    tickets: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- id:"):
            if current:
                tickets.append(current)
            current = {"id": stripped.split(":", 1)[1].strip().strip("'\"")}
        elif current is not None and ":" in stripped and not stripped.startswith("-"):
            k, v = stripped.split(":", 1)
            val = v.strip().strip("'\"")
            if k.strip() in {"id", "title", "name", "status", "executor", "owner", "complexity"} and val:
                current[k.strip()] = val
    if current:
        tickets.append(current)
    return tickets


def _load_yaml_tickets(yaml_path: Path) -> list[dict[str, Any]]:
    try:
        text = yaml_path.read_text(encoding="utf-8")
    except OSError:
        return []
    payload: Any = None
    with contextlib.suppress(ImportError, ValueError, Exception):
        yaml_mod: Any = importlib.import_module("yaml")
        payload = yaml_mod.safe_load(text)
    if payload is None:
        return _parse_minimal_yaml_tickets(text)
    if isinstance(payload, dict):
        raw_sprint = payload.get("sprint")
        sprint: dict[str, Any] = raw_sprint if isinstance(raw_sprint, dict) else payload
        items = sprint.get("tickets") or payload.get("tickets") or payload.get("tasks") or payload.get("items")
        if isinstance(items, dict):
            return [
                {**val, "id": str(val.get("id") or key)}
                for key, val in items.items()
                if isinstance(val, dict)
            ]
        if isinstance(items, list):
            return [item for item in items if isinstance(item, dict)]
        if "id" in payload and "status" in payload:
            return [payload]
    elif isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    return []


def inspect_repository_ticket_radar(repo_path: Path) -> dict[str, Any]:
    counts = TicketCounts()
    is_governed = (repo_path / ".governance" / "manifest.json").is_file() or (
        (repo_path / "project" / "new-ticket.sh").is_file() and (repo_path / ".governance").is_dir()
    )
    has_valid_git = _has_valid_git_head(repo_path)
    wt_dir = repo_path / ".worktrees"
    worktree_names: set[str] = set()
    if wt_dir.is_dir():
        with contextlib.suppress(OSError):
            worktree_names = {c.name for c in wt_dir.iterdir() if c.is_dir() and not c.name.startswith(".")}
    counts.active_worktrees = len(worktree_names)

    leases_dir = repo_path / ".subactor" / "leases"
    if leases_dir.is_dir():
        with contextlib.suppress(OSError):
            counts.active_leases, counts.stale_leases = count_leases(leases_dir)

    seen_ids: set[str] = set()
    closed_ids: set[str] = set()
    sprints_dir = repo_path / ".planfile" / "sprints"
    if sprints_dir.is_dir():
        yaml_files = sorted(
            sprints_dir.glob("*.yaml"),
            key=lambda p: (0 if p.name in {"current.yaml", "backlog.yaml"} else 1, p.name),
        )
        loaded_batches: list[tuple[bool, list[dict[str, Any]]]] = []
        for ypath in yaml_files:
            is_history = ypath.name not in {"current.yaml", "backlog.yaml"}
            batch = _load_yaml_tickets(ypath)
            loaded_batches.append((is_history, batch))
            for t in batch:
                tid = str(t.get("id") or t.get("title") or "").strip()
                raw_status = str(t.get("status") or ("done" if is_history else "open")).strip().lower()
                exec_obj = t.get("execution")
                exec_done = isinstance(exec_obj, dict) and str(exec_obj.get("state") or "").strip().lower() == "done"
                if tid and (raw_status in CLOSED_STATUSES or exec_done):
                    closed_ids.add(tid)

        for is_history, batch in loaded_batches:
            for t in batch:
                tid = str(t.get("id") or t.get("title") or "").strip()
                if tid:
                    if tid in seen_ids:
                        continue
                    seen_ids.add(tid)
                raw_status = str(t.get("status") or ("done" if is_history else "open")).strip().lower()
                counts.total += 1
                if is_history or raw_status in CLOSED_STATUSES or (tid and tid in closed_ids):
                    counts.closed += 1
                elif raw_status in ACTIVE_STATUSES:
                    counts.in_progress += 1
                else:
                    counts.open += 1
                    blocker = _classify_open_blocker(
                        t,
                        is_governed_primary=is_governed,
                        worktree_names=worktree_names,
                        raw_status=raw_status,
                        has_valid_git=has_valid_git,
                        closed_ids=closed_ids,
                    )
                    if blocker is not None:
                        counts.blocked += 1
                        counts.blockers[blocker] = counts.blockers.get(blocker, 0) + 1
                    else:
                        counts.queued += 1

    merged_governed: set[str] = set()
    receipts_file = repo_path / ".git" / "new-project" / "terminal-receipts.json"
    if receipts_file.is_file():
        with contextlib.suppress(OSError, ValueError, TypeError, KeyError):
            rdata = json.loads(receipts_file.read_text(encoding="utf-8"))
            merged_governed = {
                str(r["ticket"]).strip() for r in rdata.get("receipts", []) if isinstance(r, dict) and r.get("ticket")
            }

    project_dir = repo_path / "project"
    if project_dir.is_dir():
        with contextlib.suppress(OSError):
            for entry in sorted(project_dir.iterdir(), key=lambda p: p.name):
                if not (entry.is_dir() and TICKET_DIR_RE.match(entry.name)) or entry.name in seen_ids:
                    continue
                tid = entry.name
                seen_ids.add(tid)
                counts.total += 1
                if tid in merged_governed:
                    counts.closed += 1
                    continue
                readme = entry / "README.md"
                status_val, owner_val = "DONE", ""
                if readme.is_file():
                    with contextlib.suppress(OSError):
                        text = readme.read_text(encoding="utf-8", errors="replace")
                        if m_st := STATUS_LINE_RE.search(text):
                            status_val = m_st.group(1).strip().upper()
                        if m_ow := OWNER_LINE_RE.search(text):
                            owner_val = m_ow.group(1).strip()
                has_wt = any(tid in wt.lower() for wt in worktree_names)
                if status_val in {"DONE", "CANCELLED", "MERGED", "CLOSED"}:
                    counts.closed += 1
                elif has_wt:
                    counts.in_progress += 1
                elif status_val == "IN_PROGRESS":
                    if "unresolved:human" in owner_val.lower():
                        counts.open += 1
                        counts.blocked += 1
                        counts.blockers["requires_human_input"] += 1
                    else:
                        counts.closed += 1
                elif status_val == "BLOCKED":
                    counts.open += 1
                    counts.blocked += 1
                    counts.blockers["execution_state_blocked"] += 1
                else:
                    counts.open += 1
                    if "unresolved:human" in owner_val.lower():
                        counts.blocked += 1
                        counts.blockers["requires_human_input"] += 1
                    elif is_governed and not has_wt:
                        counts.blocked += 1
                        counts.blockers["governed_primary_checkout"] += 1
                    else:
                        counts.queued += 1

    org = repo_path.parent.name
    return {
        "repository": f"{org}/{repo_path.name}",
        "organization": org,
        "path": str(repo_path),
        "governed": is_governed,
        **counts.to_dict(),
    }


def _read_willman_queue(db_path: Path | None) -> dict[str, int] | None:
    if db_path is None or not db_path.is_file():
        return None
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
        try:
            rows = conn.execute("SELECT status, COUNT(*) FROM tasks GROUP BY status").fetchall()
        finally:
            conn.close()
        summary = {"done": 0, "active": 0, "pending": 0, "failed": 0, "total": 0}
        for st, cnt in rows:
            key = str(st or "").lower()
            if key in {"running", "active", "in_progress"}:
                summary["active"] += int(cnt)
            elif key in {"pending", "queued", "open"}:
                summary["pending"] += int(cnt)
            elif key in {"done", "completed", "success"}:
                summary["done"] += int(cnt)
            elif key in {"failed", "error"}:
                summary["failed"] += int(cnt)
            summary["total"] += int(cnt)
        return summary
    except (OSError, sqlite3.Error, ValueError):
        return None


def build_fleet_ticket_radar(
    root: Path,
    *,
    organizations: tuple[str, ...] | list[str] | None = (),
    repositories: tuple[str, ...] | list[str] | None = (),
    willman_db: Path | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    org_filter = {o.strip().rstrip("/*") for o in (organizations or ()) if o and o.strip()}
    repo_filter = {r.strip() for r in (repositories or ()) if r and r.strip()}
    candidate_repos: list[Path] = []
    if (root / ".git").exists() and not org_filter:
        candidate_repos.append(root)
    else:
        for org_dir in sorted(root.iterdir(), key=lambda p: p.name):
            if not org_dir.is_dir() or org_dir.name.startswith(".") or org_dir.is_symlink():
                continue
            child_repos: list[Path] = []
            with contextlib.suppress(OSError):
                for repo_dir in sorted(org_dir.iterdir(), key=lambda p: p.name):
                    if not repo_dir.is_dir() or repo_dir.name.startswith(".") or repo_dir.is_symlink():
                        continue
                    if (
                        (repo_dir / ".git").exists()
                        or (repo_dir / ".planfile").exists()
                        or (repo_dir / "project" / "new-ticket.sh").is_file()
                        or (repo_dir / ".governance" / "manifest.json").is_file()
                    ):
                        child_repos.append(repo_dir)
            if child_repos:
                if org_filter and org_dir.name not in org_filter:
                    continue
                for repo_dir in child_repos:
                    rel_id = f"{org_dir.name}/{repo_dir.name}"
                    if repo_filter and rel_id not in repo_filter and repo_dir.name not in repo_filter:
                        continue
                    candidate_repos.append(repo_dir)
                continue
            if (org_dir / ".git").exists() or (org_dir / ".planfile").exists() or (org_dir / "project").is_dir():
                if org_filter and root.name not in org_filter and org_dir.name not in org_filter:
                    continue
                rel_id = f"{root.name}/{org_dir.name}"
                if repo_filter and rel_id not in repo_filter and org_dir.name not in repo_filter:
                    continue
                candidate_repos.append(org_dir)

    fleet_counts = TicketCounts()
    org_buckets: dict[str, TicketCounts] = {}
    repo_reports: list[dict[str, Any]] = []
    for repo_dir in candidate_repos:
        rep = inspect_repository_ticket_radar(repo_dir)
        rc = TicketCounts(
            total=int(rep.get("total", 0)),
            open=int(rep.get("open", 0)),
            queued=int(rep.get("queued", 0)),
            in_progress=int(rep.get("in_progress", 0)),
            blocked=int(rep.get("blocked", 0)),
            closed=int(rep.get("closed", 0)),
            active_worktrees=int(rep.get("active_worktrees", 0)),
            active_leases=int(rep.get("active_leases", 0)),
            stale_leases=int(rep.get("stale_leases", 0)),
            blockers={k: int((rep.get("blockers") or {}).get(k, 0)) for k in BLOCKER_KEYS},
        )
        if rc.total == 0 and rc.active_worktrees == 0 and rc.active_leases == 0 and rc.stale_leases == 0:
            continue
        fleet_counts.add(rc)
        org_buckets.setdefault(rep["organization"], TicketCounts()).add(rc)
        repo_reports.append(rep)

    default_wdb = willman_db or (root / "paxlet-com" / "willman" / ".willman.sqlite3")
    return {
        "schema": SCHEMA,
        "root": str(root),
        "repositories_with_tickets": len(repo_reports),
        "fleet": fleet_counts.to_dict(),
        "organizations": {org: b.to_dict() for org, b in sorted(org_buckets.items())},
        "willman_queue": _read_willman_queue(default_wdb),
        "repositories": repo_reports,
    }


def _pt_float(center: int, angle: float, r: float) -> tuple[float, float]:
    return (center + math.cos(angle) * r, center + math.sin(angle) * r)


def render_radar_svg(report: dict[str, Any]) -> str:
    size, center, radius = 320, 160, 105
    angles = [-math.pi / 2 + i * 2 * math.pi / len(RADAR_AXES) for i in range(len(RADAR_AXES))]
    rings = [
        f'<polygon points="{" ".join(f"{_pt_float(center, a, radius * lvl / 5)[0]:.1f},{_pt_float(center, a, radius * lvl / 5)[1]:.1f}" for a in angles)}" fill="none" stroke="#cbd5e1" stroke-width="1"/>'
        for lvl in range(1, 6)
    ]
    spokes = "".join(
        f'<line x1="{center}" y1="{center}" x2="{_pt_float(center, a, radius)[0]:.1f}" y2="{_pt_float(center, a, radius)[1]:.1f}" stroke="#94a3b8" stroke-width="1"/>'
        for a in angles
    )
    fleet = report.get("fleet", {})
    axes_data = fleet.get("axes", {})
    poly_pts = " ".join(
        f"{_pt_float(center, a, max(0.06, float(axes_data.get(ax, {}).get('ratio', 0.0))) * radius)[0]:.1f},{_pt_float(center, a, max(0.06, float(axes_data.get(ax, {}).get('ratio', 0.0))) * radius)[1]:.1f}"
        for ax, a in zip(RADAR_AXES, angles)
    )
    labels = []
    for ax, a in zip(RADAR_AXES, angles):
        lx, ly = _pt_float(center, a, radius + 24)
        info = axes_data.get(ax, {})
        lbl = html.escape(f"{AXIS_LABELS[ax]} ({info.get('count', 0)} | {info.get('percent', 0.0)}%)")
        labels.append(
            f'<text x="{lx:.1f}" y="{ly:.1f}" text-anchor="middle" dominant-baseline="middle" font-family="sans-serif" font-size="9" font-weight="600" fill="#1e293b">{lbl}</text>'
        )
    footer = html.escape(
        f"Total: {fleet.get('total', 0)} | Open: {fleet.get('open', 0)} | Queued: {fleet.get('queued', 0)} | Active: {fleet.get('in_progress', 0)} | Blocked: {fleet.get('blocked', 0)} | Closed: {fleet.get('closed', 0)}"
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 {size} {size}" role="img">'
        "<title>Fleet Ticket Backlog Radar</title>"
        f'<rect width="{size}" height="{size}" rx="14" fill="#f8fafc"/>'
        f"<g>{''.join(rings)}{spokes}</g>"
        f'<polygon points="{poly_pts}" fill="#0ea5e9" fill-opacity="0.35" stroke="#0284c7" stroke-width="2.5"/>'
        f'<circle cx="{center}" cy="{center}" r="3" fill="#0284c7"/>'
        f"<g>{''.join(labels)}</g>"
        f'<text x="{center}" y="{size - 12}" text-anchor="middle" font-family="sans-serif" font-size="8.5" fill="#0f172a">{footer}</text>'
        "</svg>"
    )


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", binascii.crc32(kind + data) & 0xFFFFFFFF)


def render_radar_png_base64(report: dict[str, Any]) -> str:
    size, center, radius = 128, 64, 44
    n_axes = len(RADAR_AXES)
    angles = [-math.pi / 2 + i * 2 * math.pi / n_axes for i in range(n_axes)]
    pixels = bytearray((248, 250, 252, 255) * (size * size))

    def draw_line(p1: tuple[int, int], p2: tuple[int, int], c: tuple[int, int, int, int]) -> None:
        x1, y1, x2, y2 = p1[0], p1[1], p2[0], p2[1]
        dx, dy = abs(x2 - x1), -abs(y2 - y1)
        sx, sy = (1 if x1 < x2 else -1), (1 if y1 < y2 else -1)
        err = dx + dy
        while True:
            if 0 <= x1 < size and 0 <= y1 < size:
                idx = (y1 * size + x1) * 4
                pixels[idx : idx + 4] = bytes(c)
            if (x1, y1) == (x2, y2):
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x1 += sx
            if e2 <= dx:
                err += dx
                y1 += sy

    for level in range(1, 6):
        ring = [(round(center + math.cos(a) * radius * level / 5), round(center + math.sin(a) * radius * level / 5)) for a in angles]
        for i, p in enumerate(ring):
            draw_line(p, ring[(i + 1) % n_axes], (203, 213, 225, 255))
    for a in angles:
        draw_line((center, center), (round(center + math.cos(a) * radius), round(center + math.sin(a) * radius)), (148, 163, 184, 255))
    axes_data = report.get("fleet", {}).get("axes", {})
    poly = [
        (
            round(center + math.cos(a) * max(0.08, float(axes_data.get(ax, {}).get("ratio", 0.0))) * radius),
            round(center + math.sin(a) * max(0.08, float(axes_data.get(ax, {}).get("ratio", 0.0))) * radius),
        )
        for ax, a in zip(RADAR_AXES, angles)
    ]
    for i, p in enumerate(poly):
        draw_line(p, poly[(i + 1) % n_axes], (2, 132, 199, 255))
    rows = b"".join(b"\x00" + pixels[y * size * 4 : (y + 1) * size * 4] for y in range(size))
    png = b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)) + _png_chunk(b"IDAT", zlib.compress(rows, 9)) + _png_chunk(b"IEND", b"")
    return base64.b64encode(png).decode("ascii")


def render_radar_markdown(report: dict[str, Any]) -> str:
    fleet, orgs = report.get("fleet", {}), report.get("organizations", {})
    lines = [
        "# Fleet Ticket Backlog Radar (`wellmanifest.ticket-backlog-radar/v1`)",
        "",
        "## 1. Zbiorcza tabela stanów ticketów wg organizacji",
        "",
        "| Organizacja | Total | Open | W kolejce (`queued`) | W trakcie (`in_progress`) | Zablokowane (`blocked`) | Zamknięte (`closed`) | Aktywne Worktrees | Health Score |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for org_name, odata in sorted(orgs.items()):
        lines.append(
            f"| `{org_name}/*` | {odata['total']} | {odata['open']} | **{odata['queued']}** | {odata['in_progress']} | {odata['blocked']} | {odata['closed']} | {odata['active_worktrees']} | {odata['health_score']}% |"
        )
    lines.append(
        f"| **RAZEM (Fleet)** | **{fleet.get('total', 0)}** | **{fleet.get('open', 0)}** | **{fleet.get('queued', 0)}** | **{fleet.get('in_progress', 0)}** | **{fleet.get('blocked', 0)}** | **{fleet.get('closed', 0)}** | **{fleet.get('active_worktrees', 0)}** | **{fleet.get('health_score', 0.0)}%** |"
    )
    lines.extend(["", "## 2. Osie modelu radarowego (Fleet 6-Axis Radar)", "", "| Oś radaru | Liczba | Wskaźnik (%) | Poziom (1..5) | Profil |", "| :--- | ---: | ---: | :---: | :--- |"])
    axes = fleet.get("axes", {})
    for ax in RADAR_AXES:
        info = axes.get(ax, {})
        lvl = int(info.get("level", 1))
        lines.append(f"| **{AXIS_LABELS[ax]}** (`{ax}`) | {info.get('count', 0)} | {info.get('percent', 0.0)}% | `{lvl}/5` | `{'█' * lvl + '░' * (5 - lvl)}` |")
    blockers = fleet.get("blockers", {})
    lines.extend(["", "## 3. Rozkład przyczyn blokad (`blocked`)", "", "| Kategoria blokady | Liczba ticketów |", "| :--- | ---: |"])
    for bkey in BLOCKER_KEYS:
        lines.append(f"| `{bkey}` | {blockers.get(bkey, 0)} |")
    return "\n".join(lines) + "\n"
