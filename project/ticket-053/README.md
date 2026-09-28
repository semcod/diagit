# Ticket 053: fix-docs-adoption-repo-binding

- **ID**: ticket-053
- **Owner**: gemini
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-09-28

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION: user requested execution of standardization fixes across fleet.
Fix `repository` field in `.governance/docs.json` from `subactor/diagit` to `semcod/diagit` to match Git remote origin and resolve GOV-DOCS-DRIFT.

## Acceptance criteria

- [x] AC-01: `.governance/docs.json` references `semcod/diagit`.
- [x] AC-02: `./project/governance-check.sh` passes cleanly (GOV-PASS).

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

