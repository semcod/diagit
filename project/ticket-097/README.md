# Ticket 097: Make resumed audit test independent of host scheduling

- **ID**: ticket-097
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-11-29

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION: continue repairing autonomous delivery.
Trigger the interruption in the resumed audit test after the first observation
is persisted. The test should exercise resume without assuming how quickly the
host schedules Git probes.

## Acceptance criteria

- [x] AC-01: Interruption waits for the first persisted observation.
- [x] AC-02: Resume, duplicate completion and interrupted discovery checks remain.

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
