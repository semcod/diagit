"""Opt-in bridge emitting Diagit audit findings into a local uritime-urtlog store.

Activated strictly when ``URTLOG_STATE_DIR`` (or an explicit ``state_dir``) is
provided and ``urtlog`` is importable. Zero mandatory dependencies; all bridge
failures degrade silently so Diagit audit execution is never blocked.
"""

from __future__ import annotations

import dataclasses
import hashlib
import importlib
import json
import os
import re
import subprocess
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

FINDING_SCHEMA = "subactor.diagnostic-finding/v1"
FINDING_TTL = timedelta(hours=1)
_FINDING_SEVERITY = {"warning": "normal", "error": "high", "critical": "critical"}
# Version conflicts share one vocabulary with semcod/monag, so both monitors give one fingerprint.
_SHARED_RESOURCE = {"python_uv_lock_version_drift": ("lock-file", "pin-drift")}
_KEY = re.compile(r"[a-z][a-z0-9_.-]{0,99}")
_REPO = re.compile(r"[a-z0-9][a-z0-9_.-]{0,99}/[a-z0-9][a-z0-9_.-]{0,99}")


def resolve_state_dir(explicit: Path | str | None = None) -> Path | None:
    """Return configured urtlog state directory, or None when opt-in is inactive."""
    raw = str(explicit).strip() if explicit is not None else os.environ.get("URTLOG_STATE_DIR", "").strip()
    if not raw:
        return None
    return Path(raw).expanduser().resolve()


def _normalize_severity(raw: object) -> str:
    text = str(raw or "info").strip().lower()
    if text.startswith("severity_"):
        text = text.removeprefix("severity_")
    return text or "info"


def normalize_finding_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """Convert a Diagit finding dict into the canonical dict expected by adapt_diagit_findings."""
    repo = str(row.get("repository") or row.get("repository_id") or row.get("repo") or "fleet/all")
    code = str(row.get("code") or row.get("diagnostic_id") or "finding")
    severity = _normalize_severity(row.get("severity"))
    finding_id = row.get("id") or row.get("fingerprint") or None
    normalized: dict[str, Any] = {
        "repository": repo,
        "code": code,
        "severity": severity,
        "message": str(row.get("message") or row.get("summary") or f"{code} ({severity})"),
    }
    if finding_id:
        normalized["id"] = str(finding_id)
    if row.get("observed_at"):
        normalized["observed_at"] = str(row["observed_at"])
    return normalized


def build_report_from_snapshots(
    snapshots: Iterable[Any],
    *,
    observed_at: str | None = None,
) -> dict[str, Any]:
    """Extract a normalized findings report from protobuf RepositorySnapshot objects."""
    findings: list[dict[str, Any]] = []
    for snapshot in snapshots:
        repo_id = str(getattr(snapshot, "repository_id", "") or "fleet/all")
        for item in getattr(snapshot, "findings", ()) or ():
            raw_sev = getattr(item, "severity", 0)
            sev_name = str(raw_sev)
            if isinstance(raw_sev, int):
                try:
                    from diagit.v1 import audit_pb2

                    sev_name = audit_pb2.Severity.Name(raw_sev)
                except (ImportError, ValueError):
                    sev_name = str(raw_sev)
            findings.append(
                normalize_finding_row(
                    {
                        "repository_id": repo_id,
                        "code": getattr(item, "code", "finding"),
                        "severity": sev_name,
                        "message": getattr(item, "message", ""),
                        "fingerprint": getattr(item, "fingerprint", ""),
                        "diagnostic_id": getattr(item, "diagnostic_id", ""),
                    }
                )
            )
    return {
        "observed_at": observed_at or datetime.now(UTC).isoformat(),
        "findings": findings,
    }


