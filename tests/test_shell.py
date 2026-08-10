from __future__ import annotations

from pathlib import Path

from diagit.application.service import AuditService
from diagit.shell import execute_shell_statement


def test_shell_statement_uses_the_dsl_and_cqrs_projection(tmp_path: Path) -> None:
    service = AuditService(tmp_path / "state")
    try:
        result = execute_shell_statement(service, "QUERY SUMMARY")
    finally:
        service.close()
    assert isinstance(result, dict)
    assert result["status"] == "empty"
