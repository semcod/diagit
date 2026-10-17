# Ticket 059: fix-perf-audit-and-adopt-standard-packs

- **ID**: ticket-059
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-10-17

## Goal and scope

Resolve all 22 `PERF-AUDIT-*` findings in `diagit` and adopt `wellmanifest/wellman` baseline standard packs:
- Wire explicit `timeout` in `_run_cmd` callers (`src/diagit/infrastructure/fleet_reconciler.py`).
- Wire explicit `max_items` in `_rest_array` and `_rest_object_items` callers (`src/diagit/infrastructure/github.py`).
- Hoist SQLite `.execute()` queries outside comprehensions and loops and extract `_apply_event` / `_add_finding_column` helpers in `src/diagit/infrastructure/projection.py`.
- Populate `.governance/standard-adoption.json` (`mode: enforce`, `profile: baseline`, `pack: python-core`).

## Acceptance criteria

- [x] AC-01: `audit_repository` reports 0 `PERF-AUDIT-*` findings on `diagit`.
- [x] AC-02: `python3 .governance/standard_pack_check.py --root .` reports `findings=0`.
- [x] AC-03: `pytest -q` and `./project/governance-check.sh` pass with 0 errors.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
