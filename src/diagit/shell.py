"""Interactive shell facade over the same GBNF-constrained CQRS dispatcher."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from diagit.application.service import AuditService
from diagit.dsl import DslError, dispatch_dsl, grammar_text, parse_dsl


def execute_shell_statement(
    service: AuditService, statement: str
) -> dict[str, Any] | list[dict[str, Any]] | None:
    source = statement if statement.startswith("```diagitdsl\n") else f"```diagitdsl\n{statement}\n```"
    return dispatch_dsl(service, parse_dsl(source))


def run_shell(state_dir: Path) -> int:
    service = AuditService(state_dir)
    try:
        while True:
            try:
                statement = input("diagit> ").strip()
            except EOFError:
                return 0
            if not statement:
                continue
            if statement.lower() in {"exit", "quit", "q"}:
                return 0
            if statement.upper() == "GRAMMAR":
                print(grammar_text(), end="")
                continue
            try:
                result = execute_shell_statement(service, statement)
                payload: object = {"status": "not_found"} if result is None else result
                print(json.dumps(payload, indent=2, sort_keys=True))
            except DslError as exc:
                print(
                    json.dumps(
                        {"schema": "diagit.error/v1", "code": exc.code, "detail": str(exc)},
                        sort_keys=True,
                    )
                )
            except ValueError as exc:
                print(
                    json.dumps(
                        {
                            "schema": "diagit.error/v1",
                            "code": "DIAGIT-REQUEST-INVALID",
                            "detail": str(exc),
                        },
                        sort_keys=True,
                    )
                )
    finally:
        service.close()
