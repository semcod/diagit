"""Bounded, read-only probes of local Git repositories."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from diagit.domain import derive_findings
from diagit.v1 import audit_pb2

_CREDENTIALS = re.compile(r"(?P<scheme>://)[^/@]+@")
_README_NAMES = ("README", "README.md", "README.rst", "README.txt")
_LICENSE_NAMES = ("LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING", "COPYING.md")


class GitProbeError(RuntimeError):
    """A repository could not be observed safely."""


def discover_repositories(root: Path, organizations: tuple[str, ...] = ()) -> list[Path]:
    """Discover exactly ROOT/owner/repository Git worktrees."""
    root = root.expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"audit root is not a directory: {root}")
    allowed = set(organizations)
    return sorted(
        candidate
        for owner in root.iterdir()
        if owner.is_dir()
        and not owner.is_symlink()
        and not owner.name.startswith(".")
        and (not allowed or owner.name in allowed)
        for candidate in owner.iterdir()
        if candidate.is_dir() and not candidate.is_symlink() and (candidate / ".git").exists()
    )


def _git(repo: Path, *args: str, allow_failure: bool = False) -> str:
    result = subprocess.run(
        ("git", "-C", str(repo), *args),
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    )
    if result.returncode and not allow_failure:
        detail = result.stderr.strip()[:500] or f"exit {result.returncode}"
        raise GitProbeError(f"git {' '.join(args)} failed for {repo}: {detail}")
    return result.stdout.strip() if result.returncode == 0 else ""


def _has_local_verify(repo: Path) -> bool:
    if (repo / "scripts" / "verify").exists() or (repo / "scripts" / "verify.sh").exists():
        return True
    package_json = repo / "package.json"
    if package_json.is_file():
        try:
            scripts = json.loads(package_json.read_text(encoding="utf-8")).get("scripts", {})
            if isinstance(scripts, dict) and "verify" in scripts:
                return True
        except (OSError, UnicodeError, json.JSONDecodeError):
            pass
    pyproject = repo / "pyproject.toml"
    if pyproject.is_file():
        try:
            text = pyproject.read_text(encoding="utf-8")
            if re.search(r"(?m)^\s*(?:diagit\s+)?verify\s*=", text):
                return True
        except (OSError, UnicodeError):
            pass
    makefile = repo / "Makefile"
    if makefile.is_file():
        try:
            if re.search(r"(?m)^verify\s*:", makefile.read_text(encoding="utf-8")):
                return True
        except (OSError, UnicodeError):
            pass
    return False


def _traits(repo: Path) -> list[str]:
    markers = {
        "node": ("package.json",),
        "python": ("pyproject.toml", "setup.py", "requirements.txt"),
        "rust": ("Cargo.toml",),
        "go": ("go.mod",),
        "java": ("pom.xml", "build.gradle", "build.gradle.kts"),
        "docker": ("Dockerfile", "docker-compose.yml", "compose.yml"),
    }
    return [trait for trait, names in markers.items() if any((repo / name).exists() for name in names)]


def inspect_repository(repo: Path, root: Path) -> audit_pb2.RepositorySnapshot:
    """Create a local snapshot without mutating the repository or contacting remotes."""
    root = root.expanduser().resolve()
    repo = repo.absolute()
    relative = repo.relative_to(root)
    repository_id = "/".join(relative.parts)
    status_lines = _git(repo, "status", "--porcelain=v1", "--untracked-files=normal").splitlines()
    changed = sum(1 for line in status_lines if not line.startswith("??"))
    untracked = sum(1 for line in status_lines if line.startswith("??"))
    head = _git(repo, "rev-parse", "HEAD", allow_failure=True)
    branch = _git(repo, "symbolic-ref", "--short", "HEAD", allow_failure=True)
    if head and not branch:
        branch = "HEAD"
    upstream = _git(
        repo, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}", allow_failure=True
    )
    ahead = behind = 0
    if upstream:
        counts = _git(repo, "rev-list", "--left-right", "--count", f"HEAD...{upstream}", allow_failure=True)
        if counts:
            ahead, behind = (int(value) for value in counts.split())
    remote = _git(repo, "remote", "get-url", "origin", allow_failure=True)
    remote = _CREDENTIALS.sub(r"\g<scheme>***@", remote)
    last_commit = _git(repo, "log", "-1", "--format=%ct", allow_failure=True)
    workflow_dir = repo / ".github" / "workflows"
    workflow_count = (
        sum(1 for path in workflow_dir.glob("*.*ml") if path.is_file()) if workflow_dir.is_dir() else 0
    )
    snapshot = audit_pb2.RepositorySnapshot(
        repository_id=repository_id,
        path=str(repo),
        branch=branch,
        head_sha=head,
        upstream=upstream,
        remote_url=remote,
        dirty=bool(status_lines),
        changed_files=changed,
        untracked_files=untracked,
        ahead=ahead,
        behind=behind,
        last_commit_unix=int(last_commit or 0),
        traits=_traits(repo),
        workflow_count=workflow_count,
        has_local_verify=_has_local_verify(repo),
        has_readme=any((repo / name).is_file() for name in _README_NAMES),
        has_license=any((repo / name).is_file() for name in _LICENSE_NAMES),
    )
    snapshot.findings.extend(derive_findings(snapshot))
    return snapshot
