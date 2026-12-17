# Ticket 127: Split main into command handlers

- **ID**: ticket-127
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-17

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under the GitEv refactoring program wave C. main was a 228-line hotspot; deterministic extraction moves no-command, ask, watch and fleet branches into private helpers while preserving output and exit codes.

## Acceptance criteria

- [x] AC-01: main delegates the no-command, ask, watch and fleet branches to helpers; other branches stay unchanged.
- [x] AC-02: Strict mypy, ruff, dsl-manifest digest, governance-check and the full suite pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
