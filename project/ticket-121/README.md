# Ticket 121: Split parse_process_uri into one helper per URI family

- **ID**: ticket-121
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-16

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under the user request to refactor semcod libraries with GitEv (programme wave B). parse_process_uri was an 82-line hotspot; GitEv's deterministic extraction splits it per URI family without a model.

## Acceptance criteria

- [x] AC-01: parse_process_uri keeps scheme checks and dispatches to one private helper per URI family (fleet, repository, projection, forge, github).
- [x] AC-02: Every message, default and error text is unchanged; the full suite passes (275 passed, 18 skipped).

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
