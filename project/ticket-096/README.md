# Ticket 096: Read Git status once per worktree observation

- **ID**: ticket-096
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-11-29

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION: continue repairing autonomous delivery.
Read Git status once per present checkout and use that observation for the dirty
flag and file counts. This removes duplicate index and worktree traversal from
the fleet scan invoked by Doctor.

## Acceptance criteria

- [x] AC-01: The observation invokes `git status` once per present checkout.
- [x] AC-02: Dirty status and changed and untracked file counts are preserved.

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
| Estimated effort | 51 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
