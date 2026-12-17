# Ticket 131: Split resume receipt validation into helpers

- **ID**: ticket-131
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-17

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under the GitEv refactoring program wave C. Move resume receipt object/schema/run-id/digest/request validation out of _load_and_validate_resume_receipt into a private helper.

## Acceptance criteria

- [x] AC-01: _load_and_validate_resume_receipt delegates receipt validation errors to _resume_receipt_validation_errors without changing messages or behavior.
- [x] AC-02: Strict mypy, ruff, governance-check and the full suite pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
