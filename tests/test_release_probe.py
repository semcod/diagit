from __future__ import annotations

import io
import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from diagit.infrastructure.release_probe import (
    PackageCandidate,
    _registry_version,
    bump_patch_version,
    derive_registry_findings,
    derive_release_findings,
    inspect_release_remediation_plan,
    package_candidates,
)


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ("git", "-C", str(repo), *args), check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def write_goal(
    repo: Path,
    *,
    publishing: bool,
    node_publish: bool,
    registry: str = "npm",
    tag: bool = False,
) -> None:
    (repo / "goal.yaml").write_text(
        f"""git:
  tag:
    enabled: {str(tag).lower()}
    prefix: v
publishing:
  enabled: {str(publishing).lower()}
  registries:
  - {registry}
strategies:
  nodejs:
    publish_enabled: {str(node_publish).lower()}
""",
        encoding="utf-8",
    )


def write_package(repo: Path, *, private: bool, files: list[str] | None = None) -> None:
    package: dict[str, object] = {
        "name": "@example/demo",
        "version": "1.2.3",
        "private": private,
    }
    if files is not None:
        package["files"] = files
    (repo / "package.json").write_text(json.dumps(package), encoding="utf-8")


def codes(repo: Path) -> list[str]:
    return [item.code for item in derive_release_findings(repo, git(repo, "rev-parse", "HEAD"))]


def test_private_node_publish_contradiction_and_wrong_registry_are_distinct(fleet: Path) -> None:
    repo = fleet / "example" / "demo"
    write_package(repo, private=True)
    write_goal(repo, publishing=True, node_publish=True, registry="pypi")
    assert codes(repo) == [
        "PRIVATE_NODE_PACKAGE_PUBLISH_ENABLED",
        "NODE_PUBLISH_REGISTRY_MISMATCH",
    ]


def test_private_package_with_publish_disabled_is_healthy(fleet: Path) -> None:
    repo = fleet / "example" / "demo"
    write_package(repo, private=True)
    write_goal(repo, publishing=False, node_publish=False, registry="pypi")
    assert codes(repo) == []


def test_public_package_requires_an_explicit_file_boundary(fleet: Path) -> None:
    repo = fleet / "example" / "demo"
    write_package(repo, private=False)
    write_goal(repo, publishing=True, node_publish=True)
    assert codes(repo) == ["NPM_PACKAGE_UNBOUNDED_FILES"]
    (repo / ".npmignore").write_text(".idea/\n", encoding="utf-8")
    assert codes(repo) == []


def test_release_tag_must_exist_and_identify_head(fleet: Path) -> None:
    repo = fleet / "example" / "demo"
    write_package(repo, private=True)
    write_goal(repo, publishing=False, node_publish=False, tag=True)
    assert codes(repo) == ["PACKAGE_VERSION_UNTAGGED"]
    git(repo, "tag", "v1.2.3")
    assert codes(repo) == []
    (repo / "after.txt").write_text("after\n", encoding="utf-8")
    git(repo, "add", "after.txt")
    git(repo, "commit", "-m", "after tag")
    assert codes(repo) == ["PACKAGE_VERSION_TAG_NOT_AT_HEAD"]


def test_candidates_include_public_node_and_python_but_not_private_node(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text(
        '{"name":"public-node","version":"1.2.3"}', encoding="utf-8"
    )
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname="public-python"\nversion="2.0.0"\n', encoding="utf-8"
    )
    assert package_candidates(tmp_path) == [
        PackageCandidate("npm", "public-node", "1.2.3"),
        PackageCandidate("pypi", "public-python", "2.0.0"),
    ]
    (tmp_path / "package.json").write_text(
        '{"name":"private-node","version":"1.2.3","private":true}', encoding="utf-8"
    )
    assert package_candidates(tmp_path) == [PackageCandidate("pypi", "public-python", "2.0.0")]


def test_registry_findings_name_missing_and_version_drift(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text(
        '{"name":"public-node","version":"2.0.0"}', encoding="utf-8"
    )
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname="public-python"\nversion="1.0.0"\n', encoding="utf-8"
    )
    with patch(
        "diagit.infrastructure.release_probe._registry_version",
        side_effect=[("missing", ""), ("published", "2.0.0")],
    ):
        findings = derive_registry_findings(tmp_path)
    assert [item.code for item in findings] == [
        "PACKAGE_NOT_PUBLISHED",
        "PACKAGE_LOCAL_VERSION_BEHIND_REGISTRY",
    ]


@pytest.mark.parametrize(
    ("local_version", "registry_version", "expected_code"),
    [
        ("0.2.0rc4", "0.2.1", "PACKAGE_LOCAL_VERSION_BEHIND_REGISTRY"),
        ("1.0.0-beta.1", "1.0.0", "PACKAGE_LOCAL_VERSION_BEHIND_REGISTRY"),
        ("2.0.0", "1.9.9", "PACKAGE_REGISTRY_VERSION_BEHIND"),
    ],
)
def test_registry_version_drift_respects_prerelease_ordering(
    tmp_path: Path,
    local_version: str,
    registry_version: str,
    expected_code: str,
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nname="public-python"\nversion="{local_version}"\n',
        encoding="utf-8",
    )
    with patch(
        "diagit.infrastructure.release_probe._registry_version",
        return_value=("published", registry_version),
    ):
        findings = derive_registry_findings(tmp_path)
    assert [item.code for item in findings] == [expected_code]


