# Ticket 087: Adopt new-project 0.20.162 and current docs standard pin

- **ID**: ticket-087
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-11-18

## Goal and scope

Adopt wellmanifest/new-project 0.20.162 (from 0.20.156). It inventories the
managed `continuity-namespaces.md` copy for the docs checker and stops
`baseline` demanding unprovable S3 for worktrees, logs and docs.

Move `.governance/docs.json` from docs revision `ebe7501` to `0714f71` (policy
digest verified). The old checker rejected the metadata of new-project managed
copies (`DOCS_METADATA`). With both changes the wellmanifest/docs checker
reports `ok: true` for diagit.

Standard records and the DSL manifest are rebound to the new digests. Only the
four S4 gaps remain (rulesets return HTTP 403 on this private repository).

## Acceptance criteria

- [ ] AC-1: Goal reports the target up-to-date at 0.20.162.
- [ ] AC-2: The pack check reports only the four S4 gaps; the docs checker reports `ok: true`.
- [ ] AC-3: `project/governance-check.sh` passes.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 36/100 |
| Complexity | M |
| Estimated effort | 37 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
