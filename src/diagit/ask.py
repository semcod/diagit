"""Translate bounded read requests into matching CLI and Diagit DSL previews."""

from __future__ import annotations

import argparse
import json
import sys
from importlib import import_module
from typing import Any

from diagit.dsl import parse_dsl
from diagit.messages import Findings, FleetSummary, RepositoryReport

_QUERIES = {
    "summary": ("pokaż podsumowanie", "show summary"),
    "findings": ("pokaż problemy", "show findings"),
    "repo": ("pokaż repozytorium {repo}", "show repository {repo}"),
}


def registry() -> dict[str, Any]:
    """Only queries supported by both the CLI and the fenced grammar."""
    return {
        "schema": "wellmanifest.api-registry/v1",
        "version": "1.0.0",
        "services": [{"id": "diagit", "name": "Diagit", "protocol": "cli"}],
        "endpoints": [
            {
                "id": f"diagit.query.{name}",
                "service": "diagit",
                "title": name,
                "protocol": "cli",
                "readOnly": True,
                "effects": ["read"],
                "requiresConfirmation": False,
                "cli": {
                    "binary": "diagit",
                    "commandTemplate": f"diagit query {name}" + (" {repo}" if name == "repo" else ""),
                },
                "parameters": (
                    [{"name": "repo", "location": "arg", "type": "string", "required": True}]
                    if name == "repo"
                    else []
                ),
                "nlIntents": [{"lang": "pl", "phrases": [pl]}, {"lang": "en", "phrases": [en]}],
            }
            for name, (pl, en) in _QUERIES.items()
        ],
    }


def preview(prompt: str) -> dict[str, Any]:
    try:
        api = import_module("apifit.ask")
    except ModuleNotFoundError as exc:
        if exc.name not in ("apifit", "apifit.ask"):
            raise
        raise ValueError("ask requires the optional ApiFit wheel (tests/apifit/requirements.txt)") from exc

    result = api.ask(prompt, registry())
    invalid = "Invalid ApiFit query preview"
    if (
        not isinstance(result, dict)
        or result.get("schema") != "apifit/ask/v1"
        or result.get("executed") is not False
    ):
        raise ValueError(invalid)
    operation = result.get("operation")
    message: FleetSummary | Findings | RepositoryReport
    if operation == "diagit.query.summary":
        argv, statement, message = ["diagit", "query", "summary"], "QUERY SUMMARY", FleetSummary()
    elif operation == "diagit.query.findings":
        argv = ["diagit", "query", "findings"]
        statement, message = 'QUERY FINDINGS CODE "*" SEVERITY "*" LIMIT 100 OFFSET 0', Findings()
    elif operation == "diagit.query.repo":
        repo = prompt.strip().removesuffix("?").split()[-1]
        argv = ["diagit", "query", "repo", repo]
        statement = "QUERY REPOSITORY ID " + json.dumps(repo)
        message = RepositoryReport(repo)
    else:
        raise ValueError(invalid)

    dsl = f"```diagitdsl\n{statement}\n```"
    if result.get("argv") != argv or parse_dsl(dsl) != message:
        raise ValueError(invalid)
    return {
        "schema": "diagit.ask/v1",
        "operation": operation,
        "argv": argv,
        "dsl": dsl,
        "executed": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prompt", help="e.g. show summary or pokaż repozytorium semcod/diagit")
    try:
        result = preview(parser.parse_args(argv).prompt)
    except ValueError as exc:
        print(f"diagit ask: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
