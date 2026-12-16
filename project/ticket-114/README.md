# Ticket 114: Keep Diagit window baseline selection typed under strict mypy

- **ID**: ticket-114
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-16

## Goal and scope

Keep the newest matching baseline selection lazy and explicitly typed. Strict mypy 2.5 reports no-any-return at projection.py line 971 on both main and the ApiFit pilot.

SESSION_EXECUTION_AUTHORIZATION: Resolve the Diagit verification prerequisite of the requested ApiFit pilot.

## Acceptance criteria

- [x] AC-01: Strict mypy checks the entire source and test trees without a suppression.
- [x] AC-02: Existing baseline scope and window comparison tests preserve selection and fallback behavior.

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
