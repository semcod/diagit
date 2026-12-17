# Ticket 126: Split _dispatch into per-command helpers

- **ID**: ticket-126
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-17

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under the GitEv refactoring program wave C. _dispatch was a 194-line hotspot; deterministic extraction moves the audit, query and priority branches into private helpers while preserving behavior.

## Acceptance criteria

- [x] AC-01: _dispatch delegates audit, query and priority branches to private helpers; worktrees and uri branches remain unchanged.
- [x] AC-02: Strict mypy, ruff, dsl-manifest digest, governance-check and the full suite pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
