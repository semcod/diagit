# Ticket 110: Allow read-only Diagit window queries on immutable projection stores

- **ID**: ticket-110
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-13

## Goal and scope

Allow `diagit query window` to read an existing projection store through
SQLite `mode=ro` without creating directories, schema, migrations, indexes,
or deleting stale worktree rows. Keep the main audit service writable and
the `diagit_live`/Heyasa projection separation unchanged.

## Acceptance criteria

- [ ] AC-01: Scope is approved by a human owner.
- [x] AC-02: A read-only projection opens with `mode=ro`, skips all writes,
  and still returns a window report for the requested range.
- [x] AC-03: A test on an immutable store verifies the projection bytes do not
  change; the report identifies coverage and remains read-only.

## Evidence

- `tests/test_window_comparison.py` adds
  `test_window_query_on_immutable_projection_store_does_not_write`.
- `python -m pytest -q`: 261 passed, 1 skipped.
- `wellmanifest_governance` gate: `GOV-PASS` (0 errors, 0 warnings).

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
