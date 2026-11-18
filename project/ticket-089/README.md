# Ticket 089: Report the next offset for truncated audit findings

- **ID**: ticket-089
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-11-18

## Goal and scope

Complete the pagination portion of PLF-002 after the ownership repair in #85. SESSION_EXECUTION_AUTHORIZATION covers the CLI response, the matching parser-contract digest, tests and independent publication.

## Acceptance criteria

- [x] AC-01: The JSON response gives callers the number returned and the offset of the next page when more findings are available.
- [x] AC-02: Completed, empty, and invalid audits return a null continuation when findings have been requested and no further page is available.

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
