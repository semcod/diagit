# Ticket 064: Add fleet ticket backlog radar model and CLI projection

- **ID**: ticket-064
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-10-18

SESSION_EXECUTION_AUTHORIZATION: Authorized by user in active session to create the fleet ticket backlog radar model and CLI projection in diagit.

## Goal and scope

Add `src/diagit/infrastructure/ticket_radar.py`, CLI subcommand `diagit fleet ticket-radar`, and unit tests `tests/test_ticket_radar.py` to compute a deterministic multi-axis radar model of ticket states (`open`, `closed`, `queued`, `in_progress`, `blocked` by category, and `active_worktrees`) across organizations and repositories, with JSON, JSONL, Markdown, SVG, and PNG projections.

## Acceptance criteria

- [x] AC-01: Scope is approved and `diagit fleet ticket-radar` produces deterministic JSON, Markdown, SVG, and PNG projections passing unit and governance checks.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
