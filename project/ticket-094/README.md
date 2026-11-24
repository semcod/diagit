# Ticket 094: Detect version drift in the root uv package during release audits (PLF-21656)

- **ID**: ticket-094
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-11-24

## Goal and scope

PLF-21656 under workspace PLF-25979. Compare the root pyproject package to its editable or virtual root in uv.lock during the existing local release audit.

## Acceptance criteria

- [x] AC-01: Reproduce the Koru version drift with evidence from both files. Verify the repaired checkout, equivalent versions and unrelated packages.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 64/100 |
| Complexity | L |
| Estimated effort | 70 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
