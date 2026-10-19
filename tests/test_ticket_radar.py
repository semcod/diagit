"""Unit tests for fleet and repository ticket backlog radar."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

from diagit.cli import main
from diagit.infrastructure.ticket_radar import (
    SCHEMA,
    build_fleet_ticket_radar,
    render_radar_markdown,
    render_radar_png_base64,
    render_radar_svg,
)


def _setup_mock_fleet(tmp_path: Path) -> Path:
    # 1. Ungoverned repo with runnable (queued), in_progress, closed, and human-blocked tickets
    repo_a = tmp_path / "semcod" / "alpha"
    (repo_a / ".git").mkdir(parents=True)
    sprints_a = repo_a / ".planfile" / "sprints"
    sprints_a.mkdir(parents=True)
    (sprints_a / "current.yaml").write_text(
        """
tickets:
  - id: PLF-001
    title: Implement feature A
    status: open
    executor: llm
  - id: PLF-002
    title: Active work item
    status: in_progress
    executor: llm
  - id: PLF-003
    title: Needs human decision
    status: open
    executor: human
  - id: PLF-004
    title: Finished item
    status: done
    executor: llm
""",
        encoding="utf-8",
    )

    # 2. Governed repo with primary checkout blocker vs matching worktree
    repo_b = tmp_path / "subactor" / "beta"
    (repo_b / ".git" / "new-project").mkdir(parents=True)
    (repo_b / ".governance").mkdir(parents=True)
    (repo_b / "project").mkdir(parents=True)
    (repo_b / "project" / "new-ticket.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    (repo_b / ".worktrees" / "ticket-010--ready-branch").mkdir(parents=True)
    sprints_b = repo_b / ".planfile" / "sprints"
    sprints_b.mkdir(parents=True)
    (sprints_b / "current.yaml").write_text(
        """
tickets:
  - id: ticket-010
    title: Governed ticket with worktree
    status: open
    executor: llm
  - id: ticket-011
    title: Governed ticket without worktree
    status: open
    executor: llm
""",
        encoding="utf-8",
    )
    (repo_b / ".git" / "new-project" / "terminal-receipts.json").write_text(
        json.dumps(
            {
                "receipts": [
                    {
                        "ticket": "ticket-009",
                        "outcome": "merged",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    t9 = repo_b / "project" / "ticket-009"
    t9.mkdir(parents=True)
    (t9 / "README.md").write_text("- **Status**: IN_PROGRESS\n", encoding="utf-8")
    return tmp_path


def test_build_fleet_ticket_radar_counts_and_axes(tmp_path: Path) -> None:
    root = _setup_mock_fleet(tmp_path)
    report = build_fleet_ticket_radar(root)
    assert report["schema"] == SCHEMA
    assert report["repositories_with_tickets"] == 2

    fleet = report["fleet"]
    assert fleet["total"] == 7
    assert fleet["closed"] == 2  # PLF-004 + ticket-009 (via terminal receipt)
    assert fleet["in_progress"] == 1  # PLF-002
    assert fleet["open"] == 4  # PLF-001, PLF-003, ticket-010, ticket-011
    assert fleet["queued"] == 2  # PLF-001 + ticket-010 (has matching worktree)
    assert fleet["blocked"] == 2  # PLF-003 (human) + ticket-011 (governed_primary_checkout)
    assert fleet["blockers"]["requires_human_input"] == 1
    assert fleet["blockers"]["governed_primary_checkout"] == 1
    assert fleet["active_worktrees"] == 1

    axes = fleet["axes"]
    for axis_key in ("closed", "queued", "in_progress", "open", "unblocked", "worktree_hygiene"):
        assert axis_key in axes
        assert 1 <= axes[axis_key]["level"] <= 5
        assert 0.0 <= axes[axis_key]["percent"] <= 100.0


def test_render_svg_png_and_markdown(tmp_path: Path) -> None:
    root = _setup_mock_fleet(tmp_path)
    report = build_fleet_ticket_radar(root)

    svg = render_radar_svg(report)
    assert svg.startswith("<svg ")
    assert "Fleet Ticket Backlog Radar" in svg

    png_b64 = render_radar_png_base64(report)
    png_bytes = base64.b64decode(png_b64)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")

    md = render_radar_markdown(report)
    assert "semcod/*" in md
    assert "subactor/*" in md
    assert "governed_primary_checkout" in md


def test_cli_fleet_ticket_radar_writes_output_dir(tmp_path: Path, capsys: Any) -> None:
    root = _setup_mock_fleet(tmp_path)
    out_dir = tmp_path / "out"
    rc = main(
        [
            "fleet",
            "ticket-radar",
            "--root",
            str(root),
            "--output-dir",
            str(out_dir),
            "--summary-only",
        ]
    )
    assert rc == 0
    captured = json.loads(capsys.readouterr().out)
    assert captured["schema"] == SCHEMA
    assert "repositories" not in captured
    assert (out_dir / "radar.json").is_file()
    assert (out_dir / "radar.md").is_file()
    assert (out_dir / "radar.svg").is_file()
    assert (out_dir / "radar.png").is_file()


def test_history_deduplication_and_admissibility_blockers(tmp_path: Path) -> None:
    repo = tmp_path / "semcod" / "prefact"
    (repo / ".git").mkdir(parents=True)
    (repo / ".governance").mkdir(parents=True)
    (repo / ".governance" / "manifest.json").write_text("{}", encoding="utf-8")
    sprints = repo / ".planfile" / "sprints"
    sprints.mkdir(parents=True)
    (sprints / "history-202610.yaml").write_text(
        """
