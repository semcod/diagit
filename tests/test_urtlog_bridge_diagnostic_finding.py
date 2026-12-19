"""Verified Diagit findings carry the shared D03 incident record (PLF-057 / ticket-132)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

from diagit.domain import finding
from diagit.urtlog_bridge import (
    INCIDENT_EXCLUDED_CODES,
    incident_code_eligible,
    record_diagit_snapshots,
)
from diagit.v1 import audit_pb2

# urtlog is optional: CI without it skips these tests (and mypy sees no import).
UrtLogStore = pytest.importorskip("urtlog.store").UrtLogStore

SCOPE = {"URTLOG_INCIDENT_OWNER": "semcod", "URTLOG_INCIDENT_ENVIRONMENT": "workstation"}
_IDENTITY = ("schema", "owner", "repository", "environment", "resource", "cause", "expected", "observed")
# The version-conflict vocabulary semcod/monag uses for the same lock-file drift.
PIN_DRIFT = {
    "resource": "lock-file", "cause": "pin-drift",
    "expected": "ni:///sha-256;" + hashlib.sha256(b'["lock-file","no-finding"]').hexdigest(),
    "observed": "ni:///sha-256;" + hashlib.sha256(b'["lock-file","pin-drift"]').hexdigest(),
}


def fingerprint(record: dict[str, Any]) -> str:
    """diagnosticFindingIdentity().fingerprint from subactor/observability incident-evidence.mjs."""
    values = [record[k] for k in ("schema", "owner", "repository", "environment",
                                  "resource", "cause", "expected", "observed")]
    return hashlib.sha256(json.dumps(values, separators=(",", ":")).encode()).hexdigest()


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, str]:
    root = tmp_path.resolve() / "demo"
    root.mkdir()
    git = ["git", "-C", str(root)]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "-c", "user.name=T", "-c", "user.email=t@example.invalid",
                    "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    return root, subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()


def _micros(value: str) -> int:
    return int(datetime.fromisoformat(value).timestamp() * 1_000_000)


def recorded(
    tmp_path: Path,
    root: Path,
    head: str,
    codes: list[str],
    env: dict[str, str],
    *,
    observed_at: str | None = None,
    validity: timedelta | None = None,
    audit_period: timedelta | None = None,
) -> list[dict[str, Any]]:
    snapshot = audit_pb2.RepositorySnapshot(repository_id="semcod/demo", path=str(root), head_sha=head)
    snapshot.findings.extend(finding(code) for code in codes)
    state = tmp_path / "urtlog"
    with mock.patch.dict(os.environ, env):
        for key in SCOPE:
            if key not in env:
                os.environ.pop(key, None)
        count = record_diagit_snapshots(
            [snapshot],
            state_dir=state,
            observed_at=observed_at,
            validity=validity,
            audit_period=audit_period,
        )
    if not count:
        return []
    with UrtLogStore(state) as store:
        rows = store.conn.execute("SELECT event_id FROM events WHERE source='diagit' ORDER BY seq").fetchall()
        return [store.get_record(row[0]).metadata for row in rows]


def current_findings(state: Path, at: datetime) -> list[dict[str, Any]]:
    """Mirror the Heyasa reader: newest record per identity, unresolved and in its validity window."""
    now_us = int(at.timestamp() * 1_000_000)
    newest: dict[tuple[str, ...], tuple[bool, dict[str, Any]]] = {}
    with UrtLogStore(state) as store:
        rows = store.conn.execute(
            "SELECT event_id FROM events WHERE source='diagit' ORDER BY at_us DESC, seq DESC"
        ).fetchall()
        for row in rows:
            record = store.get_record(row[0])
            metadata = dict(record.metadata or {}) if record is not None else {}
            finding_record = metadata.get("diagnostic_finding")
            if not isinstance(finding_record, dict):
                continue
            key = tuple(str(finding_record[field]) for field in _IDENTITY)
            if key in newest:
                continue
            in_window = _micros(finding_record["observed_at"]) <= now_us < _micros(finding_record["valid_until"])
            newest[key] = (not bool(metadata.get("resolved_cause")) and in_window, finding_record)
    return [value for current, value in newest.values() if current]


def test_current_head_findings_carry_one_d03_record_each(tmp_path: Path, repo: tuple[Path, str]) -> None:
    root, head = repo
    metas = recorded(tmp_path, root, head, ["PROBE_FAILED", "PYTHON_UV_LOCK_VERSION_DRIFT"], SCOPE)
    by_code: dict[str, dict[str, Any]] = {m["code"]: m["diagnostic_finding"] for m in metas}
    probe, drift = by_code["probe_failed"], by_code["python_uv_lock_version_drift"]
    assert (probe["producer"], probe["repository"], probe["resource"], probe["cause"], probe["impact"]) == (
        "diagit", "semcod/demo", "repository", "probe-failed", "critical")
    assert {k: drift[k] for k in PIN_DRIFT} == PIN_DRIFT
    assert probe["valid_until"] > probe["observed_at"]


def test_monag_and_diagit_report_one_fingerprint_for_a_lock_file_drift(tmp_path: Path, repo: tuple[Path, str]) -> None:
    root, head = repo
    drift = recorded(tmp_path, root, head, ["PYTHON_UV_LOCK_VERSION_DRIFT"], SCOPE)[0]["diagnostic_finding"]
    monag = {**drift, "producer": "monag", "occurrence": "ni:///sha-256;" + "0" * 64}
    assert fingerprint(monag) == fingerprint(drift)


def test_informational_findings_and_unconfigured_hosts_get_no_record(tmp_path: Path, repo: tuple[Path, str]) -> None:
    root, head = repo
    info = recorded(tmp_path, root, head, ["PR_GREEN_MERGEABLE"], SCOPE)
    assert info and all("diagnostic_finding" not in m for m in info)
    plain = recorded(tmp_path / "b", root, head, ["PROBE_FAILED"], {})
    assert plain and all("diagnostic_finding" not in m for m in plain)


def test_report_about_an_old_commit_records_nothing(tmp_path: Path, repo: tuple[Path, str]) -> None:
    root, _head = repo
    assert recorded(tmp_path, root, "0" * 40, ["PROBE_FAILED"], SCOPE) == []


def _stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_daily_audit_validity_is_the_audit_period_plus_margin(tmp_path: Path, repo: tuple[Path, str]) -> None:
    root, head = repo
    audit = datetime(2026, 12, 18, 23, 17, tzinfo=UTC)
    meta = recorded(
        tmp_path, root, head, ["PROBE_FAILED"], SCOPE,
        observed_at=_stamp(audit), audit_period=timedelta(days=1),
    )[0]["diagnostic_finding"]
    observed = datetime.fromisoformat(meta["observed_at"])
    until = datetime.fromisoformat(meta["valid_until"])
    assert until - observed == timedelta(days=1, hours=1)
    assert len(current_findings(tmp_path / "urtlog", audit + timedelta(hours=23))) == 1


def test_caller_can_set_the_validity_explicitly(tmp_path: Path, repo: tuple[Path, str]) -> None:
    root, head = repo
    at = datetime(2026, 12, 18, 23, 17, tzinfo=UTC)
    meta = recorded(
        tmp_path, root, head, ["PROBE_FAILED"], SCOPE,
        observed_at=_stamp(at), validity=timedelta(hours=6),
    )[0]["diagnostic_finding"]
    observed = datetime.fromisoformat(meta["observed_at"])
    until = datetime.fromisoformat(meta["valid_until"])
    assert until - observed == timedelta(hours=6)


def test_missed_audit_keeps_a_finding_current_through_the_margin(tmp_path: Path, repo: tuple[Path, str]) -> None:
    root, head = repo
    audit = datetime(2026, 12, 18, 23, 17, tzinfo=UTC)
    recorded(
        tmp_path, root, head, ["PROBE_FAILED"], SCOPE,
        observed_at=_stamp(audit), audit_period=timedelta(days=1),
    )
    state = tmp_path / "urtlog"
    assert len(current_findings(state, audit + timedelta(hours=24, minutes=30))) == 1
    assert current_findings(state, audit + timedelta(hours=25, minutes=1)) == []


def test_repaired_finding_is_retracted_by_the_next_audit(tmp_path: Path, repo: tuple[Path, str]) -> None:
    root, head = repo
    first = datetime(2026, 12, 18, 23, 17, tzinfo=UTC)
    old = recorded(
        tmp_path, root, head, ["PROBE_FAILED"], SCOPE,
        observed_at=_stamp(first), audit_period=timedelta(days=1),
    )[0]["diagnostic_finding"]
    state = tmp_path / "urtlog"
    assert len(current_findings(state, first + timedelta(minutes=5))) == 1

    second = first + timedelta(days=1)
    assert recorded(
        tmp_path, root, head, [], SCOPE,
        observed_at=_stamp(second), audit_period=timedelta(days=1),
    )
    # The original window is still open; only the retraction makes it stale.
    assert datetime.fromisoformat(old["valid_until"]) > second
    assert current_findings(state, second + timedelta(minutes=5)) == []


def test_shared_stash_is_explicitly_not_an_incident(tmp_path: Path, repo: tuple[Path, str]) -> None:
    root, head = repo
    metas = recorded(tmp_path, root, head, ["STASHED_CHANGES", "PROBE_FAILED"], SCOPE)
    by_code = {meta["code"]: meta for meta in metas}
    assert "diagnostic_finding" not in by_code["stashed_changes"]
    assert "diagnostic_finding" in by_code["probe_failed"]
    assert "STASHED_CHANGES" in INCIDENT_EXCLUDED_CODES
    assert incident_code_eligible("STASHED_CHANGES", "warning") is False
    assert incident_code_eligible("stashed_changes", "warning") is False
    assert incident_code_eligible("PROBE_FAILED", "critical") is True
