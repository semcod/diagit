# Ticket 070: Fix multi-org workspace traversal and Koru parity in ticket_radar

- **ID**: ticket-070
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-10-19

SESSION_EXECUTION_AUTHORIZATION: Authorized by user in active session to fix multi-org workspace traversal and Koru admissibility parity in `ticket_radar.py`.

## Goal and scope

Ensure `build_fleet_ticket_radar` discovers child repositories inside organization directories even when an organization directory contains a sub-repository named `project` or a top-level `.planfile`/`.git`, and align `SPLIT_TITLE_PREFIXES` and historical sprint deduplication with `willops` Koru admissibility rules.

## Acceptance criteria

- [x] AC-01: `pytest -q tests/test_ticket_radar.py` passes including multi-org workspace with `project` sub-repo and single-org root cases.
- [x] AC-02: `./project/governance-check.sh` passes with 0 errors.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
