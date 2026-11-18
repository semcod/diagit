# Ticket 085: Point governance adoption doc at semcod/diagit

- **ID**: ticket-085
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-11-18

## Goal and scope

`docs/information/governance-adoption.md` still named `subactor/diagit` as
owner and affected repository after the move to `semcod/diagit`. The
wellmanifest/docs checker rejected it with `DOCS_OWNER` ("cross-repository
deliverables belong to subactor/docs").

The change points the metadata at `semcod/diagit`, bumps the document version
to 3, and sets `updated`/`review_after` so the dates are ordered. The historical
body is kept, with one sentence noting the move.

## Acceptance criteria

- [ ] AC-01: The docs checker reports no finding for this document with the
  pinned (`ebe7501`) and current (`0714f71`) standard revisions.
- [ ] AC-02: `project/governance-check.sh` passes.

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
