from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from diagit.infrastructure.git_probe import (
    discover_repositories,
    inspect_repository,
    repository_identifier,
)


def _init(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(("git", "-C", str(repo), "init", "-b", "main"), check=True, capture_output=True)

def test_discovers_only_owner_repository_depth(fleet: Path) -> None:
    nested = fleet / "example" / "demo" / "nested"
    nested.mkdir()
    (nested / ".git").mkdir()
    (fleet / "example" / "alias").symlink_to(fleet / "example" / "demo", target_is_directory=True)
    assert discover_repositories(fleet) == [fleet / "example" / "demo"]


def test_discovers_grouping_directory_under_fleet_owner(fleet: Path) -> None:
    grouped = fleet / "example" / "projekty" / "site"
    grouped.mkdir(parents=True)
    (grouped / ".git").mkdir()
    ignored = fleet / "example" / "node_modules" / "pkg"
    ignored.mkdir(parents=True)
    (ignored / ".git").mkdir()
    found = discover_repositories(fleet)
    assert found == [fleet / "example" / "demo", grouped]
    assert repository_identifier(grouped, fleet) == "example/site"
    assert discover_repositories(fleet, repositories=("example/site",)) == [grouped]
    assert discover_repositories(fleet, layout="organization") == []


def test_discovery_can_be_limited_to_organizations(fleet: Path) -> None:
    second = fleet / "second" / "repo"
    second.mkdir(parents=True)
    (second / ".git").mkdir()
    assert discover_repositories(fleet, ("second",)) == [second]


def test_discovery_can_be_limited_by_repository_glob(fleet: Path) -> None:
    second = fleet / "example" / "worker-agent"
    second.mkdir(parents=True)
    (second / ".git").mkdir()
    assert discover_repositories(fleet, repositories=("example/*-agent",)) == [second]
    assert discover_repositories(
        fleet,
        repositories=("example/*",),
        excluded_repositories=("example/*-agent",),
    ) == [fleet / "example" / "demo"]


def test_discovery_accepts_bare_repository_selector(fleet: Path) -> None:
    assert discover_repositories(fleet, repositories=("demo",)) == [
        fleet / "example" / "demo"
    ]


def test_discovery_accepts_organization_root(fleet: Path) -> None:
    organization_root = fleet / "example"
    repository = organization_root / "demo"
    assert discover_repositories(organization_root, repositories=("demo",)) == [repository]
    assert discover_repositories(
        organization_root, repositories=("example/demo",)
    ) == [repository]
    assert discover_repositories(
        organization_root, organizations=("other",)
    ) == []


def test_organization_filter_disambiguates_mixed_fleet_root(fleet: Path) -> None:
    standalone = fleet / "standalone"
    standalone.mkdir()
    (standalone / ".git").mkdir()
    assert discover_repositories(
        fleet,
        organizations=("example",),
        repositories=("demo",),
    ) == [fleet / "example" / "demo"]


def test_bare_selector_disambiguates_mixed_fleet_root(fleet: Path) -> None:
    for name in ("standalone-one", "standalone-two"):
        standalone = fleet / name
        standalone.mkdir()
        (standalone / ".git").mkdir()
    assert discover_repositories(fleet, repositories=("demo",)) == [
        fleet / "example" / "demo"
    ]


def test_explicit_layout_disambiguates_mixed_root(fleet: Path) -> None:
    standalone = fleet / "standalone"
    standalone.mkdir()
    (standalone / ".git").mkdir()
    assert discover_repositories(fleet, layout="fleet") == [fleet / "example" / "demo"]
    assert discover_repositories(fleet, layout="organization") == [standalone]
    with pytest.raises(ValueError, match="repository layout"):
        discover_repositories(fleet, layout="unknown")


def test_discovery_filters_before_probing_git_marker(
    fleet: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    unselected = fleet / "example" / "postgres-data"
    unselected.mkdir()
    original_exists = Path.exists

    def guarded_exists(path: Path) -> bool:
        if path == unselected / ".git":
            raise AssertionError("unselected repository marker was probed")
        return original_exists(path)

    monkeypatch.setattr(Path, "exists", guarded_exists)
    assert discover_repositories(fleet, repositories=("demo",)) == [
        fleet / "example" / "demo"
    ]


def test_selected_unreadable_git_marker_remains_visible(
    fleet: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    selected = fleet / "example" / "locked"
    selected.mkdir()
    original_exists = Path.exists

    def guarded_exists(path: Path) -> bool:
        if path == selected / ".git":
            raise PermissionError("marker is unreadable")
        return original_exists(path)

    monkeypatch.setattr(Path, "exists", guarded_exists)
    assert discover_repositories(
        fleet, repositories=("locked",), layout="fleet"
    ) == [selected]


def test_snapshot_is_read_only_and_sanitizes_remote(fleet: Path) -> None:
    repo = fleet / "example" / "demo"
    before = (repo / ".git" / "HEAD").read_bytes()
    snapshot = inspect_repository(repo, fleet)
    assert snapshot.repository_id == "example/demo"
    assert snapshot.branch == "main"
    assert snapshot.remote_url == "https://***@example.invalid/example/demo.git"
    assert snapshot.has_local_verify
    assert snapshot.has_readme
    assert snapshot.has_license
    assert [item.code for item in snapshot.findings] == ["NO_UPSTREAM"]
    assert snapshot.findings[0].diagnostic_id == "DIAGIT-GIT-005"
    assert snapshot.findings[0].category == "git-remote"
    assert (repo / ".git" / "HEAD").read_bytes() == before


def test_dirty_repository_produces_stable_finding(fleet: Path) -> None:
    repo = fleet / "example" / "demo"
    (repo / "new.txt").write_text("new", encoding="utf-8")
    first = inspect_repository(repo, fleet)
    second = inspect_repository(repo, fleet)
    dirty = next(item for item in first.findings if item.code == "DIRTY_WORKTREE")
    assert dirty.fingerprint == next(
        item.fingerprint for item in second.findings if item.code == "DIRTY_WORKTREE"
    )


def test_snapshot_includes_release_policy_findings(fleet: Path) -> None:
    repo = fleet / "example" / "demo"
    (repo / "package.json").write_text(
        '{"name":"@example/demo","version":"1.0.0","private":true}\n', encoding="utf-8"
    )
    (repo / "goal.yaml").write_text(
        """publishing:
  enabled: true
  registries:
  - pypi
strategies:
  nodejs:
    publish_enabled: true
""",
        encoding="utf-8",
    )
    codes = {item.code for item in inspect_repository(repo, fleet).findings}
    assert "PRIVATE_NODE_PACKAGE_PUBLISH_ENABLED" in codes
    assert "NODE_PUBLISH_REGISTRY_MISMATCH" in codes


def test_openrouter_consumer_requires_env_identity_and_runtime_fallback(fleet: Path) -> None:
    repo = fleet / "example" / "demo"
    source = repo / "client.ts"
    source.write_text(
        'const endpoint = "https://openrouter.ai/api/v1";\n'
        'const token = process.env["OPENROUTER_API_KEY"];\n'
        'fetch(endpoint, {headers: {Authorization: `Bearer ${token}`}});\n',
        encoding="utf-8",
    )
    subprocess.run(("git", "-C", str(repo), "add", "client.ts"), check=True)
    subprocess.run(("git", "-C", str(repo), "commit", "-m", "openrouter"), check=True)

    snapshot = inspect_repository(repo, fleet)
    issue = next(item for item in snapshot.findings if item.code == "OPENROUTER_APP_IDENTITY_MISSING")
    assert issue.diagnostic_id == "DIAGIT-LLM-001"
    assert issue.evidence == {
        "app_name_declared": "false",
        "app_url_declared": "false",
        "default_app_name": "demo",
        "headers_bound": "false",
        "runtime_binding": "false",
        "usage_files": "client.ts",
    }

    (repo / ".env").write_text(
        "OPENROUTER_APP_NAME=demo\nOPENROUTER_APP_URL=https://example.invalid/demo\n",
        encoding="utf-8",
    )
    source.write_text(
        source.read_text(encoding="utf-8")
        + 'const appName = process.env.OPENROUTER_APP_NAME || "demo";\n'
        + 'const headers = {"HTTP-Referer": process.env.OPENROUTER_APP_URL, '
        + '"X-OpenRouter-Title": appName};\n',
        encoding="utf-8",
    )
    subprocess.run(("git", "-C", str(repo), "add", "client.ts"), check=True)
    subprocess.run(("git", "-C", str(repo), "commit", "-m", "identity"), check=True)
    assert "OPENROUTER_APP_IDENTITY_MISSING" not in {
        item.code for item in inspect_repository(repo, fleet).findings
    }


def test_openrouter_site_url_alias_preserves_verifiable_attribution(fleet: Path) -> None:
    repo = fleet / "example" / "demo"
    (repo / ".env.example").write_text(
        "OPENROUTER_APP_NAME=\nOPENROUTER_SITE_URL=https://example.invalid/demo\n",
        encoding="utf-8",
    )
    (repo / "client.ts").write_text(
        'const endpoint = "https://openrouter.ai/api/v1/chat/completions";\n'
        'const appName = process.env.OPENROUTER_APP_NAME || "demo";\n'
        'const headers = {"HTTP-Referer": process.env.OPENROUTER_SITE_URL, '
        '"X-OpenRouter-Title": appName};\n'
        'fetch(endpoint, {method: "POST", headers});\n',
        encoding="utf-8",
    )
    subprocess.run(
        ("git", "-C", str(repo), "add", ".env.example", "client.ts"), check=True
    )
    subprocess.run(("git", "-C", str(repo), "commit", "-m", "site-url"), check=True)
    assert "OPENROUTER_APP_IDENTITY_MISSING" not in {
        item.code for item in inspect_repository(repo, fleet).findings
    }


def test_openrouter_policy_implementation_is_not_a_consumer(fleet: Path) -> None:
    repo = fleet / "example" / "demo"
    source = repo / "policy.py"
    source.write_text(
        '_OPENROUTER_MARKERS = ("openrouter.ai", "OPENROUTER_API_KEY")\n'
        'DIAGNOSTIC = "OPENROUTER_APP_IDENTITY_MISSING"\n'
        'HEADERS = ("HTTP-Referer", "X-OpenRouter-Title")\n',
        encoding="utf-8",
    )
    subprocess.run(("git", "-C", str(repo), "add", "policy.py"), check=True)
    subprocess.run(("git", "-C", str(repo), "commit", "-m", "policy"), check=True)
    assert "OPENROUTER_APP_IDENTITY_MISSING" not in {
        item.code for item in inspect_repository(repo, fleet).findings
    }


def test_openrouter_environment_template_alone_is_not_a_consumer(fleet: Path) -> None:
    repo = fleet / "example" / "demo"
    (repo / ".env.example").write_text("OPENROUTER_API_KEY=\n", encoding="utf-8")
    subprocess.run(("git", "-C", str(repo), "add", ".env.example"), check=True)
    subprocess.run(("git", "-C", str(repo), "commit", "-m", "env"), check=True)
    assert "OPENROUTER_APP_IDENTITY_MISSING" not in {
        item.code for item in inspect_repository(repo, fleet).findings
    }


def test_openrouter_configuration_declaration_alone_is_not_a_consumer(fleet: Path) -> None:
    repo = fleet / "example" / "demo"
    (repo / "workflow.yml").write_text(
        "OPENROUTER_API_KEY: secret\n"
        "VALLM_LLM_BASE_URL: https://openrouter.ai/api/v1\n",
        encoding="utf-8",
    )
    subprocess.run(("git", "-C", str(repo), "add", "workflow.yml"), check=True)
    subprocess.run(("git", "-C", str(repo), "commit", "-m", "configuration"), check=True)
    assert "OPENROUTER_APP_IDENTITY_MISSING" not in {
        item.code for item in inspect_repository(repo, fleet).findings
    }


def test_openrouter_compose_healthcheck_is_not_a_direct_consumer(fleet: Path) -> None:
    repo = fleet / "example" / "demo"
    (repo / "docker-compose.yml").write_text(
        """services:
  llm-gateway:
    environment:
      OPENROUTER_API_KEY: ""
      OPENROUTER_BASE_URL: https://openrouter.ai/api/v1
    healthcheck:
      test: ["CMD", "node", "-e", "fetch(process.env.HEALTH_URL)"]
""",
        encoding="utf-8",
    )
    subprocess.run(("git", "-C", str(repo), "add", "docker-compose.yml"), check=True)
    subprocess.run(("git", "-C", str(repo), "commit", "-m", "compose"), check=True)
    assert "OPENROUTER_APP_IDENTITY_MISSING" not in {
        item.code for item in inspect_repository(repo, fleet).findings
    }


def test_openrouter_e2e_health_probe_is_not_a_direct_consumer(fleet: Path) -> None:
    repo = fleet / "example" / "demo"
    (repo / "run-local-e2e.mjs").write_text(
        'const childEnv = {OPENROUTER_API_KEY: ""};\n'
        'await fetch(`${baseUrl}/health`);\n',
        encoding="utf-8",
    )
    subprocess.run(("git", "-C", str(repo), "add", "run-local-e2e.mjs"), check=True)
    subprocess.run(("git", "-C", str(repo), "commit", "-m", "e2e"), check=True)
    assert "OPENROUTER_APP_IDENTITY_MISSING" not in {
        item.code for item in inspect_repository(repo, fleet).findings
    }


def test_openrouter_configured_base_url_fetch_is_a_direct_consumer(fleet: Path) -> None:
    repo = fleet / "example" / "demo"
    (repo / "client.mjs").write_text(
        'const key = process.env.OPENROUTER_API_KEY;\n'
        'const baseUrl = process.env.OPENROUTER_BASE_URL;\n'
        'await fetch(`${baseUrl}/chat/completions`, {headers: {Authorization: `Bearer ${key}`}});\n',
        encoding="utf-8",
    )
    subprocess.run(("git", "-C", str(repo), "add", "client.mjs"), check=True)
    subprocess.run(("git", "-C", str(repo), "commit", "-m", "client"), check=True)
    assert "OPENROUTER_APP_IDENTITY_MISSING" in {
        item.code for item in inspect_repository(repo, fleet).findings
    }


def test_openrouter_key_management_call_is_not_an_inference_consumer(fleet: Path) -> None:
    repo = fleet / "example" / "demo"
    (repo / "provider.mjs").write_text(
        'await fetchImpl("https://openrouter.ai/api/v1/keys", '
        '{headers: {authorization: `Bearer ${managementKey}`}});\n',
        encoding="utf-8",
    )
    subprocess.run(("git", "-C", str(repo), "add", "provider.mjs"), check=True)
    subprocess.run(("git", "-C", str(repo), "commit", "-m", "key-management"), check=True)
    assert "OPENROUTER_APP_IDENTITY_MISSING" not in {
        item.code for item in inspect_repository(repo, fleet).findings
    }


def test_openrouter_vault_origin_does_not_bind_unrelated_fetch(fleet: Path) -> None:
    repo = fleet / "example" / "demo"
    (repo / "server.mjs").write_text(
        'await vault.reveal(vaultId, "https://openrouter.ai");\n'
        'await fetch(`${healthBase}/health`);\n',
        encoding="utf-8",
    )
    subprocess.run(("git", "-C", str(repo), "add", "server.mjs"), check=True)
    subprocess.run(("git", "-C", str(repo), "commit", "-m", "vault-origin"), check=True)
    assert "OPENROUTER_APP_IDENTITY_MISSING" not in {
        item.code for item in inspect_repository(repo, fleet).findings
    }


def test_subllm_provider_identity_is_centrally_compliant(fleet: Path) -> None:
    repo = fleet / "example" / "demo"
    (repo / "provider.py").write_text(
        'OPENROUTER = "https://openrouter.ai/api/v1"\n'
        'def configured(app):\n'
        '    return {"HTTP-Referer": app.application_url, '
        '"X-OpenRouter-Title": app.name}\n',
        encoding="utf-8",
    )
    (repo / "route.py").write_text(
        'def provider_request_fields(application):\n'
        '    return {"user": application}\n',
        encoding="utf-8",
    )
    subprocess.run(("git", "-C", str(repo), "add", "provider.py", "route.py"), check=True)
    subprocess.run(("git", "-C", str(repo), "commit", "-m", "subllm"), check=True)
    assert "OPENROUTER_APP_IDENTITY_MISSING" not in {
        item.code for item in inspect_repository(repo, fleet).findings
    }


def test_subllm_routed_consumer_is_centrally_compliant(fleet: Path) -> None:
    repo = fleet / "example" / "demo"
    (repo / "workflow.yml").write_text(
        "OPENROUTER_API_KEY: secret\n"
        "VALLM_LLM_BASE_URL: https://openrouter.ai/api/v1\n",
        encoding="utf-8",
    )
    (repo / "review.py").write_text(
        "from subllm import configured_route\n"
        'route = configured_route("validator-agent", "direct-pr-review")\n'
        "kwargs = route.litellm_attribution_kwargs()\n",
        encoding="utf-8",
    )
    subprocess.run(("git", "-C", str(repo), "add", "workflow.yml", "review.py"), check=True)
    subprocess.run(("git", "-C", str(repo), "commit", "-m", "subllm-client"), check=True)
    assert "OPENROUTER_APP_IDENTITY_MISSING" not in {
        item.code for item in inspect_repository(repo, fleet).findings
    }


def test_subllm_route_does_not_mask_unrelated_direct_consumer(fleet: Path) -> None:
    repo = fleet / "example" / "demo"
    (repo / "review.py").write_text(
        "from subllm import configured_route\n"
        'route = configured_route("validator-agent", "direct-pr-review")\n'
        "kwargs = route.litellm_attribution_kwargs()\n",
        encoding="utf-8",
    )
    (repo / "client.ts").write_text(
        'const endpoint = "https://openrouter.ai/api/v1/chat/completions";\n'
        "fetch(endpoint, {method: 'POST'});\n",
        encoding="utf-8",
    )
    subprocess.run(("git", "-C", str(repo), "add", "review.py", "client.ts"), check=True)
    subprocess.run(("git", "-C", str(repo), "commit", "-m", "mixed-clients"), check=True)
    issue = next(
        item
        for item in inspect_repository(repo, fleet).findings
        if item.code == "OPENROUTER_APP_IDENTITY_MISSING"
    )
    assert issue.evidence["usage_files"] == "client.ts"


def test_an_organization_that_is_itself_a_repository_does_not_hide_its_repositories(
    tmp_path: Path,
) -> None:
    """`~/github/if-uri` carries a .git of its own and shadowed 57 repositories."""
    from diagit.infrastructure.git_probe import discover_repositories


    root = tmp_path / "github"
    owner = root / "example-org"
    for name in ("alpha", "beta"):
        _init(owner / name)
    # The organization directory is a repository too.
    _init(owner)
    _init(root / "other-org" / "gamma")

    discovered = {
        f"{path.parent.name}/{path.name}" for path in discover_repositories(root)
    }
    assert "example-org/alpha" in discovered
    assert "example-org/beta" in discovered
    assert "other-org/gamma" in discovered


def test_an_organization_root_is_still_detected_when_a_repository_has_a_nested_checkout(
    tmp_path: Path,
) -> None:
    """The organization-vs-fleet heuristic must not flip because of a submodule."""
    from diagit.infrastructure.git_probe import discover_repositories


    organization = tmp_path / "semcod-like"
    for name in ("alpha", "beta", "gamma"):
        _init(organization / name)
    _init(organization / "alpha" / "vendor")

    discovered = {path.name for path in discover_repositories(organization)}
    assert discovered == {"alpha", "beta", "gamma"}, discovered


def test_has_local_verify_detects_standard_entry_points(tmp_path: Path) -> None:
    from diagit.infrastructure.git_probe import _has_local_verify

    # 1. project/governance-check.sh
    gov_repo = tmp_path / "gov_repo"
    gov_repo.mkdir()
    (gov_repo / "project").mkdir()
    (gov_repo / "project" / "governance-check.sh").write_text("#!/bin/sh\nexit 0\n")
    assert _has_local_verify(gov_repo)

    # 2. Cargo.toml
    rust_repo = tmp_path / "rust_repo"
    rust_repo.mkdir()
    (rust_repo / "Cargo.toml").write_text('[package]\nname = "test"\n')
    assert _has_local_verify(rust_repo)

    # 3. go.mod
    go_repo = tmp_path / "go_repo"
    go_repo.mkdir()
    (go_repo / "go.mod").write_text("module example.com/test\n")
    assert _has_local_verify(go_repo)

    # 4. pyproject.toml with tool.pytest
    py_repo = tmp_path / "py_repo"
    py_repo.mkdir()
    (py_repo / "pyproject.toml").write_text("[tool.pytest.ini_options]\ntestpaths = ['tests']\n")
    assert _has_local_verify(py_repo)

    # 5. tests directory
    tests_repo = tmp_path / "tests_repo"
    tests_repo.mkdir()
    (tests_repo / "tests").mkdir()
    (tests_repo / "tests" / "test_example.py").write_text("def test_ok(): pass\n")
    assert _has_local_verify(tests_repo)

    # 6. Empty repo has no verify
    empty_repo = tmp_path / "empty_repo"
    empty_repo.mkdir()
    assert not _has_local_verify(empty_repo)

