"""Regression suite for bounded partial fleet audits, coverage, timings, and resume cursors (#66)."""

from __future__ import annotations

import json
import os
import signal
import stat
import subprocess
import sys
import threading
import time
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import pytest

from diagit.application.service import AuditService
from diagit.cli import main
from diagit.domain import finding
from diagit.infrastructure.git_probe import ProbeTimeoutError, discover_repositories, inspect_repository
from diagit.messages import AuditFleet, Findings, FleetSummary, RebuildProjection, RepositoryReport
from diagit.v1 import audit_pb2

# git_probe gives every git call 10 s of its own. Without the audit budget a hung call therefore
# costs at least that long, on a fast host as well as a loaded one. An audit that ends sooner was
# stopped by its budget, so this bound proves the budget without measuring how busy the host is.
_HUNG_GIT_SECONDS = 10.0

_SRC_ROOT = str(Path(__file__).resolve().parents[1] / "src")


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ("git", "-C", str(repo), *args),
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _create_repo(root: Path, owner: str, name: str, *, dirty: bool = False) -> Path:
    repo = root / owner / name
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Tester")
    _git(repo, "config", "user.email", "tester@example.com")
    (repo / "README.md").write_text(f"# {name}\n", encoding="utf-8")
    (repo / "LICENSE").write_text("MIT\n", encoding="utf-8")
    (repo / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    if dirty:
        (repo / "dirty.txt").write_text("uncommitted\n", encoding="utf-8")
    return repo


def _install_git_wrapper(bin_dir: Path, pid_log: Path) -> Path:
    real_git = subprocess.run(
        ("which", "git"), check=True, capture_output=True, text=True
    ).stdout.strip()
    wrapper = bin_dir / "git"
    wrapper.write_text(
        f"""#!/bin/sh
JOINED="$*"
HANG_PHASE="${{DIAGIT_TEST_HANG_PHASE:-}}"
HANG_REPO="${{DIAGIT_TEST_HANG_REPO:-slow}}"
SHOULD_HANG=0

case "$HANG_PHASE:$JOINED" in
  admission:*/"$HANG_REPO"*--show-toplevel*)
    SHOULD_HANG=1
    ;;
  repository:*/"$HANG_REPO"*status*)
    SHOULD_HANG=1
    ;;
  auxiliary:*stash*list*)
    SHOULD_HANG=1
    ;;
esac

if [ "$SHOULD_HANG" = "1" ]; then
  echo "$$" >> "{pid_log}"
  exec sleep 30
fi

exec "{real_git}" "$@"
""",
        encoding="utf-8",
    )
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return wrapper


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    stat_file = Path(f"/proc/{pid}/stat")
    if stat_file.exists():
        try:
            content = stat_file.read_text(encoding="utf-8")
            state = content.rsplit(")", 1)[1].split()[0]
            if state == "Z":
                return False
        except OSError:
            return False
    return True


def _wait_pid_dead(pid: int, timeout: float = 0.5) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.02)
    return not _pid_alive(pid)


def test_budget_validation_rejects_nonpositive_nan_and_infinite_values(
    fleet: Path, tmp_path: Path
) -> None:
    service = AuditService(tmp_path / "state")
    try:
        for invalid in (0, -0.5, float("nan"), float("inf"), -float("inf"), True):
            with pytest.raises(ValueError, match="budget_seconds must be a finite positive number"):
                service.execute(
                    AuditFleet(fleet, workers=1),
                    budget_seconds=invalid,
                )
    finally:
        service.close()

    for cli_invalid in ("0", "-2", "nan", "inf", "not-a-number"):
        out = StringIO()
        with patch("sys.stdout", out):
            code = main(
                [
                    "--state-dir",
                    str(tmp_path / "cli-state"),
                    "audit",
                    "--root",
                    str(fleet),
                    "--budget-seconds",
                    cli_invalid,
                ]
            )
        assert code == 1
        payload = json.loads(out.getvalue())
        assert payload["status"] == "failed"
        assert payload["code"] == "invalid_budget"


