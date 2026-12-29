# Ticket 138: add-typed-outputschema-to-dockuri-manifest

- **ID**: ticket-138
- **Owner**: agent:gemini
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-29

## Goal and scope

Add Draft 2020-12 typed `outputSchema` contracts to all six pure/read
operations in `src/dockuri.json` and validate live invocations against those
schemas via `jsonschema.Draft202012Validator` in
`tests/test_dockuri_manifest.py`, closing the `FLOW-DIAGNOSTICS.md` schema gap
for `semcod/diagit` without changing any runtime module.

## Acceptance criteria

- [x] AC-1: All six operations in `src/dockuri.json` declare valid Draft 2020-12 `outputSchema` contracts.
- [x] AC-2: Live return values of all six operations pass `Draft202012Validator` against their declared `outputSchema`.
- [x] AC-3: `ruff`, `mypy`, `pytest -p no:wellmanifest_governance`, and `./project/governance-check.sh` pass cleanly.

## Authority boundary

- `authority`: `catalog_only_no_execution_grant`
- `grants_execution_authority`: `false`
- `production_gate`: `HOLD`
