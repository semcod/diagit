# Ticket 130: Split repository reconciliation worktree loop into helper

- **ID**: ticket-130
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-17

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under the GitEv refactoring program wave C. reconcile_repository is a 161-line hotspot; deterministic extraction moves pruning, default-ref selection, porcelain parsing and per-worktree reconciliation into private helpers.

## Acceptance criteria

- [x] AC-01: reconcile_repository delegates prune, ref lookup, porcelain parsing and worktree processing to private helpers; behavior is unchanged.
- [x] AC-02: Strict mypy, ruff, governance-check and the full suite pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
