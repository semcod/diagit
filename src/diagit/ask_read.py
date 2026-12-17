"""Resolve a bounded read, then query the existing projection without replaying events."""

from __future__ import annotations

import json
import os
import shlex
import sqlite3
import subprocess
import sys
import tomllib
import urllib.request
from pathlib import Path
from typing import Any

from packaging.utils import canonicalize_name
from packaging.version import Version

from diagit.application.service import AuditService
from diagit.ask import preview
from diagit.dsl import parse_dsl
from diagit.infrastructure.release_probe import _locked_root_version
from diagit.messages import Findings, FleetSummary, RepositoryReport

_LOCK_DRIFT = "PYTHON_UV_LOCK_VERSION_DRIFT"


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


def _oqllm_origin() -> str:
    configured = os.environ.get("OQLLM_URL")
    if configured:
        origin = configured.rstrip("/")
        if origin != "https://api.oqllm.com":
            raise ValueError("OQLLM_URL must be https://api.oqllm.com")
        return origin
    config_dir = Path(os.environ.get("OQLLM_CONFIG_DIR") or Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "oqllm")
    try:
        credentials = json.loads((config_dir / "credentials.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        credentials = {}
    api = credentials.get("api") if isinstance(credentials, dict) else None
    return api.rstrip("/") if isinstance(api, str) and api else "https://api.oqllm.com"


def _oqllm_key() -> str:
    explicit = os.environ.get("OQLLM_API_KEY")
    if explicit:
        return explicit
    config_dir = Path(os.environ.get("OQLLM_CONFIG_DIR") or Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "oqllm")
    try:
        credentials = json.loads((config_dir / "credentials.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        credentials = {}
    key = credentials.get("api_key") if isinstance(credentials, dict) else None
    if not isinstance(key, str) or not key:
        raise ValueError("OQLLM_API_KEY or ~/.config/oqllm/credentials.json is required")
    return key


def _decision_request(text: str, options: dict[str, str]) -> str:
    origin = _oqllm_origin()
    if origin != "https://api.oqllm.com":
        raise ValueError("OQLLM decision origin must be https://api.oqllm.com")
    body = {
        "model": "d1:2b",
        "offline": True,
        "state": {"request": text},
        "questions": [{
            "id": "operation",
            "type": "choice",
            "question": "Select the requested audit view.",
            "options": options,
        }],
    }
    request = urllib.request.Request(
        origin + "/v1/decide",
        data=json.dumps(body).encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + _oqllm_key(),
        },
    )
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args: Any, **kwargs: Any) -> Any:
            return None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(request, timeout=12) as response:
        raw = response.read(65537)
    if len(raw) > 65536:
        raise ValueError("invalid decision response")
    reply = json.loads(raw)
    if not isinstance(reply, dict) or reply.get("model") != "d1:2b" or reply.get("error"):
        raise ValueError("unexpected decision model")
    answers = reply.get("answers")
    answer = answers.get("operation") if isinstance(answers, dict) else None
    if isinstance(answer, dict):
        answer = answer.get("choice")
    if not isinstance(answer, str) or answer not in options:
        raise ValueError("invalid decision")
    return answer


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
        options = {
            "summary": "ogólny stan audytu, overall audit status",
            "findings": "problemy do poprawy, issues to fix",
            "reject": "unclear",
        }
        choice = _decision_request(text, options)
        if choice not in {"summary", "findings"}:
            raise ValueError("unclear decision")
        phrase = {"summary": "show summary", "findings": "show findings"}[choice]
    except (KeyError, OSError, ValueError) as exc:
        raise ValueError("Niepewny wybór widoku. Podaj 'pokaż problemy' lub 'pokaż podsumowanie'.") from exc
    return {**preview(phrase), "source": "d1:2b"}


def _lock_check(root: Path, data: dict[str, Any]) -> dict[str, Any] | None:
    """Recheck only the reported root package, without starting an audit or invoking uv."""
    for row in data.get("findings", []):
        if row.get("code") == _LOCK_DRIFT:
            package = row.get("evidence", {}).get("package")
            break
    else:
        return None
    if not isinstance(package, str) or not package:
        return None
    try:
        for filename, limit in (("pyproject.toml", 1024**2), ("uv.lock", 16 * 1024**2)):
            path = root / filename
            if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
                return None
        with (root / "pyproject.toml").open("rb") as stream:
            project = tomllib.load(stream).get("project")
        if not isinstance(project, dict):
            return None
        name, declared = project.get("name"), project.get("version")
        if not isinstance(name, str) or canonicalize_name(name) != canonicalize_name(package):
            return None
        locked = _locked_root_version(root, name)
        if not locked or not isinstance(declared, str):
            return None
        matches = Version(declared) == Version(locked)
    except (OSError, ValueError, RecursionError):
        return None
    return {"pyproject": declared.strip(), "uv.lock": locked.strip(), "matches": matches}


def _freshness(repo: str, data: dict[str, Any]) -> dict[str, Any]:
    # Only inspect the caller's repository or an exact match under the workspace.
    current = _current()
    if current and f"{current.parent.name}/{current.name}" == repo:
        root = current
    else:
        workspace = (Path.home() / "github").resolve()
        root = (workspace / repo).resolve()
        if root != workspace / repo or not root.is_relative_to(workspace):
            return {"freshness": "unknown"}
    if str(root) != data.get("path"):
        return {"freshness": "unknown"}
    head = _git(root, "--verify", "HEAD") if (root / ".git").exists() else None
    reported = data.get("head_sha")
    if not head or not reported:
        return {"freshness": "unknown"}
    if head == reported:
        return {"local_head": head, "freshness": "same_commit"}
    info: dict[str, Any] = {"local_head": head, "freshness": "stale"}
    check = _lock_check(root, data)
    if check and head == _git(root, "--verify", "HEAD"):
        info["local_lock_check"] = check
    return info


def _read(plan: dict[str, Any], state: Path) -> dict[str, Any]:
    message = parse_dsl(plan["dsl"])
    if not isinstance(message, (RepositoryReport, FleetSummary, Findings)):
        raise TypeError("Niedozwolona operacja.")
    if not (state.expanduser() / "projection.sqlite3").is_file():
        raise ValueError("Brak zapisanego audytu Diagit. Sprawdź --state-dir.")
    service = AuditService(state, read_only=True)
    info: dict[str, Any] = {}
    try:
        # Pin the page and its count to the same run if a new audit finishes mid-query.
        service.projection.connection.execute("BEGIN")
        data: dict[str, Any] | list[dict[str, Any]] | None
        if isinstance(message, RepositoryReport):
            data = service.projection.repository(message.repository_id, include_audit=True)
        else:
            data = service.query(message)
        if isinstance(message, Findings) and isinstance(data, list):
            total = service.projection.findings_total(message.code, message.severity)
            end = message.offset + len(data)
            info["findings_total"] = total
            info["findings_next_offset"] = end if end < total else None
    finally:
        service.close()
    if isinstance(message, RepositoryReport) and isinstance(data, dict):
        if data.get("repository_id") != plan["argv"][-1]:
            raise ValueError("Raport dotyczy innego repozytorium.")
        info = _freshness(plan["argv"][-1], data)
        audit = data.pop("audit")
        info["audit"] = {
            "source": "diagit.audit_projection",
            "run_id": audit["run_id"],
            "completed_at": audit["completed_at"],
            "head": data.get("head_sha"),
        }
        info["recheck_argv"] = [
            "diagit", "--state-dir", str(state.expanduser().resolve()), "audit",
            "--root", audit["root"], f"--repository={message.repository_id}", "--workers", "1",
        ]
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
            if check := result.get("local_lock_check"):
                status = "wersje zgodne" if check["matches"] else "wersje różne"
                lines.append(
                    f"Lokalnie: pyproject.toml {check['pyproject']} · uv.lock {check['uv.lock']} · {status}."
                )
        elif result["freshness"] == "unknown":
            lines.append("Nie sprawdzono lokalnego HEAD.")
        if audit := result.get("audit"):
            lines.append(f"Zapisano audyt {audit['run_id']} o {audit['completed_at']}.")
        if result["freshness"] != "same_commit" and result.get("recheck_argv"):
            lines.append("Ponów audyt poleceniem " + shlex.join(result["recheck_argv"]))
        data = data.get("findings", [])
        label = (
            "Problemy w historycznym raporcie" if result["freshness"] == "stale" else "Problemy w raporcie"
        )
        lines.append(f"{label}: {len(data)}")
    else:
        lines.append(f"Ostatni audyt · pokazano {len(data)} z {result['findings_total']} wyników")
    for row in data:
        if row.get("code") == _LOCK_DRIFT and result.get("local_lock_check", {}).get("matches"):
            lines.append(f"{_LOCK_DRIFT} · różnica wersji nie występuje w lokalnych plikach.")
            continue
        prefix = f"{row['repository_id']} · " if "repository_id" in row else ""
        lines.append(f"{prefix}{row.get('severity')} {row.get('code')}  {row.get('message')}")
    if result.get("findings_next_offset") is not None:
        lines.append(f"Następna strona: diagit query findings --offset {result['findings_next_offset']}")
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
            scope = {
                "diagit.query.findings": "Problemy ze wszystkich repozytoriów ostatniego audytu.",
                "diagit.query.summary": "Podsumowanie ostatniego audytu.",
                "diagit.query.repo": "Ostatni zapisany raport wskazanego repozytorium.",
            }[result["operation"]]
            flags = "--explain i --preview" if preview_only else "--explain"
            result["explanation"] = (
                f"{result.get('source', 'ApiFit')} → {result['operation']}. "
                f"{scope} Nie odczytano danych. Aby wyświetlić wyniki, pomiń {flags}."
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
