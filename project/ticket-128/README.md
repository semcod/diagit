# Ticket 128: Split window comparison into timeline helpers

- **ID**: ticket-128
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-17

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under the GitEv refactoring program wave C. window_comparison is a 241-line read-model hotspot; deterministic extraction moves receipt merging, run classification, observation selection and repository diffing into private helpers.

## Acceptance criteria

- [x] AC-01: window_comparison delegates receipt merging, run classification, observation selection and repository diffing to private helpers; output stays identical.
- [x] AC-02: Strict mypy, ruff, governance-check and the full suite pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
