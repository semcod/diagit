# Ticket 065: Align ticket_radar admissibility and history deduplication with willops

- **ID**: ticket-065
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-10-18

SESSION_EXECUTION_AUTHORIZATION: Authorized by user in active session to align ticket_radar admissibility and history deduplication with willops.

## Goal and scope

Align `_classify_open_blocker` and `inspect_repository_ticket_radar` in `src/diagit/infrastructure/ticket_radar.py` with `willops` Koru admissibility rules (`.governance/manifest.json` governed checkout detection, `history-*.yaml` done status deduplication before `current.yaml`, operator pipeline and architectural split title/label heuristics, and unborn Git HEAD detection).

## Acceptance criteria

- [x] AC-01: Scope is approved and `diagit fleet ticket-radar` matches `willops.koru.inspect_tasks` admissibility and history deduplication rules.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
