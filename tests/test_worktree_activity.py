"""Per-checkout working state: the observation, not the fault."""

from __future__ import annotations

import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from diagit.application.service import AuditService
from diagit.cli import _parser
from diagit.infrastructure.worktree_probe import observe_worktrees
from diagit.messages import ObserveWorktrees, RebuildProjection, WorktreeReport
from diagit.uri import InvalidProcessUri, parse_process_uri
from diagit.v1 import audit_pb2


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ("git", "-C", str(repo), *args), check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "demo"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "config", "user.name", "Test")
    git(root, "config", "user.email", "test@example.invalid")
    (root / "file.txt").write_text("one\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-m", "initial")
    return root


def by_branch(repo: Path) -> dict[str, audit_pb2.WorktreeSnapshot]:
    return {item.branch: item for item in observe_worktrees(repo, "demo/demo")}


def test_primary_checkout_is_observed(repo: Path) -> None:
    observed = observe_worktrees(repo, "demo/demo")
    assert [item.branch for item in observed] == ["main"]
    assert observed[0].repository_id == "demo/demo"
    assert observed[0].present is True
    assert observed[0].dirty is False


def test_uncommitted_work_is_counted_not_flagged(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from diagit.infrastructure import worktree_probe

    original = worktree_probe._git
    status_calls: list[Path] = []

    def track_status(
        path: Path, *args: str, extra_env: dict[str, str] | None = None
    ) -> tuple[int, str]:
        if args and args[0] == "status":
            status_calls.append(path)
        return original(path, *args, extra_env=extra_env)

    monkeypatch.setattr(worktree_probe, "_git", track_status)
    (repo / "file.txt").write_text("two\n", encoding="utf-8")
    (repo / "new.txt").write_text("fresh\n", encoding="utf-8")
    observed = observe_worktrees(repo, "demo/demo")[0]
    assert observed.dirty is True
    assert observed.changed_files == 1
    assert observed.untracked_files == 1
    assert status_calls == [repo]


def test_unpushed_commits_are_visible_against_the_default_branch(
    repo: Path, tmp_path: Path
) -> None:
    """A ticket branch that was never pushed has no upstream to compare with."""
    checkout = tmp_path / "wt-ticket"
    git(repo, "worktree", "add", "-b", "ticket/010-thing", str(checkout), "main")
    (checkout / "file.txt").write_text("changed\n", encoding="utf-8")
    git(checkout, "commit", "-am", "work")
    observed = by_branch(repo)["ticket/010-thing"]
    assert observed.ahead == 1
    assert observed.behind == 0
    assert observed.dirty is False


def test_branch_name_claims_a_ticket(repo: Path, tmp_path: Path) -> None:
    checkout = tmp_path / "wt-ticket"
    git(repo, "worktree", "add", "-b", "ticket/7-short", str(checkout), "main")
    assert by_branch(repo)["ticket/7-short"].ticket_ref == "ticket-007"
    assert by_branch(repo)["main"].ticket_ref == ""


def test_absent_checkout_is_reported_without_probing_it(repo: Path, tmp_path: Path) -> None:
    """A registration pointing at a deleted directory must not raise."""
    checkout = tmp_path / "wt-gone"
    git(repo, "worktree", "add", "-b", "ticket/011-gone", str(checkout), "main")
    for item in sorted(checkout.rglob("*"), reverse=True):
        item.unlink() if item.is_file() else item.rmdir()
    checkout.rmdir()
    observed = by_branch(repo)["ticket/011-gone"]
    assert observed.present is False
    assert observed.last_commit_unix == 0


def test_missing_registration_is_a_paginated_read_only_report(
    fleet: Path, tmp_path: Path
) -> None:
    repository = fleet / "example" / "demo"
    checkout = tmp_path / "wt-missing"
    git(repository, "worktree", "add", "-b", "ticket/012-missing", str(checkout), "main")
    for item in sorted(checkout.rglob("*"), reverse=True):
        item.unlink() if item.is_file() else item.rmdir()
    checkout.rmdir()
    registration_before = git(repository, "worktree", "list", "--porcelain")

    service = AuditService(tmp_path / "state-missing")
    try:
        result = service.execute(ObserveWorktrees(fleet, workers=1, layout="fleet"))
        assert result["repository_count"] == 1
        assert result["worktree_count"] == 2

        default_rows = service.query(WorktreeReport(limit=10))
        missing_rows = service.query(WorktreeReport(limit=10, present="missing"))
        first_page = service.query(WorktreeReport(limit=1, present="all"))
        second_page = service.query(WorktreeReport(limit=1, offset=1, present="all"))
        assert isinstance(default_rows, list)
        assert isinstance(missing_rows, list)
        assert isinstance(first_page, list)
        assert isinstance(second_page, list)
        assert [(row["path"], row["present"]) for row in default_rows] == [
            (str(repository), True)
        ]
        assert [(row["path"], row["present"]) for row in missing_rows] == [
            (str(checkout), False)
        ]
        paged = first_page + second_page
        assert len(paged) == 2
        assert {row["path"] for row in paged} == {str(repository), str(checkout)}
        assert service.projection.worktrees_total(present="present") == 1
        assert service.projection.worktrees_total(present="missing") == 1
        assert service.projection.worktrees_total(present="all") == 2
        assert service.query(WorktreeReport(dirty_only=True, present="missing")) == []
    finally:
        service.close()

    assert not checkout.exists()
    assert git(repository, "worktree", "list", "--porcelain") == registration_before


def test_observation_deduplicates_multiple_discovery_roots_before_projection(
    fleet: Path, tmp_path: Path
) -> None:
    repository = fleet / "example" / "demo"
    linked_paths = (
        fleet / "legacy-one" / "demo-linked-a",
        fleet / "legacy-two" / "demo-linked-b",
    )
    for index, linked in enumerate(linked_paths, start=1):
        linked.parent.mkdir()
        git(
            repository,
            "worktree",
            "add",
            "-b",
            f"ticket/10{index}-linked",
            str(linked),
            "main",
        )

    progress: list[tuple[int, int, str]] = []
    service = AuditService(tmp_path / "state")
    try:
        result = service.execute(
            ObserveWorktrees(fleet, workers=3, layout="fleet"),
            lambda completed, total, identity: progress.append(
                (completed, total, identity)
            ),
        )

        assert result["discovered_repository_count"] == 3
        assert result["repository_count"] == 1
        assert result["worktree_count"] == 3
        assert result["discovery_alias_group_count"] == 1
        assert result["discovery_alias_count"] == 2
        assert result["discovery_alias_evidence_truncated"] is False
        assert result["discovery_aliases"] == [
            {
                "canonical_repository_id": "example/demo",
                "canonical_path": str(repository),
                "alias_count": 2,
                "aliases": [
                    {
                        "repository_id": "legacy-one/demo-linked-a",
                        "path": str(linked_paths[0]),
                    },
                    {
                        "repository_id": "legacy-two/demo-linked-b",
                        "path": str(linked_paths[1]),
                    },
                ],
            }
        ]
        assert progress == [(1, 1, "example/demo")]

        first_query = WorktreeReport(limit=2)
        first = service.query(first_query)
        second = service.query(WorktreeReport(limit=2, offset=2))
        assert isinstance(first, list) and isinstance(second, list)
        assert len(first) == 2
        assert len(second) == 1
        rows = first + second
        assert {item["repository_id"] for item in rows} == {"example/demo"}
        assert {item["path"] for item in rows} == {
            str(repository),
            *(str(path) for path in linked_paths),
        }
        assert service.projection.worktrees_total() == 3

        rebuilt = service.execute(RebuildProjection())
        assert rebuilt == {"status": "rebuilt", "event_count": 5}
        assert service.query(WorktreeReport(limit=3)) == rows
        with pytest.raises(ValueError, match="between 1 and 1000"):
            service.query(WorktreeReport(limit=1001))
        with pytest.raises(ValueError, match="must not be negative"):
            service.query(WorktreeReport(offset=-1))
    finally:
        service.close()


def test_uri_routes_the_observation_command() -> None:
    process = parse_process_uri("diagit://fleet/worktrees?root=/tmp/x&layout=organization")
    assert isinstance(process, ObserveWorktrees)
    assert process.layout == "organization"
    assert process.root == Path("/tmp/x")


def test_uri_routes_the_read_model() -> None:
    process = parse_process_uri("diagit://fleet/query/worktrees?dirty_only=true&limit=5")
    assert isinstance(process, WorktreeReport)
    assert process.dirty_only is True
    assert process.limit == 5
    assert process.present == "present"

    missing = parse_process_uri(
        "diagit://fleet/query/worktrees?present=missing&limit=5&offset=10"
    )
    assert missing == WorktreeReport(limit=5, offset=10, present="missing")
    assert parse_process_uri("diagit://fleet/query/worktrees?present=all") == WorktreeReport(
        present="all"
    )


def test_worktree_present_filter_is_closed_across_message_uri_and_cli() -> None:
    with pytest.raises(ValueError, match="present, missing, or all"):
        WorktreeReport(present="gone")
    with pytest.raises(InvalidProcessUri, match="present, missing, or all"):
        parse_process_uri("diagit://fleet/query/worktrees?present=gone")

    default = _parser().parse_args(["query", "worktrees"])
    missing = _parser().parse_args(["query", "worktrees", "--present", "missing"])
    assert default.present == "present"
    assert missing.present == "missing"
    with pytest.raises(SystemExit):
        _parser().parse_args(["query", "worktrees", "--present", "gone"])


def test_uri_refuses_an_unknown_parameter() -> None:
    with pytest.raises(InvalidProcessUri):
        parse_process_uri("diagit://fleet/worktrees?root=/tmp/x&depth=2")


@pytest.mark.parametrize(
    ("workers", "repository_count", "expected_checkout_pools"),
    [(1, 2, []), (3, 1, [3]), (5, 2, [2, 2])],
)
def test_observation_shares_worker_budget(
    fleet: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    workers: int, repository_count: int, expected_checkout_pools: list[int],
) -> None:
    from diagit.application import service as fleet_service
    from diagit.infrastructure import worktree_probe

    repositories = [fleet / "example" / "demo"]
    if repository_count == 2:
        second = fleet / "example" / "second"
        shutil.copytree(repositories[0], second)
        repositories.append(second)
    for repository in repositories:
        for index in range(2):
            checkout = tmp_path / f"{repository.name}-{index}"
            git(repository, "worktree", "add", "-b", f"sample-{index}", str(checkout))

    repository_pools: list[int] = []
    checkout_pools: list[int] = []

    def track_repository_pool(*, max_workers: int) -> ThreadPoolExecutor:
        repository_pools.append(max_workers)
        return ThreadPoolExecutor(max_workers=max_workers)

    def track_checkout_pool(*, max_workers: int) -> ThreadPoolExecutor:
        checkout_pools.append(max_workers)
        return ThreadPoolExecutor(max_workers=max_workers)

    monkeypatch.setattr(fleet_service, "ThreadPoolExecutor", track_repository_pool)
    monkeypatch.setattr(worktree_probe, "ThreadPoolExecutor", track_checkout_pool)
    service = AuditService(tmp_path / "budget-state")
    try:
        result = service.execute(ObserveWorktrees(fleet, workers=workers, layout="fleet"))
    finally:
        service.close()

    assert result["worktree_count"] == 3 * repository_count
    assert repository_pools == [min(workers, repository_count)]
    assert checkout_pools == expected_checkout_pools
