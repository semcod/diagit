from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from diagit.control_dsl import ControlPlanError, worktree_prune_plan
from diagit.infrastructure.local_git_control import LocalGitControl, LocalGitControlError
from diagit.infrastructure.subllm_review import classify_branches, explain_overlap, review_plan
from diagit.infrastructure.worktree_probe import derive_worktree_findings, stale_registrations


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ("git", "-C", str(repo), *args), check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def codes(repo: Path) -> list[str]:
    return [item.code for item in derive_worktree_findings(repo)]


def evidence(repo: Path, code: str) -> list[dict[str, str]]:
    return [dict(item.evidence) for item in derive_worktree_findings(repo) if item.code == code]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "demo"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "config", "user.name", "Test")
    git(root, "config", "user.email", "test@example.invalid")
    # A file wide enough that two edits can land far apart and still merge.
    (root / "wide.txt").write_text("top\n" + "\n" * 20 + "bottom\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-m", "initial")
    return root


def test_clean_repository_reports_nothing(repo: Path) -> None:
    assert codes(repo) == []


def test_edits_to_different_regions_do_not_conflict(repo: Path, tmp_path: Path) -> None:
    left, right = tmp_path / "wt-a", tmp_path / "wt-b"
    git(repo, "worktree", "add", "-b", "ticket/010", str(left))
    git(repo, "worktree", "add", "-b", "ticket/011", str(right))
    lines = (repo / "wide.txt").read_text(encoding="utf-8").split("\n")
    (left / "wide.txt").write_text("\n".join(["A changed the top", *lines[1:]]), encoding="utf-8")
    tail = list(lines)
    tail[-2] = "B changed the bottom"
    (right / "wide.txt").write_text("\n".join(tail), encoding="utf-8")
    git(left, "commit", "-am", "A")
    git(right, "commit", "-am", "B")
    assert "WORKTREE_OVERLAP" not in codes(repo)


def test_edits_to_the_same_lines_conflict(repo: Path, tmp_path: Path) -> None:
    left, right = tmp_path / "wt-a", tmp_path / "wt-b"
    git(repo, "worktree", "add", "-b", "ticket/010", str(left))
    git(repo, "worktree", "add", "-b", "ticket/011", str(right))
    (left / "wide.txt").write_text("A rewrote everything\n", encoding="utf-8")
    (right / "wide.txt").write_text("B rewrote everything differently\n", encoding="utf-8")
    git(left, "commit", "-am", "A")
    git(right, "commit", "-am", "B")
    rows = evidence(repo, "WORKTREE_OVERLAP")
    assert len(rows) == 1, rows
    assert rows[0]["conflicting_paths"] == "wide.txt"
    assert {rows[0]["left_branch"], rows[0]["right_branch"]} == {"ticket/010", "ticket/011"}


def test_a_branch_never_conflicts_with_its_own_ancestor(repo: Path, tmp_path: Path) -> None:
    base, stacked = tmp_path / "wt-base", tmp_path / "wt-stacked"
    git(repo, "worktree", "add", "-b", "ticket/010", str(base))
    (base / "wide.txt").write_text("A rewrote everything\n", encoding="utf-8")
    git(base, "commit", "-am", "A")
    git(repo, "worktree", "add", "-b", "ticket/012", str(stacked), "ticket/010")
    (stacked / "wide.txt").write_text("A rewrote everything\nand one more line\n", encoding="utf-8")
    git(stacked, "commit", "-am", "stacked")
    assert "WORKTREE_OVERLAP" not in codes(repo)


def test_merged_clean_worktree_is_a_leftover_not_a_writer(repo: Path, tmp_path: Path) -> None:
    leftover = tmp_path / "wt-leftover"
    git(repo, "worktree", "add", "-b", "ticket/013", str(leftover), "main")
    found = codes(repo)
    assert "WORKTREE_LEFTOVER" in found
    assert "WORKTREE_OVERLAP" not in found


def test_orphan_local_branch_is_reported(repo: Path) -> None:
    git(repo, "branch", "spent/already-merged")
    rows = evidence(repo, "ORPHAN_LOCAL_BRANCH")
    assert rows and rows[0]["branches"] == "spent/already-merged"
    assert rows[0]["default_ref"] == "main"


def test_stale_registration_is_reported_and_plannable(repo: Path, tmp_path: Path) -> None:
    doomed = tmp_path / "wt-doomed"
    git(repo, "worktree", "add", "-b", "ticket/014", str(doomed))
    subprocess.run(("rm", "-rf", str(doomed)), check=True)
    rows = evidence(repo, "WORKTREE_STALE_REGISTRATION")
    assert rows and rows[0]["count"] == "1"
    assert [entry.path.name for entry in stale_registrations(repo)] == ["wt-doomed"]


def test_prune_applies_exactly_and_reads_back(repo: Path, tmp_path: Path) -> None:
    doomed, kept = tmp_path / "wt-doomed", tmp_path / "wt-kept"
    git(repo, "worktree", "add", "-b", "ticket/014", str(doomed))
    git(repo, "worktree", "add", "-b", "ticket/015", str(kept))
    subprocess.run(("rm", "-rf", str(doomed)), check=True)

    receipt, read_back = LocalGitControl().prune_worktree_registrations(str(repo), ["wt-doomed"])
    assert receipt == "pruned:1"
    assert "wt-doomed" in read_back and read_back.startswith("git://")
    assert stale_registrations(repo) == []
    # The surviving worktree is untouched.
    assert kept.is_dir()
    assert "wt-kept" in git(repo, "worktree", "list")


