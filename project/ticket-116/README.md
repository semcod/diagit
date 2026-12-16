# Ticket 116: Read Diagit snapshots from bounded ApiFit requests and show freshness

- **ID**: ticket-116
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-12-16

## Goal and scope

Resolve bounded read-only requests to native data. Preserve non-executing previews and avoid invoking shells or dispatching unknown commands.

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
| Impact score | 56/100 |
| Complexity | M |
| Estimated effort | 57 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
