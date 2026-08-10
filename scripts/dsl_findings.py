#!/usr/bin/env python3
"""Emit revision-bound Wellmanifest evidence for Diagit's security boundary."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


def _run(argv: list[str], root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, cwd=root, text=True, capture_output=True, check=False)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = args.root.resolve()
    revision_result = _run(["git", "rev-parse", "HEAD"], root)
    revision = revision_result.stdout.strip()
    tests = _run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "tests/test_event_store.py",
            "tests/test_dsl.py",
            "tests/test_api.py",
            "tests/test_shell.py",
        ],
        root,
    )
    evaluable = revision_result.returncode == 0 and len(revision) == 40 and tests.returncode == 0
    failure = None
    if not evaluable:
        detail = (tests.stderr or tests.stdout or revision_result.stderr).strip()
        failure = detail[-2000:] or "security conformance checks could not be evaluated"
    report = {
        "schema": "wellmanifest.dsl/findings/v1",
        "producer": {
            "id": "subactor.diagit.security-tests",
            "version": "1.0.0",
            "adapter": "scripts/dsl_findings.py",
        },
        "subject": {
            "repository": "https://github.com/subactor/diagit",
            "revision": revision if len(revision) == 40 else "0" * 40,
            "manifest": "dsl-manifest.json",
        },
        "evaluable": evaluable,
        "failureReason": failure,
        "findings": [],
    }
    output = args.output if args.output.is_absolute() else root / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return 0 if evaluable else 1


if __name__ == "__main__":
    raise SystemExit(main())
