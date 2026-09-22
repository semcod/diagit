# Ticket 050: audit-cli-findings-and-gate-options

- **ID**: ticket-050
- **Owner**: human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-09-22

## Goal and scope

Add `--findings`, `--severity`, and `--fail-on-error` options to `diagit audit` command.
This allows callers to retrieve audit summary and findings in one command rather than
requiring a separate `diagit query findings` invocation, and allows CI/scripts to use
`diagit audit` directly as a quality gate that fails if any `SEVERITY_ERROR` findings occur.

## Acceptance criteria

- [x] AC-01: Support `--findings` flag on `diagit audit` to include findings array in output.
- [x] AC-02: Support `--severity` flag to filter attached findings by severity.
- [x] AC-03: Support `--fail-on-error` to exit with non-zero exit code (1) when `SEVERITY_ERROR` findings exist.
- [x] AC-04: Add test suite covering new CLI arguments in `tests/test_audit_cli.py`.
- [x] AC-05: Pass all 173 tests and governance check with `GOV-PASS`.

## Validation

All 173 tests in pytest pass. Governance check passes with 0 errors, 0 warnings.
