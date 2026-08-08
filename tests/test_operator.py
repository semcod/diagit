from __future__ import annotations

from io import StringIO
from pathlib import Path
from typing import Any

from diagit.messages import AuditFleet
from diagit.operator import OperatorScope, OperatorService, detect_scope


class FakeAudit:
    def __init__(self) -> None:
        self.command: object | None = None

    def execute(self, command: object, progress: Any = None) -> dict[str, object]:
        self.command = command
        progress(1, 1, "subactor/core")
        return {"repository_count": 1, "finding_count": 2}


class FakeControl:
    pass


def test_detect_scope_for_root_organization_and_repository(tmp_path: Path) -> None:
    root = tmp_path / "github"
    repository = root / "subactor" / "core"
    (repository / ".git").mkdir(parents=True)
    assert detect_scope(root, root) == OperatorScope(root.resolve(), ("subactor",))
    assert detect_scope(root / "subactor", root).organizations == ("subactor",)
    assert detect_scope(repository, root).organizations == ("subactor",)


def test_noninteractive_operator_runs_once_and_reports_progress(tmp_path: Path) -> None:
    audit = FakeAudit()
    output = StringIO()
    service = OperatorService(
        OperatorScope(tmp_path, ("subactor",)),
        tmp_path / "state",
        audit,  # type: ignore[arg-type]
        FakeControl(),  # type: ignore[arg-type]
        workers=2,
        input_stream=StringIO(""),
        output_stream=output,
    )
    assert service.run() == 0
    assert isinstance(audit.command, AuditFleet)
    assert audit.command.organizations == ("subactor",)
    assert "[audit] 1/1 subactor/core" in output.getvalue()
    assert "repositories=1 findings=2" in output.getvalue()
