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
# The daily audit timer runs once per day; a record has to survive until the
# next audit plus a margin for a delayed or restarted timer.
DEFAULT_AUDIT_PERIOD = timedelta(days=1)
DEFAULT_VALIDITY_MARGIN = timedelta(hours=1)
_FINDING_SEVERITY = {"warning": "normal", "error": "high", "critical": "critical"}
# Explicit incident decision: shared-stash state is bookkeeping that needs a
# human decision, not an incident. Every other warning/error/critical code may
# become an incident. Informational codes stay non-incidents by severity.
INCIDENT_EXCLUDED_CODES = frozenset({"STASHED_CHANGES"})
# Version conflicts share one vocabulary with semcod/monag, so both monitors give one fingerprint.
_SHARED_RESOURCE = {"python_uv_lock_version_drift": ("lock-file", "pin-drift")}
_KEY = re.compile(r"[a-z][a-z0-9_.-]{0,99}")
_REPO = re.compile(r"[a-z0-9][a-z0-9_.-]{0,99}/[a-z0-9][a-z0-9_.-]{0,99}")
_IDENTITY = ("schema", "owner", "repository", "environment", "resource", "cause", "expected", "observed")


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


def diagnostic_record_validity(
    audit_period: timedelta | None = None,
    *,
    margin: timedelta | None = None,
) -> timedelta:
    """Return the record validity for one audit: the audit period plus a margin."""
    period = DEFAULT_AUDIT_PERIOD if audit_period is None else audit_period
    leader = DEFAULT_VALIDITY_MARGIN if margin is None else margin
    if period <= timedelta(0) or leader < timedelta(0):
        raise ValueError("record validity needs a positive audit period and a non-negative margin")
    return period + leader


def _resolve_validity(validity: timedelta | None, audit_period: timedelta | None) -> timedelta:
    if validity is None:
        return diagnostic_record_validity(audit_period)
    if validity <= timedelta(0):
        raise ValueError("record validity must be positive")
    return validity


def _observed_at(report: Mapping[str, Any]) -> datetime:
    raw = report.get("observed_at") or report.get("generated_at")
    if raw:
        try:
            return datetime.fromisoformat(str(raw)).astimezone(UTC)
        except ValueError:
            pass
    return datetime.now(UTC)


def incident_code_eligible(code: object, severity: object = "warning") -> bool:
    """Whether a finding code may become an incident under the explicit policy."""
    normalized = str(code or "").strip().upper()
    return normalized not in INCIDENT_EXCLUDED_CODES and _normalize_severity(severity) in _FINDING_SEVERITY


def _identity_key(finding: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(str(finding.get(key, "")) for key in _IDENTITY)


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
    validity: timedelta | None = None,
    audit_period: timedelta | None = None,
    _audit_targets: Mapping[str, tuple[Path, str]] | None = None,
) -> int:
    """Persist normalized Diagit findings into urtlog when opt-in is active; returns recorded count.

    ``validity`` is supplied by the caller, normally the audit period plus a
    margin; ``audit_period`` derives it when the caller only knows the schedule.
    A finding absent from a verified audit is retracted, so a repaired finding
    stops being current immediately instead of lingering until its validity ends.
    """
    target_dir = resolve_state_dir(state_dir)
    if target_dir is None:
        return 0
    window = _resolve_validity(validity, audit_period)
    observed = _observed_at(report)
    raw_items = report.get("findings") or report.get("items") or report.get("issues") or ()
    normalized_items = [normalize_finding_row(item) for item in raw_items if isinstance(item, Mapping)]
    try:
        adapters_mod = importlib.import_module("urtlog.adapters")
        sdk_mod = importlib.import_module("urtlog.sdk")
    except (ImportError, OSError, AttributeError, RuntimeError):
        return 0
    payload: dict[str, Any] = {"observed_at": _stamp(observed), "findings": normalized_items}
    try:
        records = (
            adapters_mod.adapt_diagit_findings(payload, sensitivity=sensitivity)
            if normalized_items
            else []
        )
        client = sdk_mod.UrtClient(state_dir=target_dir, source="diagit", repository="semcod/diagit")
        try:
            verified: dict[str, bool] = {}
            current: set[tuple[str, ...]] = set()
            recorded = 0
            for record in records:
                if _audit_targets is not None:
                    repo = record.repository or ""
                    if not _target_is_current(repo, _audit_targets, verified):
                        continue
                    finding = diagnostic_finding(record, _audit_targets[repo][1], validity=window)
                    if finding is not None:
                        current.add(_identity_key(finding))
                        record = dataclasses.replace(
                            record, metadata={**record.metadata, "diagnostic_finding": finding}
                        )
                client.store.append(record)
                recorded += 1
            if _audit_targets is not None:
                recorded += _retract_absent_findings(
                    client, _audit_targets, verified, current, observed, window
                )
            return recorded
        finally:
            client.close()
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError, KeyError):
        return 0


def _target_is_current(
    repository: str,
    audit_targets: Mapping[str, tuple[Path, str]],
    verified: dict[str, bool],
) -> bool:
    if repository not in verified:
        target = audit_targets.get(repository)
        verified[repository] = target is not None and _snapshot_matches(*target)
    return verified[repository]


_HISTORY_LIMIT = 10_000


