# Ticket 133: Type the incident record tests so the verify gate passes on main

- **ID**: ticket-133
- **Owner**: agent:claude
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-17

## Goal and scope

semcod/diagit#131 (ticket-132) was merged at head 4c0c115, before its mypy
fix. `verify` on main (c1bde77) fails: CI runs mypy over tests without the
optional urtlog package, and the new test imported urtlog.store directly with
unannotated fixtures.

## Acceptance criteria

- [x] AC-01: `python -m mypy src tests` passes with and without urtlog installed.
- [x] AC-02: The incident-record tests still run (9 with test_urtlog_bridge.py) and are skipped when urtlog is absent.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 48/100 |
| Complexity | M |
| Estimated effort | 44 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
