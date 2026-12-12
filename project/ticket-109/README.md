# Ticket 109: Set the idle takeover threshold to 10 minutes

- **ID**: ticket-109
- **Owner**: agent:claude
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-12

## Goal and scope

Set `coordination.idleTakeover.idleMinutes` from 15 to 10 in `.governance/manifest.json`.
The owner asked for this on 2026-12-12, permanently, for existing repositories too.
The matching default is wellmanifest/new-project#755; an upgrade of the standard
keeps the value set here. Nothing else in the policy changes.

## Acceptance criteria

- [x] AC-01: The manifest carries 10 minutes and the governance gate passes.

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
