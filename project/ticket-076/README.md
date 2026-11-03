# Ticket 076: Increase OneDev control timeout and status buffer capacity

- **ID**: ticket-076
- **Owner**: antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-11-03

## Authorization
SESSION_EXECUTION_AUTHORIZATION: User authorized autonomous execution to resolve fleet timeout bottlenecks and status payload truncation in OneDev agent integration.

## Goal and scope

Increase default OneDev control timeout from 30s to 120s and increase status buffer from 2 MiB to 16 MiB (with environment variable override support), preventing `TimeoutError` and payload truncation when querying status across large fleets (414+ repositories).

## Acceptance criteria

- [x] AC-01: Default OneDev control timeout increased to 120s, with configurable `timeout` parameter and `DIAGIT_ONEDEV_TIMEOUT` environment override.
- [x] AC-02: Status payload buffer size increased to 16 MiB, with configurable `max_status_bytes` and `DIAGIT_ONEDEV_MAX_BYTES` environment override.
- [x] AC-03: Regression tests verify large status payloads (>2 MiB), custom timeout overrides, and governance checks pass with 0 errors.
