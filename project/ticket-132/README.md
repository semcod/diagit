# Ticket 132: Attach the shared incident record to audit findings on the current head

- **ID**: ticket-132
- **Owner**: agent:claude
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-17

## Goal and scope

PLF-057 (cotutorial/cotutorial#244), part of PLF-055 (#241). Diagit wrote its
audit findings to URTLog without the shared subactor.diagnostic-finding/v1
record (D03). In the PLF-032 acceptance a test had to build it.

## Acceptance criteria

- [x] AC-01: A warning, error or critical finding verified on the current head carries a D03 record when URTLOG_INCIDENT_OWNER and URTLOG_INCIDENT_ENVIRONMENT are valid.
- [x] AC-02: Its fingerprint equals Observability's incident-evidence.mjs; a uv.lock version drift uses the shared lock-file/pin-drift vocabulary with monag.
- [x] AC-03: Informational findings, unconfigured hosts and reports about an old commit get no record.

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
