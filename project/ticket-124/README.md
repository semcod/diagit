# Ticket 124: Use api.oqllm.com for Diagit model decisions

- **ID**: ticket-124
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-17

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under the user request to use api.oqllm.com for models in GitEv and Diagit. Replace the loopback apifit decision call in ask read fallback with https://api.oqllm.com/v1/decide using OQLLM_API_KEY or the oqllm credentials file.

## Acceptance criteria

- [x] AC-01: Diagit ask fallback calls https://api.oqllm.com/v1/decide with d1:2b, bearer authentication and the cloud typed question schema.
- [x] AC-02: Tests, mypy, ruff and the full 294-test suite pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