def test_registry_probe_bypasses_stale_shared_cache() -> None:
    response = MagicMock()
    response.__enter__.return_value = io.BytesIO(b'{"info":{"version":"0.4.1"}}')
    with patch("urllib.request.urlopen", return_value=response) as urlopen:
        assert _registry_version(PackageCandidate("pypi", "ifuri-doctor", "0.4.1")) == (
            "published",
            "0.4.1",
        )
    request = urlopen.call_args.args[0]
    assert request.get_header("Cache-control") == "no-cache"


def test_python_release_findings_detect_desync_direct_git_and_unreleased_commits(fleet: Path) -> None:
    repo = fleet / "example" / "demo"
    (repo / "pyproject.toml").write_text(
        '[project]\nname="demo-pkg"\nversion="0.2.0"\ndependencies=["foo @ git+https://github.com/org/foo.git"]\n',
        encoding="utf-8",
    )
    (repo / "VERSION").write_text("0.1.9\n", encoding="utf-8")
    pkg_dir = repo / "src" / "demo_pkg"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "__init__.py").write_text('__version__ = "0.2.0"\n', encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "chore(release): bump version to 0.2.0")
    git(repo, "tag", "v0.2.0")

    # Add a post-release source commit without bumping version
    (pkg_dir / "module.py").write_text("x = 1\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "feat: add module")

    found_codes = codes(repo)
    assert "PYTHON_VERSION_FILES_DESYNC" in found_codes
    assert "PYPI_DIRECT_GIT_DEPENDENCY" in found_codes
    assert "PACKAGE_UNRELEASED_SOURCE_COMMITS" in found_codes

    with patch(
        "diagit.infrastructure.release_probe._registry_version",
        return_value=("published", "0.2.0"),
    ):
        plan = inspect_release_remediation_plan(repo, check_registry=True)
    assert plan["needs_release"] is True
    assert plan["target_version"] == "0.2.1"
    assert bump_patch_version("0.2.0") == "0.2.1"



def test_equivalent_pep440_spellings_have_no_version_drift(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="demo"\nversion="0.1.0-dev"\n')
    (tmp_path / "VERSION").write_text("0.1.0.dev0\n")
    assert "PYTHON_VERSION_FILES_DESYNC" not in {
        f.code for f in derive_release_findings(tmp_path, "")
    }
    with patch("diagit.infrastructure.release_probe._registry_version",
               return_value=("published", "0.1.0.dev0")):
        assert derive_registry_findings(tmp_path) == []
    (tmp_path / "VERSION").write_text("0.2.0\n")
    assert "PYTHON_VERSION_FILES_DESYNC" in {
        f.code for f in derive_release_findings(tmp_path, "")
    }


def test_python_version_file_ignores_documentation(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="demo"\ndynamic=["version"]\n')
    for filename in ("VERSION", "VERSION.md"):
        (tmp_path / filename).write_text("# Release notes\n\nVersion 1.0 is in progress.")
    assert package_candidates(tmp_path) == []
    (tmp_path / "version.txt").write_text("2.0.0\n")
    assert package_candidates(tmp_path) == [PackageCandidate("pypi", "demo", "2.0.0")]


@pytest.mark.parametrize("source", ["editable", "virtual"])
def test_uv_root_lock_drift_reports_both_versions(tmp_path: Path, source: str) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="Koru_CLI"\nversion="0.1.463"\n')
    (tmp_path / "uv.lock").write_text(
        '[[package]]\nname="koru-cli"\nversion="0.1.461"\n' + f'source = {{ {source} = "." }}\n'
    )
    result, = derive_release_findings(tmp_path, "")
    assert result.code == "PYTHON_UV_LOCK_VERSION_DRIFT"
    assert dict(result.evidence) == {"package": "Koru_CLI", "pyproject": "0.1.463", "uv.lock": "0.1.461"}
    plan = inspect_release_remediation_plan(tmp_path, check_registry=False)
    assert plan["target_version"] == "0.1.463"


@pytest.mark.parametrize(("source", "version"), [
    ('{ editable = "." }', "1.0.0"), ('{ editable = "child" }', "3.0"),
    ('{ registry = "https://pypi.org/simple" }', "3.0"),
])
def test_equivalent_or_unrelated_uv_versions_are_ignored(tmp_path: Path, source: str, version: str) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="demo"\nversion="1.0"\n')
    (tmp_path / "uv.lock").write_text(f'[[package]]\nname="demo"\nversion="{version}"\nsource={source}\n')
    assert derive_release_findings(tmp_path, "") == []


def test_dynamic_version_and_malformed_lock_do_not_produce_version_evidence(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="demo"\ndynamic=["version"]\n')
    (tmp_path / "uv.lock").write_text('[[package]]\nname="demo"\nversion="1.2"\nsource={editable="."}\n')
    assert derive_release_findings(tmp_path, "") == []
    (tmp_path / "pyproject.toml").write_text('[project]\nname="demo"\nversion="1.0"\n')
    (tmp_path / "uv.lock").write_text("[[unparseable")
    assert derive_release_findings(tmp_path, "") == []
