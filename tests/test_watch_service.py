from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from diagit.application.control_service import ControlService
from diagit.application.service import AuditService
from diagit.application.watch_service import WatchRequest, WatchService


class NoopGitHub:
    pass


def test_local_watch_audits_selected_organization_and_prepares_plans(
    fleet: Path, tmp_path: Path
) -> None:
    repository = fleet / "example" / "demo"
    (repository / "client.py").write_text(
        'import requests\nendpoint = "https://openrouter.ai/api/v1"\n'
        "requests.post(endpoint)\n",
        encoding="utf-8",
    )
    subprocess.run(("git", "-C", str(repository), "add", "client.py"), check=True)
    subprocess.run(("git", "-C", str(repository), "commit", "-m", "consumer"), check=True)
    state = tmp_path / "state"
    audit = AuditService(state)
    control = ControlService(state, NoopGitHub())  # type: ignore[arg-type]

    result = WatchService(audit, control).run(
        WatchRequest(
            source="local",
            output_dir=tmp_path / "watch",
            root=fleet,
            layout="fleet",
            workers=1,
            organizations=("example",),
            codes=("OPENROUTER_APP_IDENTITY_MISSING",),
        )
    )

    assert result["status"] == "complete"
    assert result["cycle_count"] == 1
    assert result["new_plan_count"] == 1
    assert result["authority_required"] is True
    assert result["next_process"] == "diagit apply -> OneDev doctor/repair/validator"
    assert (tmp_path / "watch/cycle-000001/plans/example--demo.repair.json").is_file()
    control.close()
    audit.close()


def test_watch_rejects_unbounded_invalid_configuration(tmp_path: Path) -> None:
    state = tmp_path / "state"
    audit = AuditService(state)
    control = ControlService(state, NoopGitHub())  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="at least one organization"):
        WatchService(audit, control).run(
            WatchRequest(
                source="github",
                output_dir=tmp_path / "watch",
                root=tmp_path,
            )
        )
    with pytest.raises(ValueError, match="at least one second"):
        WatchService(audit, control).run(
            WatchRequest(
                source="local",
                output_dir=tmp_path / "watch",
                root=tmp_path,
                interval_seconds=0,
            )
        )
    control.close()
    audit.close()
