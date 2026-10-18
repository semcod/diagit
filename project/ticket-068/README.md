# Ticket 068: Release v0.12.5 and publish to PyPI via goal

- **ID**: ticket-068
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-10-18

SESSION_EXECUTION_AUTHORIZATION: Authorized by user in active session to release v0.12.5 and publish to PyPI via goal.

## Goal and scope

Bump `diagit` version to `0.12.5` in `pyproject.toml` and `VERSION` and publish `diagit==0.12.5` to PyPI.

## Acceptance criteria

- [x] AC-01: `pyproject.toml` and `VERSION` declare `0.12.5` and `diagit==0.12.5` is published to PyPI.
- [x] AC-02: `./project/governance-check.sh` passes with 0 errors.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
