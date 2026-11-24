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

from packaging.utils import canonicalize_name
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


def _version_identity(value: str) -> Version | str:
    try:
        return Version(value)
    except InvalidVersion:
        return value


def _read_python_version_file(path: Path) -> str:
    try:
        with path.open(encoding="utf-8") as stream:
            value = stream.read(4097)
    except (OSError, UnicodeError):
        return ""
    if len(value) > 4096:
        return ""
    value = value.strip()
    return value if isinstance(_version_identity(value), Version) else ""


def _locked_root_version(repo: Path, name: str) -> str | None:
    """Read the local project's version, excluding registry and workspace dependencies."""
    try:
        with (repo / "uv.lock").open("rb") as stream:
            packages = tomllib.load(stream).get("package")
    except (OSError, UnicodeError, tomllib.TOMLDecodeError):
        return None
    if not isinstance(packages, list):
        return None
    normalized = canonicalize_name(name)
    for package in packages:
        if not isinstance(package, dict) or not isinstance(package.get("name"), str):
            continue
        if package.get("source") not in ({"editable": "."}, {"virtual": "."}):
            continue
        if canonicalize_name(package["name"]) == normalized:
            value = package.get("version")
            return value if isinstance(value, str) and value else None
    return None


def _derive_python_release_findings(
    repo: Path, head_sha: str, policy: GoalReleasePolicy | None
) -> list[audit_pb2.Finding]:
    pyproject_path = repo / "pyproject.toml"
    if not pyproject_path.is_file():
        return []
    try:
        document = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError):
        return []
    project = document.get("project") if isinstance(document, dict) else None
    if not isinstance(project, dict):
        return []

    pkg_name = str(project.get("name") or repo.name).strip()
    pyproject_ver = str(project.get("version") or "").strip()
    version_file_ver = _read_python_version_file(repo / "VERSION")

    init_versions: dict[str, str] = {}
    for init_p in list(repo.glob("*/__init__.py")) + list(repo.glob("src/*/__init__.py")):
        if not init_p.is_file():
            continue
        try:
            txt = init_p.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        m = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', txt, re.MULTILINE)
        if m:
            val = m.group(1).strip()
            if val and val not in {"unknown", "0.0.0+local"}:
                init_versions[str(init_p.relative_to(repo))] = val

    results: list[audit_pb2.Finding] = []
    if pyproject_ver and isinstance(project.get("name"), str):
        locked = _locked_root_version(repo, pkg_name)
        if locked and _version_identity(locked) != _version_identity(pyproject_ver):
            results.append(finding("PYTHON_UV_LOCK_VERSION_DRIFT", evidence={
                "package": pkg_name, "pyproject": pyproject_ver, "uv.lock": locked,
            }))
    gov_check = repo / ".governance" / "governance_check.py"
    has_workstream_split = (
        gov_check.is_file()
        and "GOV-WORKSTREAM-003" in gov_check.read_text(encoding="utf-8", errors="ignore")
        and "GOV-VERSION-001" not in gov_check.read_text(encoding="utf-8", errors="ignore")
    )
    if has_workstream_split:
        declared_versions = {v for v in (pyproject_ver, version_file_ver) if v}
    else:
        declared_versions = {
            v for v in (pyproject_ver, version_file_ver, *init_versions.values()) if v
        }
    if len({_version_identity(value) for value in declared_versions}) > 1:
        evidence: dict[str, str] = {"package": pkg_name}
        if pyproject_ver:
            evidence["pyproject"] = pyproject_ver
        if version_file_ver:
            evidence["version_file"] = version_file_ver
        for rel_init, iv in sorted(init_versions.items()):
            evidence[rel_init] = iv
        results.append(finding("PYTHON_VERSION_FILES_DESYNC", evidence=evidence))

    deps = project.get("dependencies")
    if isinstance(deps, list):
        git_deps = [str(d).strip() for d in deps if isinstance(d, str) and "@ git+" in d]
        if git_deps:
            results.append(
                finding(
                    "PYPI_DIRECT_GIT_DEPENDENCY",
                    evidence={"package": pkg_name, "dependencies": ";".join(git_deps)},
                )
            )

    effective_ver = pyproject_ver or version_file_ver
    tag_prefix = policy.tag_prefix if policy is not None else "v"
    if effective_ver:
        expected_tag = f"{tag_prefix}{effective_ver}"
        tag_sha = _git(repo, "rev-list", "-n", "1", expected_tag)
        if tag_sha and head_sha and tag_sha != head_sha:
            diff_out = _git(repo, "diff", "--name-only", f"{expected_tag}..HEAD")
            non_src_prefixes = (
                "tests/",
                "test/",
                "docs/",
                "project/",
                ".governance/",
                ".github/",
                ".subactor/",
                ".planfile/",
            )
            src_files = [
                f
                for f in diff_out.splitlines()
                if f.strip()
                and not f.startswith(non_src_prefixes)
                and (f.endswith((".py", ".rs", ".c", ".cpp")) or f in {"pyproject.toml", "Cargo.toml"})
            ]
            if src_files:
                results.append(
                    finding(
                        "PACKAGE_UNRELEASED_SOURCE_COMMITS",
                        evidence={
                            "package": pkg_name,
                            "tag": expected_tag,
                            "changed_source_files": str(len(src_files)),
                        },
                    )
                )
    return results