def _newest_diagnostic_findings(
    client: Any,
) -> dict[tuple[str, ...], tuple[str, Mapping[str, Any], bool]]:
    """Return the newest diagit diagnostic record per incident identity."""
    newest: dict[tuple[str, ...], tuple[str, Mapping[str, Any], bool]] = {}
    try:
        rows = client.store.conn.execute(
            "SELECT event_id, record_json FROM events "
            "WHERE source = 'diagit' AND kind = 'log' "
            "ORDER BY at_us DESC, seq DESC LIMIT ?",
            (_HISTORY_LIMIT,),
        ).fetchall()
        for event_id, raw in rows:
            try:
                metadata = json.loads(raw).get("metadata") or {}
            except (TypeError, ValueError):
                continue
            finding = metadata.get("diagnostic_finding")
            if not isinstance(finding, dict):
                continue
            try:
                key = _identity_key(finding)
            except (AttributeError, TypeError):
                continue
            newest.setdefault(
                key,
                (str(event_id), finding, bool(metadata.get("resolved_cause"))),
            )
    except (AttributeError, TypeError, OSError, ValueError, KeyError):
        return {}
    return newest


def _retraction_record(
    record: Any,
    finding: Mapping[str, Any],
    observed: datetime,
    validity: timedelta,
) -> Any:
    refreshed = dict(finding)
    refreshed["observed_at"] = _stamp(observed)
    refreshed["valid_until"] = _stamp(observed + validity)
    refreshed["occurrence"] = _ni(record.event_id, refreshed["observed_at"])
    metadata = {
        **getattr(record, "metadata", {}),
        "diagnostic_finding": refreshed,
        "resolved_cause": str(finding.get("cause") or "absent-next-audit"),
    }
    return dataclasses.replace(
        record,
        event_id=f"dgt-resolved-{record.event_id}-{int(observed.timestamp() * 1_000_000)}",
        urt=dataclasses.replace(record.urt, at_us=int(observed.timestamp() * 1_000_000)),
        status="succeeded",
        summary=f"resolved: {refreshed.get('code', 'finding')} absent from the next audit",
        metadata=metadata,
    )


def _retract_absent_findings(
    client: Any,
    audit_targets: Mapping[str, tuple[Path, str]],
    verified: dict[str, bool],
    current: set[tuple[str, ...]],
    observed: datetime,
    validity: timedelta,
) -> int:
    """Append one recovery record for every current finding the audit no longer reports."""
    retracted = 0
    for key, (event_id, finding, resolved) in _newest_diagnostic_findings(client).items():
        if resolved or key in current:
            continue
        repository = str(finding.get("repository") or "")
        if not _target_is_current(repository, audit_targets, verified):
            continue
        record = client.store.get_record(event_id)
        if record is None:
            continue
        if client.store.append(_retraction_record(record, finding, observed, validity)):
            retracted += 1
    return retracted


def _ni(*values: object) -> str:
    # Observability canonical(): equal to JSON.stringify for these values.
    encoded = json.dumps(list(values), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "ni:///sha-256;" + hashlib.sha256(encoded.encode()).hexdigest()


def _stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def diagnostic_finding(
    record: Any,
    head: str,
    *,
    validity: timedelta | None = None,
) -> dict[str, Any] | None:
    """Shared D03 incident record for a finding verified on the current head, or None.

    Owner and environment come from URTLOG_INCIDENT_OWNER and
    URTLOG_INCIDENT_ENVIRONMENT. ``validity`` is the caller's audit period plus
    margin. Informational and explicitly excluded codes get no record.
    Identity follows subactor/observability incident-evidence.mjs.
    """
    owner = os.environ.get("URTLOG_INCIDENT_OWNER", "")
    environment = os.environ.get("URTLOG_INCIDENT_ENVIRONMENT", "")
    metadata = getattr(record, "metadata", None)
    if not isinstance(metadata, Mapping):
        return None
    code = str(metadata.get("code", ""))
    severity = str(metadata.get("severity", ""))
    impact = _FINDING_SEVERITY.get(severity)
    repository = getattr(record, "repository", None) or ""
    if not (impact and incident_code_eligible(code, severity) and _KEY.fullmatch(owner)
            and _KEY.fullmatch(environment) and _REPO.fullmatch(repository)
            and re.fullmatch(r"[a-z][a-z0-9_]{0,99}", code) and head):
        return None
    resource, cause = _SHARED_RESOURCE.get(code, ("repository", code.replace("_", "-")))
    observed = datetime.fromtimestamp(record.urt.at_us / 1_000_000, UTC)
    window = _resolve_validity(validity, None)
    return {
        "schema": FINDING_SCHEMA, "producer": "diagit", "repository": repository,
        "owner": owner, "environment": environment, "resource": resource, "cause": cause,
        "impact": impact, "next_action": "inspect-" + resource,
        "observed_at": _stamp(observed), "valid_until": _stamp(observed + window),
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
    validity: timedelta | None = None,
    audit_period: timedelta | None = None,
) -> int:
    """Convenience helper converting protobuf snapshots and recording them into urtlog."""
    if resolve_state_dir(state_dir) is None:
        return 0
    audited = list(snapshots)
    selected = [snapshot for snapshot in audited if getattr(snapshot, "findings", None)]
    audit_targets: dict[str, tuple[Path, str]] = {}
    ambiguous: set[str] = set()
    for snapshot in audited:
        repository_id = str(getattr(snapshot, "repository_id", "") or "")
        target = (
            Path(str(getattr(snapshot, "path", "") or "")),
            str(getattr(snapshot, "head_sha", "") or ""),
        )
        if audit_targets.setdefault(repository_id, target) != target:
            ambiguous.add(repository_id)
    for repo in ambiguous:
        del audit_targets[repo]
    report = build_report_from_snapshots(selected, observed_at=observed_at)
    return record_diagit_findings(
        report,
        state_dir=state_dir,
        sensitivity=sensitivity,
        validity=validity,
        audit_period=audit_period,
        _audit_targets=audit_targets,
    )
