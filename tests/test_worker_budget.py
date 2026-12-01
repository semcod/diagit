"""Tests for load-aware worker budgeting in fleet and worktree audit pools."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from diagit import cli
from diagit.application import service as service_module
from diagit.application.service import AuditService
from diagit.application.worker_budget import (
    parse_load_ceiling_option,
    resolve_cli_workers,
    resolve_effective_workers,
)
from diagit.messages import AuditFleet, ObserveWorktrees


def test_resolve_effective_workers_default_opt_in_preserves_requested() -> None:
    assert (
        resolve_effective_workers(
            5,
            loadavg_fn=lambda: (50.0, 45.0, 40.0),
            environ={},
        )
        == 5
    )


def test_resolve_effective_workers_thresholds() -> None:
    # Below ceiling -> keeps requested count
    assert (
        resolve_effective_workers(
            16,
            load_ceiling=24.0,
            loadavg_fn=lambda: (10.0, 8.0, 6.0),
            environ={},
        )
        == 16
    )
    assert (
        resolve_effective_workers(
            0,
            load_ceiling=24.0,
            loadavg_fn=lambda: (1.0, 1.0, 1.0),
            environ={},
        )
        == 1
    )

    # Moderate overload (24.0 <= load < 36.0) -> capped to 2
    assert (
        resolve_effective_workers(
            16,
            loadavg_fn=lambda: (24.0, 20.0, 18.0),
            environ={"DIAGIT_LOAD_CEILING": "auto"},
        )
        == 2
    )
    assert (
        resolve_effective_workers(
            1,
            loadavg_fn=lambda: (28.0, 20.0, 18.0),
            environ={"DIAGIT_LOAD_CEILING": "24.0"},
        )
        == 1
    )

    # Severe saturation (load >= 36.0) -> serialized to 1
    assert (
        resolve_effective_workers(
            16,
            loadavg_fn=lambda: (36.0, 30.0, 25.0),
            environ={"DIAGIT_LOAD_CEILING": "24.0"},
        )
        == 1
    )
    assert (
        resolve_effective_workers(
            8,
            loadavg_fn=lambda: (50.0, 42.0, 38.0),
            environ={"DIAGIT_LOAD_CEILING": "auto"},
        )
        == 1
    )


def test_resolve_effective_workers_env_overrides_and_fail_open() -> None:
    assert (
        resolve_effective_workers(
            16,
            loadavg_fn=lambda: (5.0, 5.0, 5.0),
            environ={"DIAGIT_MAX_WORKERS": "4"},
        )
        == 4
    )
    assert (
        resolve_effective_workers(
            16,
            loadavg_fn=lambda: (45.0, 40.0, 35.0),
            environ={"DIAGIT_LOAD_CEILING": "off"},
        )
        == 16
    )
    assert (
        resolve_effective_workers(
            12,
            loadavg_fn=lambda: (45.0, 40.0, 35.0),
            environ={"DIAGIT_LOAD_CEILING": "0"},
        )
        == 12
    )

    def _broken_loadavg() -> tuple[float, float, float]:
        raise OSError("procfs unavailable")

    assert (
        resolve_effective_workers(
            8,
            loadavg_fn=_broken_loadavg,
            environ={"DIAGIT_LOAD_CEILING": "24.0"},
        )
        == 8
    )


def test_audit_service_invokes_worker_budget_for_fleet_and_worktrees(
    fleet: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen_requests: list[int] = []

    def _fake_budget(requested: int, **kwargs: object) -> int:
        seen_requests.append(requested)
        return 1

    monkeypatch.setattr(service_module, "resolve_effective_workers", _fake_budget)

    svc = AuditService(tmp_path / "state")
    try:
        res = svc.execute(AuditFleet(fleet, workers=6))
        assert res["repository_count"] == 1
        wt_res = svc.execute(ObserveWorktrees(fleet, workers=5, layout="fleet"))
        assert wt_res["repository_count"] == 1
        assert seen_requests == [6, 5]
    finally:
        svc.close()


def test_resolve_cli_workers_defaults_and_overrides() -> None:
    assert resolve_cli_workers(16, loadavg_fn=lambda: (10.0, 8.0, 6.0), environ={}) == 16
    assert resolve_cli_workers(16, loadavg_fn=lambda: (28.0, 20.0, 18.0), environ={}) == 2
    assert resolve_cli_workers(16, loadavg_fn=lambda: (40.0, 35.0, 30.0), environ={}) == 1
    assert resolve_cli_workers(2, loadavg_fn=lambda: (45.0, 40.0, 35.0), environ={}) == 2
    assert resolve_cli_workers(16, loadavg_fn=lambda: (45.0, 40.0, 35.0), environ={}) == 1
    assert resolve_cli_workers(2, load_ceiling="24.0", loadavg_fn=lambda: (45.0, 40.0, 35.0), environ={}) == 1
    assert (
        resolve_cli_workers(
            2,
            loadavg_fn=lambda: (45.0, 40.0, 35.0),
            environ={"DIAGIT_LOAD_CEILING": "24.0"},
        )
        == 1
    )

    assert (
        resolve_cli_workers(
            16,
            loadavg_fn=lambda: (40.0, 35.0, 30.0),
            environ={"DIAGIT_LOAD_CEILING": "off"},
        )
        == 16
    )
    assert (
        resolve_cli_workers(
            16,
            load_ceiling="off",
            loadavg_fn=lambda: (40.0, 35.0, 30.0),
            environ={"DIAGIT_LOAD_CEILING": "10"},
        )
        == 16
    )
    assert (
        resolve_cli_workers(
            16,
            load_ceiling="off",
            loadavg_fn=lambda: (40.0, 35.0, 30.0),
            environ={"DIAGIT_MAX_WORKERS": "4"},
        )
        == 4
    )
    assert (
        resolve_cli_workers(
            16,
            load_ceiling="12.5",
            loadavg_fn=lambda: (15.0, 12.0, 10.0),
            environ={},
        )
        == 2
    )
    assert parse_load_ceiling_option("auto") == 24.0
    assert parse_load_ceiling_option("0") is None
    for bad in ("bogus", "-5", "", "nan", "inf"):
        with pytest.raises(ValueError, match="load_ceiling"):
            resolve_cli_workers(4, load_ceiling=bad, environ={})


def test_cli_audit_applies_default_and_explicit_load_ceiling(
    fleet: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen_commands: list[AuditFleet] = []
    orig_execute = AuditService.execute

    def _spy_execute(self: AuditService, command: Any, **kwargs: Any) -> dict[str, Any]:
        if isinstance(command, AuditFleet):
            seen_commands.append(command)
        return orig_execute(self, command, **kwargs)

    monkeypatch.delenv("DIAGIT_LOAD_CEILING", raising=False)
    monkeypatch.delenv("DIAGIT_MAX_WORKERS", raising=False)
    monkeypatch.setattr(os, "getloadavg", lambda: (30.0, 30.0, 30.0))
    monkeypatch.setattr(AuditService, "execute", _spy_execute)

    rc_default = cli.main(
        ["--state-dir", str(tmp_path / "s1"), "audit", "--root", str(fleet), "--workers", "16"]
    )
    assert rc_default == 0
    _ = capsys.readouterr()

    rc_off = cli.main(
        [
            "--state-dir",
            str(tmp_path / "s2"),
            "audit",
            "--root",
            str(fleet),
            "--workers",
            "16",
            "--load-ceiling",
            "off",
        ]
    )
    assert rc_off == 0
    _ = capsys.readouterr()

    assert [cmd.workers for cmd in seen_commands] == [2, 16]

    rc_bad = cli.main(
        [
            "--state-dir",
            str(tmp_path / "s3"),
            "audit",
            "--root",
            str(fleet),
            "--workers",
            "16",
            "--load-ceiling",
            "nope",
        ]
    )
    assert rc_bad == 1
    bad_payload = json.loads(capsys.readouterr().out)
    assert bad_payload["status"] == "failed"
    assert bad_payload["code"] == "invalid_argument"
