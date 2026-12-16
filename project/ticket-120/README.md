# Ticket 120: Bind Diagit report freshness and event export to the audited revision

- **ID**: ticket-120
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-12-16

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under CoTutorial PLF-026 / #186. Present audit provenance using the existing read-only projection. Prevent stale Git snapshots from becoming fresh URTLog findings. Preserve query and preview compatibility.

## Acceptance criteria

- [x] AC-01: Read provenance from the run that produced the snapshot and verify its local HEAD at publication.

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
| Estimated effort | 60 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
