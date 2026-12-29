# Ticket 139: tighten-parser-cqrs-outputschema

- **ID**: ticket-139
- **Owner**: agent:gemini
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-29

## Goal and scope

Replace bare `{"type": "object"}` `outputSchema` entries on
`parse_diagit_dsl` and `parse_diagit_process_uri` in `src/dockuri.json` with
closed `anyOf` CQRS dataclass schemas, and extend the stdlib schema validator
in `tests/test_dockuri_manifest.py` to support `anyOf` and strict `integer`
checks without adding dependencies.

## Acceptance criteria

- [x] AC-1: All six operations in `src/dockuri.json` declare strictly typed `outputSchema` contracts with 0 bare `{"type": "object"}` schemas.
- [x] AC-2: `ruff`, `mypy`, `pytest -p no:wellmanifest_governance`, and `./project/governance-check.sh` pass cleanly.

## Authority boundary

- `authority`: `catalog_only_no_execution_grant`
- `grants_execution_authority`: `false`
- `production_gate`: `HOLD`
