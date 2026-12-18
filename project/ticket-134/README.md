# Ticket 134: Make the audit budget test independent of host load

- **ID**: ticket-134
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-18

## Goal and scope

cotutorial issue #266 (PLF-36518). The test allowed the budget plus one second of wall-clock time, so a
busy host failed it without a code change (1.86 s against 1.8 s).

SESSION_EXECUTION_AUTHORIZATION: the owner asked for this ticket (2026-12-18).

## Acceptance criteria

- [x] AC-01: The limit does not depend on how busy the host is.
- [x] AC-02: The test still fails when the budget does not stop a hung git call.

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
