# Ticket 051: allow-dsl-manifest-in-governance-paths

- **ID**: ticket-051
- **Owner**: human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-09-22

## Goal and scope

Add `dsl-manifest.json` to `governancePaths` in `.governance/manifest.json`.
`dsl-manifest.json` is a digest registry tracking source artifacts (such as `src/diagit/cli.py`).
Adding it to `governancePaths` enables tickets across all workstreams (including `application`)
to maintain artifact digests in lockstep without triggering cross-workstream claim violations.

## Acceptance criteria

- [x] AC-01: Add `dsl-manifest.json` to `governancePaths` in `.governance/manifest.json`.
- [x] AC-02: Full verification suite `sh scripts/verify` and governance check pass with `GOV-PASS`.

## Validation

All tests and governance check pass with 0 errors, 0 warnings.
