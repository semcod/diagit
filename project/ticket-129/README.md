# Ticket 129: Split worktree finding checks into helpers

- **ID**: ticket-129
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-17

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under the GitEv refactoring program wave C. derive_worktree_findings is a 132-line probe hotspot; deterministic extraction moves stale registrations, overlap, scope overlap, leftover and orphan branch checks into private helpers.

## Acceptance criteria

- [x] AC-01: derive_worktree_findings delegates five finding checks to private helpers while preserving finding order and behavior.
- [x] AC-02: Strict mypy, ruff, governance-check and the full suite pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
