# Ticket 123: Split _parser into per-command parser helpers

- **ID**: ticket-123
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-17

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under the user request to refactor semcod libraries with GitEv (programme wave C). _parser was a 325-line hotspot; GitEv's deterministic extraction splits each command's parser configuration into a private helper without a model.

## Acceptance criteria

- [x] AC-01: _parser keeps global flags and delegate calls; each command group has a private helper taking subparsers.
- [x] AC-02: Adding the shared argparse _SubParsersAction type keeps strict mypy passing; ruff and the full suite pass (293 passed).
- [x] AC-03: dsl-manifest.json refreshes the src/diagit/cli.py SHA-256 digest; scripts/verify passes.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