tickets:
  - id: PLF-015
    title: Already completed in history
    status: done
    executor: llm
""",
        encoding="utf-8",
    )
    (sprints / "current.yaml").write_text(
        """
tickets:
  - id: PLF-015
    title: Stale open copy in current
    status: open
    executor: llm
  - id: PLF-016
    title: "[OPERATOR] Bootstrap pipeline"
    status: open
    executor: llm
  - id: PLF-017
    title: "Refactor foo.py to resolve high cyclomatic complexity"
    status: open
    executor: llm
  - id: PLF-018
    title: Governed primary checkout without worktree
    status: open
    executor: llm
""",
        encoding="utf-8",
    )
    report = build_fleet_ticket_radar(tmp_path)
    fleet = report["fleet"]
    assert fleet["total"] == 4
    assert fleet["closed"] == 1  # PLF-015 deduplicated from history
    assert fleet["open"] == 3
    assert fleet["queued"] == 0
    assert fleet["blockers"]["requires_operator_pipeline"] == 1
    assert fleet["blockers"]["requires_architectural_split"] == 1
    assert fleet["blockers"]["governed_primary_checkout"] == 1

    from diagit.infrastructure.ticket_radar import inspect_repository_ticket_radar

    single = inspect_repository_ticket_radar(repo)
    assert "_counts" not in single
    assert json.loads(json.dumps(single))["repository"] == "semcod/prefact"

    none_orgs_report = build_fleet_ticket_radar(tmp_path, organizations=None, repositories=None)
    assert none_orgs_report["repositories_with_tickets"] == 1
    org_root_report = build_fleet_ticket_radar(tmp_path / "semcod", organizations=None)
    assert org_root_report["repositories_with_tickets"] == 1
    assert org_root_report["repositories"][0]["repository"] == "semcod/prefact"

    # Org directory containing a 'project' sub-repository or stray .planfile must still traverse child repos
    (tmp_path / "semcod" / "project" / ".git").mkdir(parents=True)
    (tmp_path / "semcod" / ".planfile").mkdir(parents=True)
    multi_org_report = build_fleet_ticket_radar(tmp_path, organizations=("semcod",))
    assert multi_org_report["repositories_with_tickets"] == 1
    assert multi_org_report["repositories"][0]["repository"] == "semcod/prefact"