def derive_release_findings(repo: Path, head_sha: str) -> list[audit_pb2.Finding]:
    """Classify local release posture without contacting a registry or remote."""
    package_path = repo / "package.json"
    goal_path = repo / "goal.yaml"
    policy = _goal_policy(goal_path) if goal_path.is_file() else None
    results: list[audit_pb2.Finding] = []

    if package_path.is_file() and policy is not None:
        try:
            package = json.loads(package_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            package = None
        if isinstance(package, dict):
            publish_requested = (
                policy.publishing_enabled is True and policy.node_publish_enabled is not False
            )
            is_private = package.get("private") is True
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
            if (
                publish_requested
                and not is_private
                and not has_files_allowlist
                and not (repo / ".npmignore").is_file()
            ):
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

    results.extend(_derive_python_release_findings(repo, head_sha, policy))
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
        value = _read_python_version_file(repo / name)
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
    return (left_version > right_version) - (left_version < right_version)


def bump_patch_version(version_str: str) -> str:
    """Increment the final numeric segment of a semantic version string."""
    parts = version_str.strip().split(".")
    if parts and parts[-1].isdigit():
        parts[-1] = str(int(parts[-1]) + 1)
        return ".".join(parts)
    return "0.1.1"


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
            if candidate.ecosystem == "pypi" and _version_identity(candidate.version) == _version_identity(registry_version):
                continue
            code = (
                "PACKAGE_REGISTRY_VERSION_BEHIND"
                if _compare_versions(candidate.version, registry_version) > 0
                else "PACKAGE_LOCAL_VERSION_BEHIND_REGISTRY"
            )
            results.append(
                finding(code, evidence={**evidence, "registry_version": registry_version})
            )
    return results


def inspect_release_remediation_plan(repo: Path, *, check_registry: bool = True) -> dict[str, object]:
    """Produce a structured remediation plan for package version/registry/release drift."""
    head_sha = _git(repo, "rev-parse", "HEAD")
    local_findings = derive_release_findings(repo, head_sha)
    reg_findings = derive_registry_findings(repo) if check_registry else []
    all_findings = [*local_findings, *reg_findings]
    candidates = package_candidates(repo)
    py_candidate = next((c for c in candidates if c.ecosystem == "pypi"), None)
    pkg_name = py_candidate.name if py_candidate else repo.name
    local_ver = py_candidate.version if py_candidate else "0.1.0"
    reg_ver = ""
    for f in reg_findings:
        if f.evidence.get("registry_version"):
            reg_ver = f.evidence["registry_version"]
            break

    base_ver = local_ver
    if reg_ver and _compare_versions(reg_ver, local_ver) > 0:
        base_ver = reg_ver

    codes = [f.code for f in all_findings]
    needs_bump = any(
        c in codes
        for c in (
            "PACKAGE_UNRELEASED_SOURCE_COMMITS",
            "PACKAGE_LOCAL_VERSION_BEHIND_REGISTRY",
            "PYTHON_VERSION_FILES_DESYNC",
        )
    )
    target_ver = bump_patch_version(base_ver) if needs_bump else base_ver
    governed = (repo / "project" / "new-ticket.sh").is_file()
    needs_release = bool(all_findings)
    return {
        "repository": str(repo),
        "package": pkg_name,
        "local_version": local_ver,
        "registry_version": reg_ver,
        "target_version": target_ver,
        "governed": governed,
        "needs_release": needs_release,
        "remediation_mode": (
            "none"
            if not needs_release
            else ("governed-worktree" if governed else "planfile-goal")
        ),
        "finding_codes": codes,
        "findings": [
            {
                "code": f.code,
                "diagnostic_id": f.diagnostic_id,
                "message": f.message,
                "evidence": dict(f.evidence),
            }
            for f in all_findings
        ],
    }
