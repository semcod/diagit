# Ticket 058: expand-local-verify-detection

- **ID**: ticket-058
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-10-11

## Goal and scope

Expand `_has_local_verify` detection in `src/diagit/infrastructure/git_probe.py` to recognize standard verification and test gates:
- Wellmanifest canonical gates: `project/governance-check.sh` / `.bat`, `project.sh`, `scripts/validate.sh` / `.py`.
- Rust ecosystem: `Cargo.toml`.
- Go ecosystem: `go.mod`.
- Python ecosystem: `tool.pytest`, `tool.unittest`, `tool.wellmanifest`, `tool.ruff`, `tool.mypy` in `pyproject.toml`.
- Node.js npm scripts: `scripts.verify`, `scripts.test`, `scripts.lint`, `scripts.check` in `package.json`.
- Test directories: `tests/` or `test/` containing non-hidden test files.
- Makefile standard targets: `verify:`, `test:`, `check:`, `validate:`.

## Acceptance criteria

- [x] AC-01: `_has_local_verify` checks canonical governance scripts, test directories, npm test/lint scripts, Cargo, Go, and test frameworks in `pyproject.toml`.
- [x] AC-02: Unit test `test_has_local_verify_detects_standard_entry_points` added to `tests/test_git_probe.py`.
- [x] AC-03: `scripts/verify` (ruff, mypy, pytest, dsl-verify, wheel check) passes cleanly with 0 errors.
- [x] AC-04: `./project/governance-check.sh` passes with 0 errors and 0 warnings.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
