# Ticket 095: Bound parallel Git worktree probes by fleet worker budget

- **ID**: ticket-095
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-11-29

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION: continue repairing autonomous delivery.
Bound the Git worktree probes that Doctor invokes through DiagIt so the caller
controls fleet concurrency even when individual repositories have linked worktrees.

## Acceptance criteria

- [x] AC-01: The fleet observation shares its worker budget across both probe levels.
- [x] AC-02: A one worker request serializes repository and checkout probes.
- [x] AC-03: Existing observations still cover every registered checkout.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 52/100 |
| Complexity | M |
| Estimated effort | 54 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
