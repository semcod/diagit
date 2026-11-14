# Ticket 079: Support organization directory aliases and bounded daemon audit scope

- **ID**: ticket-079
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-11-14
- **Authorization**: SESSION_EXECUTION_AUTHORIZATION (issues `semcod/diagit#73` / DIA-01 and `semcod/diagit#74` / DIA-02)

## Goal and scope

1. **DIA-01 (`semcod/diagit#73`)**: Support declared organization directory aliases via repeatable CLI `--org-alias DIR=OWNER` on `diagit audit` and `diagit watch` plus deterministic read-only workspace discovery of `<root>/.diagit-aliases.json` (`diagit.organization-aliases/v1`). Suppress false-positive `REMOTE_PATH_MISMATCH` findings when a repository's local directory owner maps to an explicitly allowed remote owner and its repository name matches, while preserving genuine `REMOTE_PATH_MISMATCH` and `DUPLICATE_REMOTE_CHECKOUT` detection across both `--layout organization` and `--layout fleet`.
2. **DIA-02 (`semcod/diagit#74`)**: Harden bounded `diagit audit --findings --budget-seconds <N>` execution across both `--layout organization` and `--layout fleet` (avoiding redundant nested directory walks under `--layout organization`, binding layout/budget/alias metadata into audit receipts and JSON responses, and ensuring deterministic `findings` arrays on every CLI exit path). Expose the explicit `diagit` vs `monag` responsibility boundary and daemon polling contract in `diagnostics.v2.json`, `diagnostic-registry.v2.schema.json`, `diagit.diagnostics.responsibility_boundary()`, and `diagit diagnostics boundary`.

## Acceptance criteria

- [x] AC-01: `--org-alias DIR=OWNER` (repeatable) and `<root>/.diagit-aliases.json` suppress false `REMOTE_PATH_MISMATCH` for declared organization aliases while preserving genuine remote-owner and repository-name mismatches.
- [x] AC-02: `diagit audit --findings --budget-seconds <N>` produces deterministic bounded JSON and exit status (`0` complete, `1` incomplete/cancelled/failed) on both `--layout organization` and `--layout fleet` without leaking prior run findings.
- [x] AC-03: Diagnostic registry v2 and `diagit diagnostics boundary` explicitly define `diagit` (Git repository, branch, worktree, and remote-topology integrity) vs `monag` (live agent processes, `systemd --user` executor liveness, and autonomy queue telemetry) and the daemon invocation contract.
- [x] AC-04: `ruff check`, `mypy`, `pytest`, `scripts/verify-dsl`, `./project/governance-check.sh`, and `wellman check` pass cleanly.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
