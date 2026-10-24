"""Regression evidence for repository-root audit admission and read-only coverage."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import pytest

from diagit.application.service import AuditService
from diagit.cli import main
from diagit.messages import AuditFleet, RebuildProjection


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ("git", "-C", str(repo), *args),
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _object_store_files(repo: Path) -> set[Path]:
    objects_root = repo / ".git" / "objects"
    return {
        path.relative_to(objects_root)
        for path in objects_root.rglob("*")
        if path.is_file()
    }


def test_exact_checkout_and_linked_worktree_return_unsupported_root(
    fleet: Path, tmp_path: Path
) -> None:
    repository = fleet / "example" / "demo"
    linked_parent = tmp_path / "linked-org"
    linked_parent.mkdir(parents=True)
    linked_checkout = linked_parent / "demo-wt"
    _git(repository, "worktree", "add", "-b", "ticket/001-linked", str(linked_checkout))

    service = AuditService(tmp_path / "state")
    try:
        primary_res = service.execute(AuditFleet(repository, workers=1))
        assert primary_res["status"] == "failed"
        assert primary_res["code"] == "unsupported_root"
        assert primary_res["repository_count"] == 0
        canonical = primary_res["canonical_invocation"]
        tokens = shlex.split(canonical)
        assert tokens[:2] == ["diagit", "audit"]

        linked_res = service.execute(AuditFleet(linked_checkout, workers=1))
        assert linked_res["status"] == "failed"
        assert linked_res["code"] == "unsupported_root"
        assert linked_res["repository_count"] == 0
    finally:
        service.close()

    stream = StringIO()
    with patch("sys.stdout", stream):
        code = main(["--state-dir", str(tmp_path / "cli-state"), *tokens[1:], "--workers", "1"])
    assert code == 0
    payload = json.loads(stream.getvalue())
    assert payload["status"] == "complete"
    assert payload["repository_count"] == 1


def test_admission_distinguishes_empty_selection_missing_unreadable_invalid_and_zero_coverage(
    fleet: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AuditService(tmp_path / "state")
    try:
        empty_sel = service.execute(
            AuditFleet(fleet, layout="fleet", repositories=("example/missing",), workers=1)
        )
        assert empty_sel["status"] == "empty_selection"
        assert empty_sel["code"] == "empty_selection"
        assert empty_sel["repository_count"] == 0

        missing = service.execute(AuditFleet(tmp_path / "does-not-exist", workers=1))
        assert missing["status"] == "failed"
        assert missing["code"] == "missing_root"

        not_dir = tmp_path / "file.txt"
        not_dir.write_text("x\n", encoding="utf-8")
        invalid_root = service.execute(AuditFleet(not_dir, workers=1))
        assert invalid_root["status"] == "failed"
        assert invalid_root["code"] == "invalid_root"

        empty_dir = tmp_path / "empty-fleet"
        empty_dir.mkdir()
        zero_cov = service.execute(AuditFleet(empty_dir, layout="fleet", workers=1))
        assert zero_cov["status"] == "failed"
        assert zero_cov["code"] == "zero_coverage"

        broken_repo = fleet / "example" / "broken"
        broken_repo.mkdir(parents=True)
        (broken_repo / ".git").write_text("gitdir: /nonexistent/gitdir\n", encoding="utf-8")
        invalid_git = service.execute(
            AuditFleet(fleet, layout="fleet", repositories=("example/broken",), workers=1)
        )
        assert invalid_git["status"] == "failed"
        assert invalid_git["code"] == "invalid_git_root"

        excluded_ok = service.execute(
            AuditFleet(
                fleet,
                layout="fleet",
                excluded_repositories=("example/broken",),
                workers=1,
            )
        )
        assert excluded_ok["status"] == "complete"
        assert excluded_ok["repository_count"] == 1

        rebuilt = service.execute(RebuildProjection())
        assert rebuilt["status"] == "rebuilt"

        unreadable_dir = tmp_path / "unreadable"
        unreadable_dir.mkdir()
        original_iterdir = Path.iterdir

        def _deny_iterdir(self: Path):  # type: ignore[no-untyped-def]
            if self == unreadable_dir:
                raise PermissionError("simulated permission denied")
            return original_iterdir(self)

        monkeypatch.setattr(Path, "iterdir", _deny_iterdir)
        unreadable = service.execute(AuditFleet(unreadable_dir, layout="fleet", workers=1))
        assert unreadable["status"] == "failed"
        assert unreadable["code"] == "unreadable_root"
    finally:
        service.close()


def test_cli_and_events_preserve_zero_coverage_rejection(
    fleet: Path, tmp_path: Path
) -> None:
    state_dir = tmp_path / "state"
    repository = fleet / "example" / "demo"

    fail_stream = StringIO()
    with patch("sys.stdout", fail_stream):
        fail_code = main(
            ["--state-dir", str(state_dir), "audit", "--root", str(repository), "--workers", "1"]
        )
    assert fail_code == 1
    fail_payload = json.loads(fail_stream.getvalue())
    assert fail_payload["status"] == "failed"
    assert fail_payload["code"] == "unsupported_root"

    empty_stream = StringIO()
    with patch("sys.stdout", empty_stream):
        empty_code = main(
            [
                "--state-dir",
                str(state_dir),
                "audit",
                "--root",
                str(fleet),
                "--layout",
                "fleet",
                "--repository",
                "example/absent",
                "--workers",
                "1",
            ]
        )
    assert empty_code == 0
    empty_payload = json.loads(empty_stream.getvalue())
    assert empty_payload["status"] == "empty_selection"
    assert empty_payload["code"] == "empty_selection"

    service = AuditService(state_dir)
    try:
        assert list(service.store.events()) == []
    finally:
        service.close()


def test_read_only_audit_preserves_git_index(fleet: Path, tmp_path: Path) -> None:
    repository = fleet / "example" / "demo"
    wt_a = tmp_path / "wt-a"
    wt_b = tmp_path / "wt-b"
    _git(repository, "worktree", "add", "-b", "ticket/001-alpha", str(wt_a))
    (wt_a / "README.md").write_text("# Alpha change\n", encoding="utf-8")
    _git(wt_a, "add", "README.md")
    _git(wt_a, "commit", "-m", "alpha")

    _git(repository, "worktree", "add", "-b", "ticket/002-beta", str(wt_b))
    (wt_b / "README.md").write_text("# Beta conflicting change\n", encoding="utf-8")
    _git(wt_b, "add", "README.md")
    _git(wt_b, "commit", "-m", "beta")

    tracked = repository / "README.md"
    untracked = repository / "UNTRACKED.tmp"
    untracked.write_text("keep-me\n", encoding="utf-8")
    # A clean file with stale stat data forces status to refresh the index
    # unless every downstream Git probe disables optional writes.
    original = tracked.stat()
    os.utime(tracked, ns=(original.st_atime_ns, original.st_mtime_ns + 2_000_000_000))

    index = repository / ".git" / "index"
    config = repository / ".git" / "config"
    head = repository / ".git" / "HEAD"
    before_index = index.read_bytes()
    before_config = config.read_bytes()
    before_head = head.read_bytes()
    before_refs = _git(repository, "for-each-ref")
    before_objects = _object_store_files(repository)

    service = AuditService(tmp_path / "state")
    try:
        failed = service.execute(AuditFleet(repository, workers=1))
        assert failed["status"] == "failed"
        result = service.execute(AuditFleet(fleet, layout="fleet", workers=1))
        assert result["status"] == "complete"
        assert index.read_bytes() == before_index
        assert config.read_bytes() == before_config
        assert head.read_bytes() == before_head
        assert _git(repository, "for-each-ref") == before_refs
        assert _object_store_files(repository) == before_objects
        assert tracked.read_text(encoding="utf-8") == "# Demo\n"
        assert untracked.read_text(encoding="utf-8") == "keep-me\n"
    finally:
        service.close()
