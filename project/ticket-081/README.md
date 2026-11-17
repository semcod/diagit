# Ticket 081: Scope-matched window baseline and inventory-only coverage counts

- **ID**: ticket-081
- **Owner**: agent:claude
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-11-17

## Authorization

`SESSION_EXECUTION_AUTHORIZATION` recorded from the operator's session request
of 2026-11-17 ("zbadaj semcod/monag, diagit i subactor/reflex z ostatnich 12
godzin i wyciągnij wnioski i naprawiaj błędy").

## Goal and scope

Two defects observed while reviewing the last 12 hours of Diagit state:

1. **`scanned` exceeds `total`.** The daily governed audit receipt
   `3816afdd-…` reported `scanned: 81`, `total: 80`. Desired-inventory
   reconciliation adds a synthetic observation for an expected repository that
   is absent locally (`subactor/process-identity`,
   `EXPECTED_REPOSITORY_MISSING`), and `_build_and_save_receipt` counted every
   completed observation as scanned. Count only selected repositories as
   scanned when discovery is complete and expose the synthetic ones as
   `coverage.inventory_only`. The finding itself is unchanged.
2. **Window baseline hidden by a narrower run.** `diagit query window` always
   took the newest complete run before `since` as the baseline. A 5-repository
   `paxlet-com` audit finishing after the fleet audit made every root-wide
   comparison `non_comparable/scope_changed`. Select the newest baseline whose
   scoped repository set equals the observation's; keep the newest baseline
   (and the existing `scope_changed` classification) when none matches.
   Comparability rules and the "never resolved under scope change" guarantee
   are unchanged.

## Acceptance criteria

- [x] AC-01: An audit with one missing expected repository reports
  `scanned == total` and `coverage.inventory_only == 1`, and still emits
  `EXPECTED_REPOSITORY_MISSING`.
- [x] AC-02: A later narrow run before the window no longer hides an
  exact-scope baseline; the comparison is `comparable`.
- [x] AC-03: Without an exact-scope baseline the result stays
  `non_comparable/scope_changed` with the newest baseline.
- [x] AC-04: Ruff, mypy, full pytest and `./project/governance-check.sh` pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
