# Ticket 122: Restore strict mypy on main after ticket-120

- **ID**: ticket-122
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-16

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under the user request to fix what blocks the GitEv refactoring work. Since ticket-120 the verify workflow fails on main with three strict mypy errors, which also fails every open pull request.

## Acceptance criteria

- [x] AC-01: `mypy src tests` passes (81 files) with annotations only; no behaviour changes.
- [x] AC-02: ruff and the full suite pass (275 passed, 18 skipped).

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
