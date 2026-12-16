# Ticket 118: Distinguish stale audit findings from local checks in Diagit ask

- **ID**: ticket-118
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-12-16

## Goal and scope

Separate historical findings from bounded verification of local Python lock versions. Explain the scope and pagination of saved findings without running an audit.

SESSION_EXECUTION_AUTHORIZATION: user requested ongoing ApiFit pilot improvements and supplied Diagit output with stale lock drift and an ambiguous explanation.

## Acceptance criteria

- [x] AC-01: Label stale findings and report local version evidence only for a matching checkout. Preserve the saved report.
- [x] AC-02: Explain the read-free mode and verify repository names, totals and pagination for the latest audit.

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
