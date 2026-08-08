from __future__ import annotations

from pathlib import Path

from diagit.infrastructure.git_probe import discover_repositories, inspect_repository


def test_discovers_only_owner_repository_depth(fleet: Path) -> None:
    nested = fleet / "example" / "demo" / "nested"
    nested.mkdir()
    (nested / ".git").mkdir()
    (fleet / "example" / "alias").symlink_to(fleet / "example" / "demo", target_is_directory=True)
    assert discover_repositories(fleet) == [fleet / "example" / "demo"]


def test_discovery_can_be_limited_to_organizations(fleet: Path) -> None:
    second = fleet / "second" / "repo"
    second.mkdir(parents=True)
    (second / ".git").mkdir()
    assert discover_repositories(fleet, ("second",)) == [second]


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
