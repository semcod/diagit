"""Read-only release configuration and public registry probes."""

from __future__ import annotations

import json
import re
import subprocess
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from packaging.version import InvalidVersion, Version

from diagit.domain import finding
from diagit.v1 import audit_pb2

_REQUEST_TIMEOUT_SECONDS = 10


@dataclass(frozen=True)
class GoalReleasePolicy:
    publishing_enabled: bool | None
    node_publish_enabled: bool | None
    registries: tuple[str, ...]
    tag_enabled: bool | None
    tag_prefix: str


def _yaml_block(text: str, key: str, indent: int) -> str:
    lines = text.splitlines()
    marker = re.compile(rf"^{' ' * indent}{re.escape(key)}:\s*(?:#.*)?$")
    for index, line in enumerate(lines):
        if not marker.match(line):
            continue
        body: list[str] = []
        for candidate in lines[index + 1 :]:
            stripped = candidate.strip()
            leading = len(candidate) - len(candidate.lstrip(" "))
            if stripped and not stripped.startswith("#") and leading <= indent:
                break
            body.append(candidate)
        return "\n".join(body)
    return ""


def _yaml_bool(block: str, key: str, indent: int) -> bool | None:
    match = re.search(rf"(?m)^{' ' * indent}{re.escape(key)}:\s*(true|false)\s*(?:#.*)?$", block)
    return None if not match else match.group(1) == "true"


def _yaml_scalar(block: str, key: str, indent: int, default: str) -> str:
    match = re.search(rf"(?m)^{' ' * indent}{re.escape(key)}:\s*([^#\n]+?)\s*(?:#.*)?$", block)
    if not match:
        return default
    return match.group(1).strip().strip("'\"") or default


def _goal_policy(path: Path) -> GoalReleasePolicy | None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    publishing = _yaml_block(text, "publishing", 0)
    strategies = _yaml_block(text, "strategies", 0)
    node = _yaml_block(strategies, "nodejs", 2)
    git = _yaml_block(text, "git", 0)
    tag = _yaml_block(git, "tag", 2)
    registries = tuple(
        match.group(1)
        for match in re.finditer(r"(?m)^\s*-\s*([A-Za-z0-9_-]+)\s*(?:#.*)?$", publishing)
    )
    return GoalReleasePolicy(
        publishing_enabled=_yaml_bool(publishing, "enabled", 2),
        node_publish_enabled=_yaml_bool(node, "publish_enabled", 4),
        registries=registries,
        tag_enabled=_yaml_bool(tag, "enabled", 4),
        tag_prefix=_yaml_scalar(tag, "prefix", 4, "v"),
    )


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ("git", "-C", str(repo), *args),
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    )
    return result.stdout.strip() if result.returncode == 0 else ""


