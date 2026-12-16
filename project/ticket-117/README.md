# Ticket 117: Wire Diagit ask read mode and preview options into the CLI and DSL manifest

- **ID**: ticket-117
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-12-16

## Goal and scope

Expose the tested ask read path and its explicit preview, explanation and JSON flags, then refresh the parser digest.

SESSION_EXECUTION_AUTHORIZATION: user asked to continue automatic reads in Planfile and Diagit ask, with preview, explanation, JSON, safe handling of changes and local d1:2b assistance.

## Acceptance criteria

- [x] AC-01: Read actual data for supported natural-language queries with human and machine output, respecting project or snapshot scope.
- [x] AC-02: Verify explicit preview, explanations and refusals without unauthorized operations or writes to project data.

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
