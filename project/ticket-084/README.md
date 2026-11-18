# Ticket 084: Adopt new-project 0.20.156 with provable standard levels

- **ID**: ticket-084
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-11-18

## Goal and scope

Owner decision on semcod/diagit#79 (2026-11-18): adopt a profile whose levels
match what this repository can prove. Fixes two failures on `main`:

- `verify` fails after every merge since 2026-09-10 with `GOV-SYNC-001`
  (four landed adoption tickets still count as active); 0.20.156 ignores
  adoptions that already landed.
- `governance / enforce` fails because the adoption records claim S0-S5 with
  one self-asserted file and their digests drifted after ticket-077.

The catalog has no profile below `baseline`, so the record keeps `baseline`
and uses the catalog rollout mode `audit` until hosted rulesets can require
the exact check (S4 returns HTTP 403 on this private repository).

| Pack | Level | Evidence |
|---|---|---|
| new-project, merge, validation-attestation, ticket-lifecycle | S3 | catalog, `governance_check.py`, lock, governance workflow |
| git-lifecycle | S3 | `branch_lifecycle_check.py` (remote lifecycle job) |
| authority-lifecycle | S3 | `change_lease_check.py` (run by the gate) |
| worktrees | S2 | `worktree_path_check.py`, local hooks only |
| docs | S2 | pinned `wellmanifest/docs` policy and `check.py`, `.governance/docs.json` |
| logs, poa, deployment | S0 | catalog only; no conformance command |

Remaining audit findings (`STD-PACK-LEVEL`): new-project, git-lifecycle,
merge and validation-attestation need S4; worktrees, logs and docs need S3.

The standard now manages `.githooks/pre-push` (declared takeover). The
diagit-specific hook only ran `scripts/verify`; that gate still runs as the
required `verify` check in CI and in OneDev `local-verify`, but no longer on
every local `git push`.

## Acceptance criteria

- [ ] AC-1: Goal reports the target up-to-date at 0.20.156.
- [ ] AC-2: The pack check has no evidence or drift findings.
- [ ] AC-3: `project/governance-check.sh` passes.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
