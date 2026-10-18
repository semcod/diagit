# Ticket 069: Support None organizations and single-org root in build_fleet_ticket_radar

- **ID**: ticket-069
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-10-18

SESSION_EXECUTION_AUTHORIZATION: Authorized by user in active session to fix build_fleet_ticket_radar when organizations=None or root is a single organization directory.

## Goal and scope

Allow `build_fleet_ticket_radar` in `src/diagit/infrastructure/ticket_radar.py` to accept `organizations=None` / `repositories=None` without raising `TypeError`, and discover repositories when `root` is a single organization directory whose direct subdirectories are repositories.

## Acceptance criteria

- [x] AC-01: `pytest -q tests/test_ticket_radar.py` passes including `organizations=None` and single-org root cases.
- [x] AC-02: `./project/governance-check.sh` passes with 0 errors.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
