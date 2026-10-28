# Ticket 074: Adopt wellmanifest/new-project 0.20.38 protected delivery policy

- **ID**: ticket-074
- **Owner**: antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-10-28

## Authorization
SESSION_EXECUTION_AUTHORIZATION: User authorized autonomous execution to resolve semcod/diagit#63 (PLF-001).

## Goal and scope

Upgrade `semcod/diagit` from `wellmanifest/new-project` `0.20.35` (`cfaa0bf0ea6b0e7349fed0bb62b5ce15792d687d`) to `0.20.38` (`e2fd653ff801fb228fca818e1d874ee685a4da62`), replacing legacy `autonomous-merge` bypass instructions with `protected-delivery` and updating managed governance artifacts.

## Acceptance criteria

- [x] AC-01: Update adoption lock and managed governance files to `wellmanifest/new-project` `0.20.38` (`e2fd653ff801fb228fca818e1d874ee685a4da62`).
- [x] AC-02: Governance and stack checks pass cleanly with 0 errors.