@pytest.mark.parametrize("hang_phase", ["admission", "repository", "auxiliary"])
def test_deadline_hangs_admission_repository_and_auxiliary_phases_with_two_workers_and_leaves_no_live_probes(
    tmp_path: Path, hang_phase: str
) -> None:
    fleet_root = tmp_path / "fleet"
    _create_repo(fleet_root, "org", "fast", dirty=True)
    _create_repo(fleet_root, "org", "slow", dirty=False)

    bin_dir = tmp_path / f"bin-{hang_phase}"
    bin_dir.mkdir()
    pid_log = tmp_path / f"pids-{hang_phase}.log"
    _install_git_wrapper(bin_dir, pid_log)

    state_dir = tmp_path / f"state-{hang_phase}"
    env = {
        **os.environ,
        "PYTHONPATH": _SRC_ROOT,
        "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}",
        "DIAGIT_TEST_HANG_PHASE": hang_phase,
        "DIAGIT_TEST_HANG_REPO": "slow",
    }
    budget = 0.8
    t0 = time.monotonic()
    proc = subprocess.run(
        (
            sys.executable,
            "-m",
            "diagit.cli",
            "--state-dir",
            str(state_dir),
            "audit",
            "--root",
            str(fleet_root),
            "--layout",
            "fleet",
            "--workers",
            "2",
            "--budget-seconds",
            str(budget),
            "--findings",
        ),
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    elapsed = time.monotonic() - t0
    assert proc.returncode != 0
    assert elapsed < _HUNG_GIT_SECONDS, f"Phase {hang_phase} took {elapsed:.2f}s (budget {budget}s)"

    data = json.loads(proc.stdout)
    assert data["status"] == "incomplete"
    assert data["incomplete"] is True
    assert data["discovery_complete"] is True
    assert data["total"] == 2
    assert data["scanned"] >= 1
    assert data["scanned"] + data["skipped"] + data["timed_out"] == data["total"]
    assert any(f["repository_id"] == "org/fast" for f in data["findings"])

    if pid_log.exists():
        for line in pid_log.read_text(encoding="utf-8").splitlines():
            if line.strip():
                assert _wait_pid_dead(int(line.strip()))


def test_coverage_counts_unknown_discovery_disjoint_partition_and_deferred_inventory_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fleet_root = tmp_path / "fleet"
    _create_repo(fleet_root, "subactor", "alpha", dirty=True)
    _create_repo(fleet_root, "subactor", "beta", dirty=False)
    _create_repo(fleet_root, "subactor", "excluded-repo", dirty=True)

    inv_path = tmp_path / "inventory.json"
    inv_path.write_text(
        json.dumps(
            {
                "schema": "diagit.desired-repository-inventory/v1",
                "inventory_id": "subactor.repositories",
                "version": "1.0.0",
                "organization": "subactor",
                "coverage": "complete",
                "repositories": [
                    {
                        "repository_id": "subactor/alpha",
                        "required": True,
                        "lifecycle": "active",
                        "visibility": "private",
                        "default_branch": "main",
                        "profile_ref": "profile://subactor/repository/private-v1",
                        "desired_state_digest": "1" * 64,
                    },
                    {
                        "repository_id": "subactor/beta",
                        "required": True,
                        "lifecycle": "active",
                        "visibility": "private",
                        "default_branch": "main",
                        "profile_ref": "profile://subactor/repository/private-v1",
                        "desired_state_digest": "2" * 64,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    # 1. Unknown discovery total when discovery itself times out
    def _slow_discover(*args: object, **kwargs: object) -> list[Path]:
        time.sleep(5.0)
        return []

    monkeypatch.setattr("diagit.application.service.discover_repositories", _slow_discover)
    service = AuditService(tmp_path / "state-disc")
    try:
        disc_res = service.execute(
            AuditFleet(
                fleet_root,
                workers=1,
                layout="fleet",
                excluded_repositories=("subactor/excluded-repo",),
                inventories=(inv_path,),
            ),
            budget_seconds=0.15,
        )
        assert disc_res["status"] == "incomplete"
        assert disc_res["incomplete"] is True
        assert disc_res["discovery_complete"] is False
        assert disc_res["total"] is None
        assert disc_res["scanned"] == 0
        assert disc_res["skipped"] == 0
        assert disc_res["timed_out"] == 0
        assert "discovery" in disc_res["unfinished_phases"]
        findings_disc, _, _ = service.run_findings(disc_res["run_id"])
        assert findings_disc == []
    finally:
        service.close()

    # 2. Known discovery total, 1 repo scanned, 1 repo skipped/timed_out -> no false EXPECTED_REPOSITORY_MISSING
    monkeypatch.setattr("diagit.application.service.discover_repositories", discover_repositories)
    real_inspect = inspect_repository

    def _selective_slow_inspect(repo: Path, root: Path, *, check_registries: bool = False) -> audit_pb2.RepositorySnapshot:
        if repo.name == "beta":
            time.sleep(5.0)
        return real_inspect(repo, root, check_registries=check_registries)

    monkeypatch.setattr("diagit.infrastructure.git_probe.inspect_repository", _selective_slow_inspect)
    service2 = AuditService(tmp_path / "state-part")
    try:
        part_res = service2.execute(
            AuditFleet(
                fleet_root,
                workers=1,
                layout="fleet",
                excluded_repositories=("subactor/excluded-repo",),
                inventories=(inv_path,),
            ),
            budget_seconds=0.65,
        )
        assert part_res["status"] == "incomplete"
        assert part_res["incomplete"] is True
        assert part_res["discovery_complete"] is True
        assert part_res["total"] == 2
        assert part_res["scanned"] == 1
        assert part_res["scanned"] + part_res["skipped"] + part_res["timed_out"] == 2
        assert "desired_inventory" in part_res["unfinished_phases"]
        part_findings, _, _ = service2.run_findings(part_res["run_id"])
        assert not any(f["code"] == "EXPECTED_REPOSITORY_MISSING" for f in part_findings)
        assert not any(f["repository_id"] == "subactor/excluded-repo" for f in part_findings)
    finally:
        service2.close()


def test_cancellation_sigint_and_sigterm_emit_valid_json_receipt_and_nonzero_exit(
    tmp_path: Path,
) -> None:
    fleet_root = tmp_path / "fleet"
    _create_repo(fleet_root, "org", "fast", dirty=True)
    _create_repo(fleet_root, "org", "slow", dirty=False)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    pid_log = tmp_path / "pids.log"
    _install_git_wrapper(bin_dir, pid_log)

    for sig in (signal.SIGINT, signal.SIGTERM):
        pid_log.unlink(missing_ok=True)
        state_dir = tmp_path / f"state-{sig.name}"
        env = {
            **os.environ,
            "PYTHONPATH": _SRC_ROOT,
            "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}",
            "DIAGIT_TEST_HANG_PHASE": "repository",
            "DIAGIT_TEST_HANG_REPO": "slow",
        }
        proc = subprocess.Popen(
            (
                sys.executable,
                "-m",
                "diagit.cli",
                "--state-dir",
                str(state_dir),
                "audit",
                "--root",
                str(fleet_root),
                "--layout",
                "fleet",
                "--workers",
                "2",
                "--budget-seconds",
                "15",
                "--findings",
            ),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if pid_log.exists() and pid_log.read_text(encoding="utf-8").strip():
                break
            time.sleep(0.05)
        time.sleep(0.1)
        proc.send_signal(sig)
        stdout, stderr = proc.communicate(timeout=5.0)
        assert proc.returncode != 0
        payload = json.loads(stdout)
        assert payload["status"] in {"cancelled", "incomplete"}
        assert payload["incomplete"] is True
        assert payload["resume_cursor"].startswith(f"{payload['run_id']}:")
        receipt_file = Path(payload["receipt_path"])
        assert receipt_file.is_file()
        receipt_data = json.loads(receipt_file.read_text(encoding="utf-8"))
        assert receipt_data["resume_cursor"] == payload["resume_cursor"]
        assert "diagit: audit progress" in stderr


def test_partial_cli_findings_severity_fail_on_error_progress_and_truncation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fleet_root = tmp_path / "fleet"
    _create_repo(fleet_root, "org", "prior-dirty", dirty=True)
    _create_repo(fleet_root, "org", "clean-fast", dirty=False)
    _create_repo(fleet_root, "org", "slow", dirty=False)

    state_dir = tmp_path / "state"
    # Complete run on org/prior-dirty so historical projection has UNCOMMITTED_CHANGES (SEVERITY_WARNING)
    out1 = StringIO()
    with patch("sys.stdout", out1):
        code1 = main(
            [
                "--state-dir",
                str(state_dir),
                "audit",
                "--root",
                str(fleet_root),
                "--layout",
                "fleet",
                "--repository",
                "org/prior-dirty",
                "--workers",
                "1",
                "--findings",
            ]
        )
    assert code1 == 0
    prior_data = json.loads(out1.getvalue())
    assert any(f["repository_id"] == "org/prior-dirty" for f in prior_data["findings"])

    # Now run a partial audit selecting only clean-fast and slow where slow times out
    real_inspect = inspect_repository

    def _slow_inspect(repo: Path, root: Path, *, check_registries: bool = False) -> audit_pb2.RepositorySnapshot:
        if repo.name == "slow":
            time.sleep(5.0)
        return real_inspect(repo, root, check_registries=check_registries)

    monkeypatch.setattr("diagit.infrastructure.git_probe.inspect_repository", _slow_inspect)
    out2 = StringIO()
    err2 = StringIO()
    with patch("sys.stdout", out2), patch("sys.stderr", err2):
        code2 = main(
            [
                "--state-dir",
                str(state_dir),
                "audit",
                "--root",
                str(fleet_root),
                "--layout",
                "fleet",
                "--repository",
                "org/clean-fast",
                "--repository",
                "org/slow",
                "--workers",
                "1",
                "--budget-seconds",
                "0.65",
                "--findings",
                "--severity",
                "SEVERITY_INFO",
            ]
        )
    assert code2 == 1
    part_data = json.loads(out2.getvalue())
    assert part_data["status"] == "incomplete"
    # Must NOT leak org/prior-dirty from earlier completed projection
    assert all(f["repository_id"] == "org/clean-fast" for f in part_data["findings"])
    assert all(f["severity"] == "SEVERITY_INFO" for f in part_data["findings"])
    progress_lines = [
        line for line in err2.getvalue().splitlines() if "diagit: audit progress" in line
    ]
    assert 1 <= len(progress_lines) <= 2

    # Verify capped findings truncation reporting (>1000 findings)
    many_snap = audit_pb2.RepositorySnapshot(
        repository_id="org/clean-fast", path=str(fleet_root / "org" / "clean-fast")
    )
    for i in range(1005):
        many_snap.findings.append(
            finding(
                "NO_UPSTREAM",
                evidence={"idx": str(i)},
            )
        )
    service = AuditService(state_dir)
    try:
        service._last_run_id = "manual-run"
        service._last_run_snapshots_by_id["manual-run"] = [many_snap]
        rows, total, truncated = service.run_findings("manual-run", limit=1000)
        assert len(rows) == 1000
        assert total == 1005
        assert truncated is True
    finally:
        service.close()


def test_resume_reuses_completed_observations_after_cancellation_and_discovery_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fleet_root = tmp_path / "fleet"
    _create_repo(fleet_root, "org", "alpha", dirty=True)
    _create_repo(fleet_root, "org", "beta", dirty=False)

    state_dir = tmp_path / "state"
    probed_log = tmp_path / "probed.log"
    real_inspect = inspect_repository

    def _logged_inspect_first(repo: Path, root: Path, *, check_registries: bool = False) -> audit_pb2.RepositorySnapshot:
        with probed_log.open("a", encoding="utf-8") as handle:
            handle.write(f"attempt1:{repo.name}\n")
        return real_inspect(repo, root, check_registries=check_registries)

    monkeypatch.setattr("diagit.infrastructure.git_probe.inspect_repository", _logged_inspect_first)
    service = AuditService(state_dir)
    try:
        cmd = AuditFleet(fleet_root, workers=1, layout="fleet")
        stop = threading.Event()

        def _stop_after_first_observation(scanned: int, _total: int, _repository: str) -> None:
            if scanned == 1:
                stop.set()

        first = service.execute(cmd, progress=_stop_after_first_observation, cancel_event=stop)
        assert first["status"] == "cancelled"
        assert first["scanned"] == 1
        cursor = first["resume_cursor"]
        receipt_before = json.loads(Path(first["receipt_path"]).read_text(encoding="utf-8"))
        alpha_obs_time = receipt_before["completed_observations"]["org/alpha"]["observed_at_unix"]

        def _logged_inspect_second(repo: Path, root: Path, *, check_registries: bool = False) -> audit_pb2.RepositorySnapshot:
            with probed_log.open("a", encoding="utf-8") as handle:
                handle.write(f"attempt2:{repo.name}\n")
            return real_inspect(repo, root, check_registries=check_registries)

        monkeypatch.setattr("diagit.infrastructure.git_probe.inspect_repository", _logged_inspect_second)
        resumed = service.execute(cmd, resume=cursor)
        assert resumed["status"] == "complete"
        assert resumed["incomplete"] is False
        assert resumed["resumed"] is True
        assert resumed["run_id"] == first["run_id"]
        assert resumed["scanned"] == 2
        assert resumed["total"] == 2

        lines = probed_log.read_text(encoding="utf-8").splitlines()
        assert "attempt1:beta" not in lines
        assert "attempt2:alpha" not in lines
        assert "attempt2:beta" in lines

        receipt_after = json.loads(Path(resumed["receipt_path"]).read_text(encoding="utf-8"))
        assert (
            receipt_after["completed_observations"]["org/alpha"]["observed_at_unix"]
            == alpha_obs_time
        )

        # Repeat resume on already completed receipt does not emit duplicate completion events
        events_before_repeat = list(service.store.events())
        repeat = service.execute(cmd, resume=resumed["resume_cursor"])
        assert repeat["status"] == "complete"
        assert repeat["already_complete"] is True
        assert len(list(service.store.events())) == len(events_before_repeat)
    finally:
        service.close()

    # Interrupted discovery resume case
    state_disc = tmp_path / "state-disc"
    service_disc = AuditService(state_disc)
    try:
        def _timeout_discover(*args: object, **kwargs: object) -> list[Path]:
            raise ProbeTimeoutError("simulated discovery timeout")

        monkeypatch.setattr("diagit.application.service.run_in_process_group", _timeout_discover)
        d1 = service_disc.execute(AuditFleet(fleet_root, workers=1, layout="fleet"), budget_seconds=0.2)
        assert d1["status"] == "incomplete"
        assert d1["discovery_complete"] is False
        assert d1["total"] is None

        monkeypatch.undo()
        d2 = service_disc.execute(
            AuditFleet(fleet_root, workers=1, layout="fleet"),
            resume=d1["resume_cursor"],
        )
        assert d2["status"] == "complete"
        assert d2["discovery_complete"] is True
        assert d2["total"] == 2
    finally:
        service_disc.close()


def test_resume_rejects_mismatch_corrupt_receipt_and_path_escape(
    fleet: Path, tmp_path: Path
) -> None:
    state_dir = tmp_path / "state"
    service = AuditService(state_dir)
    try:
        base_cmd = AuditFleet(fleet, workers=1, layout="fleet")
        completed = service.execute(base_cmd, budget_seconds=5.0)
        cursor = completed["resume_cursor"]
        run_id = completed["run_id"]

        # 1. Path escape and malformed cursors
        for bad_cursor in (
            "../escape:00",
            "/tmp/evil.json",
            "not-a-uuid:" + "a" * 64,
            f"{run_id}:short",
            f"{run_id}:{'0' * 64}",
        ):
            res = service.execute(base_cmd, resume=bad_cursor)
            assert res["status"] == "failed"
            assert res["code"] in {"invalid_resume_cursor", "corrupt_resume_receipt"}

        # 2. Option / selector / root mismatch
        mismatch_cmd = AuditFleet(
            fleet, workers=1, layout="fleet", check_registries=True
        )
        mismatch_res = service.execute(mismatch_cmd, resume=cursor)
        assert mismatch_res["status"] == "failed"
        assert mismatch_res["code"] == "resume_request_mismatch"

        # 3. Selection mismatch when a new repository is added to an incomplete run's root
        fleet2 = tmp_path / "fleet2"
        _create_repo(fleet2, "org", "one")
        _create_repo(fleet2, "org", "two")
        cancel_ev = threading.Event()
        part = service.execute(
            AuditFleet(fleet2, workers=1, layout="fleet"),
            progress=lambda _c, _t, _r: cancel_ev.set(),
            budget_seconds=5.0,
            cancel_event=cancel_ev,
        )
        assert part["status"] == "cancelled"
        assert part["discovery_complete"] is True
        _create_repo(fleet2, "org", "three")
        sel_mismatch = service.execute(
            AuditFleet(fleet2, workers=1, layout="fleet"),
            resume=part["resume_cursor"],
        )
        assert sel_mismatch["status"] == "failed"
        assert sel_mismatch["code"] == "resume_selection_mismatch"

        # 4. Damaged receipt JSON
        receipt_path = Path(completed["receipt_path"])
        receipt_path.write_text("{corrupt json", encoding="utf-8")
        damaged = service.execute(base_cmd, resume=cursor)
        assert damaged["status"] == "failed"
        assert damaged["code"] == "corrupt_resume_receipt"
    finally:
        service.close()


def test_timing_records_repository_and_phase_durations_outcomes_and_inline_truncation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fleet_root = tmp_path / "fleet"
    _create_repo(fleet_root, "org", "fast")
    _create_repo(fleet_root, "org", "slow")

    real_inspect = inspect_repository

    def _delayed_inspect(repo: Path, root: Path, *, check_registries: bool = False) -> audit_pb2.RepositorySnapshot:
        if repo.name == "slow":
            time.sleep(2.0)
        else:
            time.sleep(0.02)
        return real_inspect(repo, root, check_registries=check_registries)

    monkeypatch.setattr("diagit.infrastructure.git_probe.inspect_repository", _delayed_inspect)
    service = AuditService(tmp_path / "state")
    try:
        res = service.execute(
            AuditFleet(fleet_root, workers=2, layout="fleet"),
            budget_seconds=0.65,
        )
        timings = res["timings"]
        assert timings["total_ms"] >= 0
        assert timings["discovery_ms"] >= 0
        assert timings["repository_probes_ms"] >= 0
        assert timings["post_processing_ms"] >= 0
        assert "repository_probes" in timings["timed_out_phases"]
        by_repo = {item["repository_id"]: item for item in timings["repositories"]}
        assert by_repo["org/fast"]["outcome"] == "completed"
        assert by_repo["org/fast"]["duration_ms"] >= 0
        assert by_repo["org/slow"]["outcome"] == "timed_out"
        assert by_repo["org/slow"]["duration_ms"] >= 0

        # Verify inline truncation when >50 repository timing entries exist in receipt
        receipt = json.loads(Path(res["receipt_path"]).read_text(encoding="utf-8"))
        receipt["timings"]["repositories"] = [
            {
                "repository_id": f"org/repo-{i:03d}",
                "path": f"/tmp/repo-{i:03d}",
                "duration_ms": i,
                "outcome": "completed",
            }
            for i in range(60)
        ]
        formatted = service._format_audit_response(receipt, res["resume_cursor"], [])
        assert formatted["timings"]["repositories_total"] == 60
        assert len(formatted["timings"]["repositories"]) == 50
        assert formatted["timings"]["repositories_truncated"] is True
        assert formatted["timings"]["truncated"] is True
    finally:
        service.close()


def test_partial_run_emits_no_completion_event_preserves_prior_completed_query_and_rebuild_integrity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fleet_root = tmp_path / "fleet"
    _create_repo(fleet_root, "org", "alpha", dirty=True)
    _create_repo(fleet_root, "org", "beta", dirty=False)

    state_dir = tmp_path / "state"
    service = AuditService(state_dir)
    try:
        # 1. Initial complete run on org/alpha
        complete1 = service.execute(
            AuditFleet(fleet_root, workers=1, layout="fleet", repositories=("org/alpha",))
        )
        assert complete1["status"] == "complete"
        prior_run_id = complete1["run_id"]
        summary1 = service.query(FleetSummary())
        assert isinstance(summary1, dict)
        assert summary1["run_id"] == prior_run_id

        # 2. Partial run on full fleet times out on beta
        real_inspect = inspect_repository

        def _slow_beta(repo: Path, root: Path, *, check_registries: bool = False) -> audit_pb2.RepositorySnapshot:
            if repo.name == "beta":
                time.sleep(5.0)
            return real_inspect(repo, root, check_registries=check_registries)

        monkeypatch.setattr("diagit.infrastructure.git_probe.inspect_repository", _slow_beta)
        partial = service.execute(
            AuditFleet(fleet_root, workers=1, layout="fleet"),
            budget_seconds=0.65,
        )
        assert partial["status"] == "incomplete"
        partial_run_id = partial["run_id"]

        # Partial run must NOT emit AuditRunCompleted
        events = list(service.store.events())
        assert not any(
            e.WhichOneof("payload") == "run_completed" and e.run_completed.run_id == partial_run_id
            for e in events
        )
        # Completed query view retains prior completed run identity
        summary_partial = service.query(FleetSummary())
        assert isinstance(summary_partial, dict)
        assert summary_partial["run_id"] == prior_run_id
        # The newer unfinished attempt is reported, not hidden behind the older complete run
        assert summary_partial["status"] == "complete"
        assert summary_partial["newer_incomplete_run"]["run_id"] == partial_run_id

        # 3. Resume partial run to completion
        monkeypatch.setattr("diagit.infrastructure.git_probe.inspect_repository", real_inspect)
        completed2 = service.execute(
            AuditFleet(fleet_root, workers=1, layout="fleet"),
            resume=partial["resume_cursor"],
            budget_seconds=5.0,
        )
        assert completed2["status"] == "complete"
        assert completed2["run_id"] == partial_run_id
        summary2 = service.query(FleetSummary())
        assert isinstance(summary2, dict)
        assert summary2["run_id"] == partial_run_id
        assert summary2["repository_count"] == 2
        assert "newer_incomplete_run" not in summary2

        # 4. Rebuild projection preserves findings and verifies event digest integrity
        findings_before = service.query(Findings(limit=100))
        repo_before = service.query(RepositoryReport("org/alpha"))
        rebuilt = service.execute(RebuildProjection())
        assert rebuilt["status"] == "rebuilt"
        assert service.query(Findings(limit=100)) == findings_before
        assert service.query(RepositoryReport("org/alpha")) == repo_before
    finally:
        service.close()


def test_summary_reports_an_unfinished_run_instead_of_empty_when_no_run_ever_completed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fleet_root = tmp_path / "fleet"
    _create_repo(fleet_root, "org", "alpha")
    service = AuditService(tmp_path / "state")
    try:
        before = service.query(FleetSummary())
        assert isinstance(before, dict) and before["status"] == "empty"
        real_inspect = inspect_repository

        def _slow(repo: Path, root: Path, *, check_registries: bool = False) -> audit_pb2.RepositorySnapshot:
            time.sleep(5.0)
            return real_inspect(repo, root, check_registries=check_registries)

        monkeypatch.setattr("diagit.infrastructure.git_probe.inspect_repository", _slow)
        partial = service.execute(AuditFleet(fleet_root, workers=1, layout="fleet"), budget_seconds=0.65)
        assert partial["status"] == "incomplete"
        summary = service.query(FleetSummary())
        assert isinstance(summary, dict)
        # "empty" would read as "nothing found" although an audit was attempted and did not finish
        assert summary["status"] == "incomplete"
        assert summary["incomplete_run"]["run_id"] == partial["run_id"]
        assert summary["finding_count"] == 0 and summary["repository_count"] == 0
    finally:
        service.close()


def test_read_only_audit_timeout_cancellation_and_resume_preserve_git_state_and_unrelated_processes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fleet_root = tmp_path / "fleet"
    repo_a = _create_repo(fleet_root, "org", "alpha", dirty=True)
    repo_b = _create_repo(fleet_root, "org", "beta", dirty=False)
    (repo_a / "UNTRACKED.note").write_text("keep\n", encoding="utf-8")

    def _snapshot_git_state(repo: Path) -> dict[str, object]:
        git_dir = repo / ".git"
        objects_root = git_dir / "objects"
        return {
            "head": (git_dir / "HEAD").read_bytes(),
            "config": (git_dir / "config").read_bytes(),
            "index": (git_dir / "index").read_bytes(),
            "refs": _git(repo, "for-each-ref"),
            "objects": sorted(
                str(p.relative_to(objects_root))
                for p in objects_root.rglob("*")
                if p.is_file()
            ),
            "files": {
                str(p.relative_to(repo)): p.read_bytes()
                for p in repo.rglob("*")
                if p.is_file() and ".git" not in p.parts
            },
        }

    before_a = _snapshot_git_state(repo_a)
    before_b = _snapshot_git_state(repo_b)

    unrelated = subprocess.Popen(
        (sys.executable, "-c", "import time; time.sleep(30)"),
        start_new_session=True,
    )
    try:
        state_dir = tmp_path / "state"
        real_inspect = inspect_repository

        def _slow_beta(repo: Path, root: Path, *, check_registries: bool = False) -> audit_pb2.RepositorySnapshot:
            if repo.name == "beta":
                time.sleep(5.0)
            return real_inspect(repo, root, check_registries=check_registries)

        monkeypatch.setattr("diagit.infrastructure.git_probe.inspect_repository", _slow_beta)
        service = AuditService(state_dir)
        try:
            timed_out = service.execute(
                AuditFleet(fleet_root, workers=1, layout="fleet"),
                budget_seconds=0.65,
            )
            assert timed_out["status"] == "incomplete"

            monkeypatch.setattr("diagit.infrastructure.git_probe.inspect_repository", real_inspect)
            resumed = service.execute(
                AuditFleet(fleet_root, workers=1, layout="fleet"),
                resume=timed_out["resume_cursor"],
                budget_seconds=5.0,
            )
            assert resumed["status"] == "complete"
        finally:
            service.close()

        assert unrelated.poll() is None, "Unrelated fixture process must survive audit timeout and cleanup"
        assert _snapshot_git_state(repo_a) == before_a
        assert _snapshot_git_state(repo_b) == before_b
    finally:
        unrelated.terminate()
        unrelated.wait(timeout=5)


def test_organization_and_fleet_layouts_with_org_alias_and_bounded_budget_eliminate_false_mismatch(
    tmp_path: Path,
) -> None:
    fleet_root = tmp_path / "github"
    heyasa_core = _create_repo(fleet_root, "paxlet-com", "heyasa", dirty=False)
    heyasa_worker = _create_repo(fleet_root, "paxlet-com", "heyasa-worker", dirty=True)
    paxlet_portal = _create_repo(fleet_root, "paxlet-com", "paxlet-portal", dirty=False)
    genuine_mismatch = _create_repo(fleet_root, "paxlet-com", "stray-fork", dirty=False)

    _git(heyasa_core, "remote", "add", "origin", "git@github.com:heyasa/heyasa.git")
    _git(heyasa_worker, "remote", "add", "origin", "https://github.com/heyasa/heyasa-worker.git")
    _git(paxlet_portal, "remote", "add", "origin", "git@github.com:paxlet-com/paxlet-portal.git")
    _git(genuine_mismatch, "remote", "add", "origin", "git@github.com:unrelated-owner/stray-fork.git")

    # Non-git directory inside organization root must not block strict bounded discovery
    scratch_dir = fleet_root / "paxlet-com" / "scratch-notes" / "nested"
    scratch_dir.mkdir(parents=True)

    # 1. Without --org-alias on --layout organization: 3 REMOTE_PATH_MISMATCH findings
    out_no_alias = StringIO()
    with patch("sys.stdout", out_no_alias):
        rc_no_alias = main(
            [
                "--state-dir",
                str(tmp_path / "state-no-alias"),
                "audit",
                "--root",
                str(fleet_root / "paxlet-com"),
                "--layout",
                "organization",
                "--workers",
                "2",
                "--budget-seconds",
                "10",
                "--findings",
            ]
        )
    assert rc_no_alias == 0
    no_alias_payload = json.loads(out_no_alias.getvalue())
    assert no_alias_payload["status"] == "complete"
    assert no_alias_payload["incomplete"] is False
    assert no_alias_payload["layout"] == "organization"
    assert no_alias_payload["budget_seconds"] == 10.0
    mismatches_without_alias = [
        f["repository_id"]
        for f in no_alias_payload["findings"]
        if f["code"] == "REMOTE_PATH_MISMATCH"
    ]
    assert sorted(mismatches_without_alias) == [
        "paxlet-com/heyasa",
        "paxlet-com/heyasa-worker",
        "paxlet-com/stray-fork",
    ]

    # 2. With --org-alias paxlet-com=heyasa on --layout organization: 0 false mismatches, 1 genuine mismatch
    out_org = StringIO()
    with patch("sys.stdout", out_org):
        rc_org = main(
            [
                "--state-dir",
                str(tmp_path / "state-org"),
                "audit",
                "--root",
                str(fleet_root / "paxlet-com"),
                "--layout",
                "organization",
                "--workers",
                "2",
                "--budget-seconds",
                "10",
                "--org-alias",
                "paxlet-com=heyasa",
                "--org-alias",
                "paxlet-com=paxlet-com",
                "--findings",
            ]
        )
    assert rc_org == 0
    org_payload = json.loads(out_org.getvalue())
    assert org_payload["status"] == "complete"
    assert org_payload["organization_aliases"] == {"paxlet-com": ["heyasa", "paxlet-com"]}
    mismatches_org = [
        f["repository_id"]
        for f in org_payload["findings"]
        if f["code"] == "REMOTE_PATH_MISMATCH"
    ]
    assert mismatches_org == ["paxlet-com/stray-fork"]

    # 3. Same guarantee on --layout fleet via workspace .diagit-aliases.json
    (fleet_root / ".diagit-aliases.json").write_text(
        json.dumps(
            {
                "schema": "diagit.organization-aliases/v1",
                "organization_aliases": {"paxlet-com": ["heyasa"]},
            }
        ),
        encoding="utf-8",
    )
    out_fleet = StringIO()
    with patch("sys.stdout", out_fleet):
        rc_fleet = main(
            [
                "--state-dir",
                str(tmp_path / "state-fleet"),
                "audit",
                "--root",
                str(fleet_root),
                "--layout",
                "fleet",
                "--workers",
                "2",
                "--budget-seconds",
                "10",
                "--findings",
            ]
        )
    assert rc_fleet == 0
    fleet_payload = json.loads(out_fleet.getvalue())
    assert fleet_payload["status"] == "complete"
    assert fleet_payload["layout"] == "fleet"
    assert fleet_payload["organization_aliases"] == {"paxlet-com": ["heyasa"]}
    mismatches_fleet = [
        f["repository_id"]
        for f in fleet_payload["findings"]
        if f["code"] == "REMOTE_PATH_MISMATCH"
    ]
    assert mismatches_fleet == ["paxlet-com/stray-fork"]


def test_organization_layout_bounded_partial_timeout_and_resume_alias_fencing(
    tmp_path: Path,
) -> None:
    org_root = tmp_path / "paxlet-com"
    fast = _create_repo(tmp_path, "paxlet-com", "fast", dirty=True)
    slow = _create_repo(tmp_path, "paxlet-com", "slow", dirty=False)
    _git(fast, "remote", "add", "origin", "git@github.com:heyasa/fast.git")
    _git(slow, "remote", "add", "origin", "git@github.com:heyasa/slow.git")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    pid_log = tmp_path / "pids.log"
    _install_git_wrapper(bin_dir, pid_log)

    state_dir = tmp_path / "state-org-budget"
    env = {
        **os.environ,
        "PYTHONPATH": _SRC_ROOT,
        "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}",
        "DIAGIT_TEST_HANG_PHASE": "repository",
        "DIAGIT_TEST_HANG_REPO": "slow",
    }
    proc = subprocess.run(
        (
            sys.executable,
            "-m",
            "diagit.cli",
            "--state-dir",
            str(state_dir),
            "audit",
            "--root",
            str(org_root),
            "--layout",
            "organization",
            "--workers",
            "2",
            "--budget-seconds",
            "0.8",
            "--org-alias",
            "paxlet-com=heyasa",
            "--findings",
        ),
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert proc.returncode == 1
    partial = json.loads(proc.stdout)
    assert partial["status"] == "incomplete"
    assert partial["incomplete"] is True
    assert partial["layout"] == "organization"
    assert partial["organization_aliases"] == {"paxlet-com": ["heyasa"]}
    assert partial["scanned"] == 1
    assert partial["total"] == 2
    assert any(
        f["repository_id"] == "paxlet-com/fast" and f["code"] == "DIRTY_WORKTREE"
        for f in partial["findings"]
    )

    # Resuming with different --org-alias must fail closed with resume_request_mismatch
    mismatch_out = StringIO()
    with patch("sys.stdout", mismatch_out):
        rc_mismatch = main(
            [
                "--state-dir",
                str(state_dir),
                "audit",
                "--root",
                str(org_root),
                "--layout",
                "organization",
                "--resume",
                partial["resume_cursor"],
                "--findings",
            ]
        )
    assert rc_mismatch == 1
    mismatch_data = json.loads(mismatch_out.getvalue())
    assert mismatch_data["status"] == "failed"
    assert mismatch_data["code"] == "resume_request_mismatch"
    assert mismatch_data["findings"] == []

    # Resuming with matching --org-alias finishes cleanly with zero false REMOTE_PATH_MISMATCH
    resumed_out = StringIO()
    with patch("sys.stdout", resumed_out):
        rc_resumed = main(
            [
                "--state-dir",
                str(state_dir),
                "audit",
                "--root",
                str(org_root),
                "--layout",
                "organization",
                "--org-alias",
                "paxlet-com=heyasa",
                "--budget-seconds",
                "5",
                "--resume",
                partial["resume_cursor"],
                "--findings",
            ]
        )
    assert rc_resumed == 0
    resumed_data = json.loads(resumed_out.getvalue())
    assert resumed_data["status"] == "complete"
    assert resumed_data["incomplete"] is False
    assert [
        f for f in resumed_data["findings"] if f["code"] == "REMOTE_PATH_MISMATCH"
    ] == []