def test_prune_refuses_when_the_pruneable_set_moved(repo: Path, tmp_path: Path) -> None:
    doomed = tmp_path / "wt-doomed"
    git(repo, "worktree", "add", "-b", "ticket/014", str(doomed))
    subprocess.run(("rm", "-rf", str(doomed)), check=True)
    with pytest.raises(LocalGitControlError, match="changed since planning"):
        LocalGitControl().prune_worktree_registrations(str(repo), ["wt-doomed", "wt-ghost"])


def test_plan_pins_the_registrations_and_uses_local_read_back() -> None:
    plan = worktree_prune_plan(
        repository_id="example/demo",
        repository_path="/tmp/demo",
        registrations=["wt-b", "wt-a"],
    )
    action = plan.actions[0]
    assert action.parameters["registrations"] == "wt-a,wt-b"
    assert action.parameters["expected_count"] == "2"
    assert plan.authority_required and plan.independent_validation_required
    assert plan.process_envelope.eql[0].expected == "local_state_read_back_verified"
    assert list(plan.process_envelope.eql[0].verified_by_control) == ["git:independent-read-back"]
    assert plan.process_envelope.aql[0].model == "diagit-local-git-governance.pl.aql"


@pytest.mark.parametrize("registrations", [[], ["../escape"], ["a/b"], ["-flag"], ["dup", "dup"]])
def test_plan_rejects_unsafe_registrations(registrations: list[str]) -> None:
    with pytest.raises(ControlPlanError):
        worktree_prune_plan(
            repository_id="example/demo",
            repository_path="/tmp/demo",
            registrations=registrations,
        )


def test_advisories_degrade_instead_of_raising(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DIAGIT_ADVISORY_TIMEOUT_SEC", "1")
    monkeypatch.setenv("OQLLM_CONFIG_DIR", "/nonexistent")
    monkeypatch.delenv("OQLLM_API_KEY", raising=False)
    monkeypatch.delenv("OQLLM_URL", raising=False)
    for advisory in (
        explain_overlap({"left_branch": "a", "right_branch": "b", "conflicting_paths": "x"}),
        classify_branches("example/demo", ["fix/x"], "main"),
        review_plan({"plan_id": "p"}, []),
    ):
        assert advisory.status in {"advisory", "advisory_unavailable"}
        if not advisory.available:
            assert advisory.unavailable_reason
        assert set(advisory.as_dict()) == {
            "role", "status", "model", "summary", "items", "unavailable_reason"
        }


def test_generated_plan_is_registered_so_apply_accepts_it(
    repo: Path, tmp_path: Path
) -> None:
    """apply_plan refuses a plan the event store never saw."""
    from diagit.application.control_service import ControlService
    from diagit.application.service import AuditService
    from diagit.messages import AuditFleet

    fleet = tmp_path / "root" / "demo-org" / "demo"
    fleet.parent.mkdir(parents=True)
    subprocess.run(("cp", "-a", str(repo), str(fleet)), check=True)
    git(fleet, "remote", "add", "origin", "git@example.invalid:demo-org/demo.git")
    doomed = tmp_path / "doomed"
    git(fleet, "worktree", "add", "-b", "ticket/020", str(doomed))
    subprocess.run(("rm", "-rf", str(doomed)), check=True)

    state = tmp_path / "state"
    audit = AuditService(state)
    audit.execute(AuditFleet(root=tmp_path / "root"))
    audit.close()

    service = ControlService(state, github=None)  # type: ignore[arg-type]
    try:
        result = service.generate_worktree_plans(tmp_path / "plans")
        assert result["count"] == 1, result
        plan_id = result["plans"][0]["plan_id"]
        registered = service.projection.control_plan_state(plan_id)
        assert registered is not None, "plan generation must be recorded"
        assert registered[0] == result["plans"][0]["digest"]
    finally:
        service.close()
def test_advisory_request_uses_api_oqllm(monkeypatch: pytest.MonkeyPatch) -> None:
    from io import BytesIO

    from diagit.infrastructure.subllm_review import review_plan

    monkeypatch.setenv("OQLLM_API_KEY", "test-key")
    monkeypatch.delenv("OQLLM_URL", raising=False)

    class Opener:
        def open(self, request: Any, timeout: float) -> BytesIO:
            assert request.full_url == "https://api.oqllm.com/v1/chat/completions"
            assert request.headers["Authorization"] == "Bearer test-key"
            body = json.loads(request.data)
            assert body["model"] == "qwen3.5:4b" and body["reasoning_effort"] == "none"
            content = json.dumps({"verdict": "agree", "summary": "ok", "concerns": []})
            return BytesIO(json.dumps({
                "model": "qwen3.5:4b",
                "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
            }).encode())

    monkeypatch.setattr("urllib.request.build_opener", lambda *args, **kwargs: Opener())
    advisory = review_plan({"plan_id": "p"}, [])
    assert advisory.status == "advisory" and advisory.model == "qwen3.5:4b"
    assert advisory.summary == "ok"