def derive_release_findings(repo: Path, head_sha: str) -> list[audit_pb2.Finding]:
    """Classify local release posture without contacting a registry or remote."""
    package_path = repo / "package.json"
    goal_path = repo / "goal.yaml"
    if not package_path.is_file() or not goal_path.is_file():
        return []
    try:
        package = json.loads(package_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return []
    if not isinstance(package, dict):
        return []
    policy = _goal_policy(goal_path)
    if policy is None:
        return []
    publish_requested = policy.publishing_enabled is True and policy.node_publish_enabled is not False
    is_private = package.get("private") is True
    results: list[audit_pb2.Finding] = []
    if publish_requested and is_private:
        results.append(
            finding(
                "PRIVATE_NODE_PACKAGE_PUBLISH_ENABLED",
                evidence={"package": str(package.get("name", "")), "goal": "goal.yaml"},
            )
        )
    if publish_requested and policy.registries and "npm" not in policy.registries:
        results.append(
            finding(
                "NODE_PUBLISH_REGISTRY_MISMATCH",
                evidence={"registries": ",".join(policy.registries), "expected": "npm"},
            )
        )
    files = package.get("files")
    has_files_allowlist = isinstance(files, list) and bool(files)
    if publish_requested and not is_private and not has_files_allowlist and not (repo / ".npmignore").is_file():
        results.append(
            finding(
                "NPM_PACKAGE_UNBOUNDED_FILES",
                evidence={"package": str(package.get("name", "")), "manifest": "package.json"},
            )
        )
    version = package.get("version")
    if policy.tag_enabled is True and isinstance(version, str) and version.strip():
        expected_tag = f"{policy.tag_prefix}{version.strip()}"
        tag_sha = _git(repo, "rev-list", "-n", "1", expected_tag)
        if not tag_sha:
            results.append(
                finding(
                    "PACKAGE_VERSION_UNTAGGED",
                    evidence={"version": version.strip(), "expected_tag": expected_tag},
                )
            )
        elif head_sha and tag_sha != head_sha:
            results.append(
                finding(
                    "PACKAGE_VERSION_TAG_NOT_AT_HEAD",
                    evidence={"tag": expected_tag, "tag_sha": tag_sha, "head_sha": head_sha},
                )
            )
    return results


@dataclass(frozen=True)
class PackageCandidate:
    ecosystem: str
    name: str
    version: str


def _python_version(repo: Path, project: dict[str, object]) -> str:
    version = project.get("version")
    if isinstance(version, str) and version.strip():
        return version.strip()
    for name in ("VERSION", "version.txt"):
        try:
            value = (repo / name).read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            continue
        if value:
            return value
    return ""


def package_candidates(repo: Path) -> list[PackageCandidate]:
    """Return public package manifests; explicitly private Node packages are excluded."""
    candidates: list[PackageCandidate] = []
    package_path = repo / "package.json"
    if package_path.is_file():
        try:
            package = json.loads(package_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            package = None
        if isinstance(package, dict) and package.get("private") is not True:
            name = package.get("name")
            version = package.get("version")
            if isinstance(name, str) and name and isinstance(version, str) and version:
                candidates.append(PackageCandidate("npm", name, version))

    pyproject_path = repo / "pyproject.toml"
    if pyproject_path.is_file():
        try:
            document = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, tomllib.TOMLDecodeError):
            document = {}
        project = document.get("project") if isinstance(document, dict) else None
        if isinstance(project, dict):
            name = project.get("name")
            version = _python_version(repo, project)
            if isinstance(name, str) and name and version:
                candidates.append(PackageCandidate("pypi", name, version))
    return candidates


def _registry_version(candidate: PackageCandidate) -> tuple[str, str]:
    encoded = urllib.parse.quote(candidate.name, safe="")
    url = (
        f"https://registry.npmjs.org/{encoded}/latest"
        if candidate.ecosystem == "npm"
        else f"https://pypi.org/pypi/{encoded}/json"
    )
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "Cache-Control": "no-cache",
            "User-Agent": "diagit",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=_REQUEST_TIMEOUT_SECONDS) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return "missing", ""
        return "unavailable", f"http_{error.code}"
    except (OSError, TimeoutError, json.JSONDecodeError) as error:
        return "unavailable", type(error).__name__
    version = (
        payload.get("version")
        if candidate.ecosystem == "npm"
        else payload.get("info", {}).get("version")
    )
    return ("published", str(version)) if version else ("unavailable", "missing_version")


def _version_key(value: str) -> tuple[tuple[int, object], ...]:
    parts = re.split(r"[.+-]", value)
    return tuple((0, int(part)) if part.isdigit() else (1, part.lower()) for part in parts)


def _compare_versions(left: str, right: str) -> int:
    """Compare published versions with PEP 440 semantics and a stable fallback."""
    try:
        left_version = Version(left)
        right_version = Version(right)
    except InvalidVersion:
        left_fallback = _version_key(left)
        right_fallback = _version_key(right)
        return (left_fallback > right_fallback) - (left_fallback < right_fallback)
    return int((left_version > right_version) - (left_version < right_version))


def derive_registry_findings(repo: Path) -> list[audit_pb2.Finding]:
    """Compare public package manifests with npm and PyPI without mutating either side."""
    results: list[audit_pb2.Finding] = []
    for candidate in package_candidates(repo):
        status, registry_version = _registry_version(candidate)
        evidence = {
            "ecosystem": candidate.ecosystem,
            "package": candidate.name,
            "local_version": candidate.version,
        }
        if status == "missing":
            results.append(finding("PACKAGE_NOT_PUBLISHED", evidence=evidence))
        elif status == "unavailable":
            results.append(
                finding(
                    "PACKAGE_REGISTRY_UNAVAILABLE",
                    evidence={**evidence, "detail": registry_version},
                )
            )
        elif registry_version != candidate.version:
            code = (
                "PACKAGE_REGISTRY_VERSION_BEHIND"
                if _compare_versions(candidate.version, registry_version) > 0
                else "PACKAGE_LOCAL_VERSION_BEHIND_REGISTRY"
            )
            results.append(
                finding(code, evidence={**evidence, "registry_version": registry_version})
            )
    return results
