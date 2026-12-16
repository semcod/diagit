"""Resolve a bounded read, then query the existing projection without replaying events."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from importlib import import_module
from pathlib import Path
from typing import Any

from diagit.application.service import AuditService
from diagit.ask import preview
from diagit.dsl import parse_dsl
from diagit.messages import Findings, FleetSummary, RepositoryReport


def _git(directory: Path, *args: str) -> str | None:
    try:
        process = subprocess.run(
            ["git", "-C", str(directory), "rev-parse", *args],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        return None
    return process.stdout.strip() if process.returncode == 0 else None


def _current() -> Path | None:
    common = _git(Path.cwd(), "--path-format=absolute", "--git-common-dir")
    if common and Path(common).name == ".git":
        return Path(common).parent.resolve()
    return None


def _resolve(prompt: str, allow_model: bool) -> dict[str, Any]:
    text = prompt.strip().casefold().removesuffix("?")
    if text in {"pokaż to repozytorium", "pokaz to repozytorium", "show this repository"}:
        root = _current()
        if not root:
            raise ValueError("Brak bieżącego repozytorium Git.")
        prompt = f"show repository {root.parent.name}/{root.name}"
    try:
        return preview(prompt)
    except ValueError as exc:
        if not allow_model or getattr(exc, "code", None) != "unknown_intent":
            raise
    # Neither repository IDs nor any findings go to the model.
    words = set(text.split())
    allowed = {
        "co",
        "jest",
        "do",
        "poprawy",
        "jak",
        "wygląda",
        "stan",
        "audytu",
        "wyniki",
        "błędy",
        "są",
        "problemy",
        "what",
        "needs",
        "fixing",
        "audit",
        "overview",
        "issues",
        "how",
        "is",
        "the",
        "fleet",
        "doing",
    }
    if not words or not words <= allowed or len(text) > 120 or not text.isprintable():
        raise ValueError("Nieznane zapytanie. Użyj 'pokaż problemy' lub 'pokaż podsumowanie'.")
    try:
        decision = import_module("apifit.decision")
        options = {
            "summary": "ogólny stan audytu, overall audit status",
            "findings": "problemy do poprawy, issues to fix",
            "reject": "unclear",
        }
        question = {"type": "choice", "instructions": "Select the requested audit view.", "criteria": options}
        answer = decision._request(
            {"model": decision.MODEL, "state": text, "questions": {"operation": question}}
        )
        choice = decision._verify(answer, options)
        phrase = {"summary": "show summary", "findings": "show findings"}[choice]
    except (ImportError, AttributeError, KeyError, ValueError) as exc:
        raise ValueError("Niepewny wybór widoku. Podaj 'pokaż problemy' lub 'pokaż podsumowanie'.") from exc
    return {**preview(phrase), "source": "d1:2b"}


def _freshness(repo: str, data: dict[str, Any]) -> dict[str, Any]:
    # Only inspect the caller's repository or an exact match under the workspace.
    current = _current()
    if current and f"{current.parent.name}/{current.name}" == repo:
        root = current
    else:
        workspace = (Path.home() / "github").resolve()
        root = (workspace / repo).resolve()
        if not root.is_relative_to(workspace) or str(root) != data.get("path"):
            return {"freshness": "unknown"}
    head = _git(root, "--verify", "HEAD") if (root / ".git").exists() else None
    reported = data.get("head_sha")
    if not head or not reported:
        return {"freshness": "unknown"}
    return {"local_head": head, "freshness": "same_commit" if head == reported else "stale"}


def _read(plan: dict[str, Any], state: Path) -> dict[str, Any]:
    message = parse_dsl(plan["dsl"])
    if not isinstance(message, (RepositoryReport, FleetSummary, Findings)):
        raise TypeError("Niedozwolona operacja.")
    if not (state.expanduser() / "projection.sqlite3").is_file():
        raise ValueError("Brak zapisanego audytu Diagit. Sprawdź --state-dir.")
    service = AuditService(state, read_only=True)
    try:
        data = service.query(message)
    finally:
        service.close()
    info: dict[str, Any] = {}
    if isinstance(message, RepositoryReport) and isinstance(data, dict):
        if data.get("repository_id") != plan["argv"][-1]:
            raise ValueError("Raport dotyczy innego repozytorium.")
        info = _freshness(plan["argv"][-1], data)
    return {**plan, **info, "executed": True, "data": data}


def _text(result: dict[str, Any]) -> str:
    if not result["executed"]:
        return " ".join(result["argv"]) + "\n" + str(result.get("explanation", result["dsl"]))
    data = result["data"]
    if data is None:
        return "Brak raportu dla " + str(result["argv"][-1])
    if isinstance(data, dict) and "repository_id" not in data:
        return (
            f"Audyt: {data['status']} · repozytoria: {data['repository_count']} · "
            f"problemy: {data['finding_count']}"
        )
    lines = []
    if isinstance(data, dict):
        lines.append(
            f"{data['repository_id']} · {data.get('branch')} · raport {data.get('head_sha', '')[:12]}"
        )
        if result["freshness"] == "stale":
            lines.append(f"Nieaktualny raport. Lokalny HEAD: {result['local_head'][:12]}.")
        elif result["freshness"] == "unknown":
            lines.append("Nie sprawdzono lokalnego HEAD.")
        data = data.get("findings", [])
    lines.append(f"Problemy w raporcie: {len(data)}")
    lines.extend(f"{row.get('severity')} {row.get('code')}  {row.get('message')}" for row in data)
    return "\n".join(lines)


def run(
    prompt: str,
    state: Path,
    *,
    preview_only: bool = False,
    explain: bool = False,
    as_json: bool = False,
    no_fallback: bool = False,
) -> int:
    try:
        result = _resolve(prompt, not (preview_only or no_fallback))
        if explain:
            result["explanation"] = (
                f"{result.get('source', 'ApiFit')} → {result['operation']}. "
                "Źródło: zapisany audyt. Nie odczytano danych."
            )
        elif not preview_only:
            result = _read(result, state)
    except (OSError, sqlite3.Error, ValueError, TypeError) as exc:
        print(f"diagit ask: {exc}", file=sys.stderr)
        return 2
    if as_json or (preview_only and not explain):
        print(json.dumps(result, ensure_ascii=False))
    else:
        text = _text(result)
        print("".join(c if c.isprintable() or c == "\n" else " " for c in text))
    return 4 if result["executed"] and result["data"] is None else 0
