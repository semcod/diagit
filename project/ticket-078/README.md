# Ticket 078: Report an unfinished audit run in the fleet summary

- **ID**: ticket-078
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-11-09

## Goal and scope

`diagit query summary` reads only completed runs. After an audit that ran out of
its budget it returned `status: empty` with zero findings, which reads as "nothing
found" although an audit was attempted (observed on a 934-repository root where two
runs timed out). The summary now reports an unfinished run: `status: incomplete`
with `incomplete_run` when no run ever completed, and `newer_incomplete_run` next to
the last complete run otherwise. Scope: `src/diagit/infrastructure/projection.py`
and `tests/test_audit_budget.py`. The CLI already exits 1 on `status: incomplete`,
so `query summary` now exits 1 in the first case.

## Acceptance criteria

- [ ] AC-01: Scope is approved by a human owner.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
