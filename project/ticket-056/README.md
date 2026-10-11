# Ticket 056: fleet worktree reconcile and auto publish CLI command

- **ID**: ticket-056
- **Owner**: human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-10-11

## Goal and scope

Provide an automated fleet-wide worktree and ticket reconciliation command in `diagit`:
`diagit fleet reconcile-worktrees` (and `diagit fleet publish-tickets`).
It scans repositories under `--root` (default `~/github`), prunes stale worktree registrations,
detects worktrees with finished/merged tickets or committed unpushed branches, offers safe
automated PR creation via `gh`, merges or removes merged worktrees, and prevents forgotten tickets
from lingering across multiple repositories.

## Acceptance criteria

- [x] AC-01: Implement `FleetReconciler` in `src/diagit/infrastructure/fleet_reconciler.py`.
- [x] AC-02: Support auto-pruning stale worktrees across fleet repositories (`git worktree prune`).
- [x] AC-03: Detect worktrees with clean, merged tickets or published PRs and remove clean worktrees.
- [x] AC-04: Support `--publish` option to push unpushed ticket branches and create PRs via `gh`.
- [x] AC-05: Expose CLI command `diagit fleet reconcile-worktrees` with `--root`, `--dry-run`, and `--publish`.
- [x] AC-06: Pass comprehensive test suite in `tests/test_fleet_reconciler.py`.
- [x] AC-07: Pass `scripts/verify` and `project/governance-check.sh` (`GOV-PASS`).

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
