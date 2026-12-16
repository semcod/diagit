# Ticket 119: Use the run and repository key for bounded saved report lookups

- **ID**: ticket-119
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-12-16

## Goal and scope

Use the composite repository key from completed runs for saved report reads. Reuse existing SQLite indexes with no projection migration.

SESSION_EXECUTION_AUTHORIZATION: user requested continued rollout and performance improvements with semcod/bottlenecks.

## Acceptance criteria

- [x] AC-01: Return the latest completed report containing the requested repository, including sparse and missing reports.
- [x] AC-02: Verify the lookup avoids a full snapshot scan and measure operation count using a read-only projection.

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
