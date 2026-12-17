"""Verified Diagit findings carry the shared D03 incident record (PLF-057 / ticket-132)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

from diagit.domain import finding
from diagit.urtlog_bridge import record_diagit_snapshots
from diagit.v1 import audit_pb2

# urtlog is optional: CI without it skips these tests (and mypy sees no import).
UrtLogStore = pytest.importorskip("urtlog.store").UrtLogStore

SCOPE = {"URTLOG_INCIDENT_OWNER": "semcod", "URTLOG_INCIDENT_ENVIRONMENT": "workstation"}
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


def recorded(tmp_path: Path, root: Path, head: str, codes: list[str], env: dict[str, str]) -> list[dict[str, Any]]:
    snapshot = audit_pb2.RepositorySnapshot(repository_id="semcod/demo", path=str(root), head_sha=head)
    snapshot.findings.extend(finding(code) for code in codes)
    state = tmp_path / "urtlog"
    with mock.patch.dict(os.environ, env):
        for key in SCOPE:
            if key not in env:
                os.environ.pop(key, None)
        count = record_diagit_snapshots([snapshot], state_dir=state)
    if not count:
        return []
    with UrtLogStore(state) as store:
        rows = store.conn.execute("SELECT event_id FROM events WHERE source='diagit' ORDER BY seq").fetchall()
        return [store.get_record(row[0]).metadata for row in rows]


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
