"""Tests for the opt-in uritime-urtlog bridge in Diagit."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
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
    def test_revision_is_rechecked_after_adapting_findings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            git = ["git", "-C", str(root)]
            subprocess.run([*git, "init", "-q"], check=True)
            commit = [*git, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                      "commit", "-q", "--allow-empty", "-m"]
            subprocess.run([*commit, "snapshot"], check=True)
            head = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
            snapshot = audit_pb2.RepositorySnapshot(repository_id="example/demo", path=str(root), head_sha=head)
            snapshot.findings.append(finding("PROBE_FAILED"))
            client = mock.Mock()
            record = SimpleNamespace(repository="example/demo")
            adapters = SimpleNamespace(adapt_diagit_findings=lambda *_args, **_kwargs: [record])
            sdk = SimpleNamespace(UrtClient=lambda **_kwargs: client)
            modules = {"urtlog.adapters": adapters, "urtlog.sdk": sdk}
            with mock.patch("diagit.urtlog_bridge.importlib.import_module", side_effect=modules.__getitem__):
                self.assertEqual(record_diagit_snapshots([snapshot], state_dir=root / "urtlog"), 1)
                client.store.append.assert_called_once_with(record)
                client.store.append.reset_mock()

                def move_head(*_args: object, **_kwargs: object) -> list[SimpleNamespace]:
                    subprocess.run([*commit, "after snapshot"], check=True)
                    return [record]

                adapters.adapt_diagit_findings = move_head
                self.assertEqual(record_diagit_snapshots([snapshot], state_dir=root / "urtlog"), 0)
                client.store.append.assert_not_called()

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

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
            subprocess.run(
                ["git", "-C", str(root), "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "commit", "-q", "--allow-empty", "-m", "snapshot"], check=True,
            )
            head = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
            snap = audit_pb2.RepositorySnapshot(repository_id="semcod/diagit", path=str(root), head_sha=head)
            snap.findings.append(finding("PROBE_FAILED"))
            count = record_diagit_snapshots([snap], state_dir=root / "urtlog")
            self.assertEqual(count, 1)
            ctx = urtlog_mod.AccessContext(
                "heyasa",
                roles=frozenset({"assistant"}),
                groups=frozenset({"ops"}),
                max_sensitivity="internal",
            )
            with urtlog_mod.UrtClient(root / "urtlog", source="diagit", repository="semcod/diagit") as client:
                rows = client.store.query(ctx, source="diagit", op_prefix="op/diagit/fleet/")
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["repository"], "semcod/diagit")
                self.assertEqual(rows[0]["status"], "failed")


if __name__ == "__main__":
    unittest.main()
