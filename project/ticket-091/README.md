# Ticket 091: Optional uritime-urtlog bridge for Diagit findings and audit projections

- **ID**: ticket-091
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-11-20
- **Authorization**: `SESSION_EXECUTION_AUTHORIZATION` (user autonomous pilot rollout mandate for `uritime/urtlog` across URI/audit repositories, including publication through the repository's protected delivery process)

## Goal and scope

Add a zero-mandatory-dependency, opt-in `uritime-urtlog` bridge (`src/diagit/urtlog_bridge.py`) wired into `AuditService._format_audit_response()` when `URTLOG_STATE_DIR` is configured. Normalize Diagit audit snapshots and findings dicts for `urtlog.adapters.adapt_diagit_findings` and emit them fail-open via `urtlog.sdk.UrtClient` without altering default Diagit behavior when `URTLOG_STATE_DIR` is unset or `urtlog` is not installed.

## Acceptance criteria

- [x] AC-01: `src/diagit/urtlog_bridge.py` normalizes Diagit audit findings and snapshots and lazily imports `urtlog` only when `URTLOG_STATE_DIR` is set.
- [x] AC-02: `AuditService._format_audit_response()` invokes the opt-in bridge fail-open without affecting default audit responses or adding required dependencies.
- [x] AC-03: Unit tests in `tests/test_urtlog_bridge.py` cover opt-out no-op, missing-package graceful degradation, and live `urtlog` recording when `urtlog` is importable, with `pytest`, `ruff`, `mypy --strict`, and `governance-check.sh` passing.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 36/100 |
| Complexity | M |
| Estimated effort | 37 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
