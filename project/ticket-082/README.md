# Ticket 082: Reject out-of-range query limits as usage errors

- **ID**: ticket-082
- **Owner**: agent:claude
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-11-17

## Authorization

`SESSION_EXECUTION_AUTHORIZATION` recorded from the operator's session request
of 2026-11-17 ("zbadaj semcod/monag, diagit i subactor/reflex z ostatnich 12
godzin i wyciągnij wnioski i naprawiaj błędy"), repeated with publication
confirmed ("tak, wykonaj").

## Goal and scope

During the 12-hour review `diagit query findings --limit 5000` ended in a
Python traceback (`ValueError: findings limit must be between 1 and 1000`)
because the projection's bounds were not reflected in the CLI. Validate
`--limit` (1..1000) and `--offset` (>= 0) for `query findings`,
`query worktrees` and `remote findings` at argument parsing so they exit with
status 2 and a usage message. Projection bounds are unchanged.

## Acceptance criteria

- [x] AC-01: Out-of-range `--limit`/`--offset` exit 2 without a traceback.
- [x] AC-02: `--limit 1000` still runs the query.
- [x] AC-03: `dsl-manifest.json` parser-contract digest refreshed; `scripts/verify`, `./project/governance-check.sh` pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
