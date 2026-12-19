# ticket-135: Plan caller-set Diagit record validity for daily audit, absence retraction, stash-excluding incident policy, and tests.

- **ID**: ticket-135
- **Owner**: agent:coding-agent
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION

## Goal and scope

Diagit diagnostic records remain current for the configured daily audit period plus margin, absent findings are retracted on the next audit, and incident generation uses an explicit policy that excludes shared-stash findings.

SESSION_EXECUTION_AUTHORIZATION: validated native ticket PLF-37776; Willman request 22888363-fbf5-4747-8b0d-424c804d608f; protected publication only.

## Acceptance criteria

- [x] AC-01: AC-1: record_diagit_findings validity is supplied by its caller as audit period plus margin; the fixed one-hour FINDING_TTL no longer determines record currency.
- [x] AC-02: AC-2: A finding absent from the next audit is no longer current immediately, rather than remaining current until the prior validity window expires.
- [x] AC-03: AC-3: The incident-code policy explicitly identifies which diagnostic finding codes become incidents and excludes shared-stash findings from incident generation.
- [x] AC-04: AC-4: Tests cover a daily audit, a missed audit, and a repaired finding, including that stale TTL alone cannot keep a repaired finding current.

## Evidence

- `src/diagit/urtlog_bridge.py`: caller-supplied `validity`/`audit_period` (default daily period plus margin), absence retraction written as a same-fingerprint recovery record with `resolved_cause`, and an explicit incident policy whose `INCIDENT_EXCLUDED_CODES` contains `STASHED_CHANGES`.
- `src/diagit/application/control_service.py`: `diagnostic_validity_for_audit` derives one daily audit period plus the margin, and `ControlService.record_diagnostic_snapshots` passes it to the bridge.
- `tests/test_urtlog_bridge.py` and `tests/test_urtlog_bridge_diagnostic_finding.py`: daily-audit, explicit-validity, missed-audit, repaired-finding, and shared-stash policy coverage.
- Focused check: `python -m pytest -q tests/test_urtlog_bridge.py tests/test_urtlog_bridge_diagnostic_finding.py` -> 14 passed; ruff and mypy pass on the changed files.
