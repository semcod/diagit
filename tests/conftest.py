from __future__ import annotations

import subprocess
from pathlib import Path

import pytest


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(("git", "-C", str(repo), *args), check=True, capture_output=True, text=True)
    return result.stdout.strip()


@pytest.fixture
def fleet(tmp_path: Path) -> Path:
    root = tmp_path / "github"
    repo = root / "example" / "demo"
    repo.mkdir(parents=True)
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.invalid")
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    (repo / "LICENSE").write_text("test\n", encoding="utf-8")
    (repo / "package.json").write_text('{"scripts":{"verify":"node --test"}}\n', encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "initial")
    git(repo, "remote", "add", "origin", "https://secret@example.invalid/example/demo.git")
    return root
