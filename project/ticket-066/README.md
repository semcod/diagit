# Ticket 066: Ensure inspect_repository_ticket_radar returns strictly JSON-serializable dict

- **ID**: ticket-066
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-10-18

SESSION_EXECUTION_AUTHORIZATION: Authorized by user in active session to ensure inspect_repository_ticket_radar returns a strictly JSON-serializable dictionary.

## Goal and scope

Remove the internal `_counts: TicketCounts` dataclass instance from the dictionary returned by `inspect_repository_ticket_radar(repo_path)` so callers (such as Willman's `runner.py` and `willops`) can serialize single-repository radar results directly with `json.dumps`.

## Acceptance criteria

- [x] AC-01: `json.dumps(inspect_repository_ticket_radar(repo_path))` succeeds without `TypeError` and `tests/test_ticket_radar.py` passes.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
