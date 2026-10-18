# Ticket 062: Add Python release hygiene probes, remediation planner, and worktree artifact cleanup

- **ID**: ticket-062
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-10-18

SESSION_EXECUTION_AUTHORIZATION: Authorized by user in active session to implement Python release hygiene probes, remediation planner, and worktree runtime artifact cleanup in diagit and publish via Willman.

## Goal and scope

Add Python release hygiene diagnostics (`DIAGIT-REL-010` `PYTHON_VERSION_FILES_DESYNC`, `DIAGIT-REL-011` `PYPI_DIRECT_GIT_DEPENDENCY`, `DIAGIT-REL-012` `PACKAGE_UNRELEASED_SOURCE_COMMITS`), `inspect_release_remediation_plan`, and `clean_worktree_runtime_artifacts` to `diagit`.

## Acceptance criteria

- [x] AC-01: Scope is approved and diagnostics/remediation probes pass unit and governance checks.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
