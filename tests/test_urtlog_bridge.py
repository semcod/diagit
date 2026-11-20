"""Tests for the opt-in uritime-urtlog bridge in Diagit."""

from __future__ import annotations

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from diagit.domain import finding
from diagit.urtlog_bridge import (
    build_report_from_snapshots,
    normalize_finding_row,
    record_diagit_findings,
    record_diagit_snapshots,
    resolve_state_dir,
)
from diagit.v1 import audit_pb2


class TestDiagitUrtlogBridge(unittest.TestCase):
    def test_inactive_when_env_unset(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("URTLOG_STATE_DIR", None)
            self.assertIsNone(resolve_state_dir())
            count = record_diagit_findings(
                {
                    "findings": [
                        {
                            "repository_id": "semcod/diagit",
                            "code": "DIRTY_WORKTREE",
                            "severity": "SEVERITY_HIGH",
                            "message": "dirty",
                        }
                    ]
                }
            )
            self.assertEqual(count, 0)

    def test_normalize_finding_and_snapshots(self) -> None:
        row = normalize_finding_row(
            {
                "repository_id": "semcod/diagit",
                "code": "DIRTY_WORKTREE",
                "severity": "SEVERITY_CRITICAL",
                "message": "Uncommitted changes",
                "fingerprint": "fp-1234",
            }
        )
        self.assertEqual(row["repository"], "semcod/diagit")
        self.assertEqual(row["severity"], "critical")
        self.assertEqual(row["id"], "fp-1234")

        snap = audit_pb2.RepositorySnapshot(repository_id="semcod/diagit", path="/tmp/repo")
        snap.findings.append(finding("PROBE_FAILED"))
        report = build_report_from_snapshots([snap], observed_at="2026-11-20T20:00:00Z")
        self.assertEqual(report["observed_at"], "2026-11-20T20:00:00Z")
        self.assertEqual(len(report["findings"]), 1)
        self.assertEqual(report["findings"][0]["code"], "PROBE_FAILED")
        self.assertEqual(report["findings"][0]["severity"], "critical")

    def test_graceful_degradation_when_urtlog_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("diagit.urtlog_bridge.importlib.import_module", side_effect=ImportError("no urtlog")):
                count = record_diagit_findings(
                    {
                        "findings": [
                            {
                                "repository_id": "semcod/diagit",
                                "code": "MISSING_HOOK",
                                "severity": "SEVERITY_MEDIUM",
                                "message": "hook missing",
                            }
                        ]
                    },
                    state_dir=tmp,
                )
            self.assertEqual(count, 0)

    @unittest.skipUnless(importlib.util.find_spec("urtlog") is not None, "urtlog not installed")
    def test_records_findings_when_urtlog_available(self) -> None:
        urtlog_mod = importlib.import_module("urtlog")

        snap = audit_pb2.RepositorySnapshot(repository_id="semcod/diagit", path="/tmp/repo")
        snap.findings.append(finding("PROBE_FAILED"))
        with tempfile.TemporaryDirectory() as tmp:
            count = record_diagit_snapshots([snap], state_dir=Path(tmp))
            self.assertEqual(count, 1)
            ctx = urtlog_mod.AccessContext(
                "heyasa",
                roles=frozenset({"assistant"}),
                groups=frozenset({"ops"}),
                max_sensitivity="internal",
            )
            with urtlog_mod.UrtClient(Path(tmp), source="diagit", repository="semcod/diagit") as client:
                rows = client.store.query(ctx, source="diagit", op_prefix="op/diagit/fleet/")
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["repository"], "semcod/diagit")
                self.assertEqual(rows[0]["status"], "failed")


if __name__ == "__main__":
    unittest.main()