def record_diagit_findings(
    report: Mapping[str, Any],
    *,
    state_dir: Path | str | None = None,
    sensitivity: str = "internal",
    _audit_targets: Mapping[str, tuple[Path, str]] | None = None,
) -> int:
    """Persist normalized Diagit findings into urtlog when opt-in is active; returns recorded count."""
    target_dir = resolve_state_dir(state_dir)
    if target_dir is None:
        return 0
    raw_items = report.get("findings") or report.get("items") or report.get("issues") or ()
    normalized_items = [normalize_finding_row(item) for item in raw_items if isinstance(item, Mapping)]
    if not normalized_items:
        return 0
    try:
        adapters_mod = importlib.import_module("urtlog.adapters")
        sdk_mod = importlib.import_module("urtlog.sdk")
    except (ImportError, OSError, AttributeError, RuntimeError):
        return 0
    payload: dict[str, Any] = {
        "observed_at": str(
            report.get("observed_at")
            or report.get("generated_at")
            or datetime.now(UTC).isoformat()
        ),
        "findings": normalized_items,
    }
    try:
        records = adapters_mod.adapt_diagit_findings(payload, sensitivity=sensitivity)
        if not records:
            return 0
        client = sdk_mod.UrtClient(state_dir=target_dir, source="diagit", repository="semcod/diagit")
        try:
            verified: dict[str, bool] = {}
            recorded = 0
            for record in records:
                if _audit_targets is not None:
                    repo = record.repository or ""
                    if repo not in verified:
                        target = _audit_targets.get(repo)
                        verified[repo] = target is not None and _snapshot_matches(*target)
                    if not verified[repo]:
                        continue
                    finding = diagnostic_finding(record, _audit_targets[repo][1])
                    if finding is not None:
                        record = dataclasses.replace(record, metadata={**record.metadata, "diagnostic_finding": finding})
                client.store.append(record)
                recorded += 1
            return recorded
        finally:
            client.close()
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError, KeyError):
        return 0


def _ni(*values: object) -> str:
    # Observability canonical(): equal to JSON.stringify for these values.
    encoded = json.dumps(list(values), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "ni:///sha-256;" + hashlib.sha256(encoded.encode()).hexdigest()


def _stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def diagnostic_finding(record: Any, head: str) -> dict[str, Any] | None:
    """Shared D03 incident record for a finding verified on the current head, or None.

    Owner and environment come from URTLOG_INCIDENT_OWNER and
    URTLOG_INCIDENT_ENVIRONMENT. Informational findings get no record.
    Identity follows subactor/observability incident-evidence.mjs.
    """
    owner = os.environ.get("URTLOG_INCIDENT_OWNER", "")
    environment = os.environ.get("URTLOG_INCIDENT_ENVIRONMENT", "")
    metadata = getattr(record, "metadata", None)
    if not isinstance(metadata, Mapping):
        return None
    code = str(metadata.get("code", ""))
    impact = _FINDING_SEVERITY.get(str(metadata.get("severity", "")))
    repository = getattr(record, "repository", None) or ""
    if not (impact and _KEY.fullmatch(owner) and _KEY.fullmatch(environment)
            and _REPO.fullmatch(repository) and re.fullmatch(r"[a-z][a-z0-9_]{0,99}", code) and head):
        return None
    resource, cause = _SHARED_RESOURCE.get(code, ("repository", code.replace("_", "-")))
    observed = datetime.fromtimestamp(record.urt.at_us / 1_000_000, UTC)
    return {
        "schema": FINDING_SCHEMA, "producer": "diagit", "repository": repository,
        "owner": owner, "environment": environment, "resource": resource, "cause": cause,
        "impact": impact, "next_action": "inspect-" + resource,
        "observed_at": _stamp(observed), "valid_until": _stamp(observed + FINDING_TTL),
        "occurrence": _ni(record.event_id), "evidence": _ni(repository, head, code), "trace": _ni(repository, head),
        "expected": _ni(resource, "no-finding"), "observed": _ni(resource, cause),
    }


def _snapshot_matches(path: Path, head: str) -> bool:
    if not path.is_absolute() or not head:
        return False
    try:
        if path.resolve() != path:
            return False
        current = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--show-toplevel", "HEAD"],
            capture_output=True, text=True, timeout=3, check=False,
        )
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        return False
    return current.returncode == 0 and current.stdout.splitlines() == [str(path), head]


def record_diagit_snapshots(
    snapshots: Iterable[Any],
    *,
    observed_at: str | None = None,
    state_dir: Path | str | None = None,
    sensitivity: str = "internal",
) -> int:
    """Convenience helper converting protobuf snapshots and recording them into urtlog."""
    if resolve_state_dir(state_dir) is None:
        return 0
    selected = [snapshot for snapshot in snapshots if snapshot.findings]
    audit_targets: dict[str, tuple[Path, str]] = {}
    ambiguous: set[str] = set()
    for snapshot in selected:
        target = (Path(snapshot.path), snapshot.head_sha)
        if audit_targets.setdefault(snapshot.repository_id, target) != target:
            ambiguous.add(snapshot.repository_id)
    for repo in ambiguous:
        del audit_targets[repo]
    report = build_report_from_snapshots(selected, observed_at=observed_at)
    return record_diagit_findings(
        report, state_dir=state_dir, sensitivity=sensitivity, _audit_targets=audit_targets,
    )
