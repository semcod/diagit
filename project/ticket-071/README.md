# ticket-071: Fix issue #64 by returning typed root-admission and zero-coverage diagnostics instead of successful empty audits.

- **ID**: ticket-071
- **Owner**: agent:coding-agent
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION

## Goal and scope

A bounded, tested fix for semcod/diagit#64 suitable for subsequent independent protected publication. Future implementation requires fresh native admission, one ticket, one writer and a fenced canonical worktree. This planning turn performs no allocation, edits, commits or publication.

SESSION_EXECUTION_AUTHORIZATION: validated native ticket PLF-19953; Willman request 58f0efce-0598-43b9-81be-5fd88ac16e4f; protected publication only.

## Acceptance criteria

- [ ] AC-01: AC-01: Auditing an unsupported exact repository checkout returns status=failed, code=unsupported_root and repository_count=0, with a safely quoted canonical invocation using --root <fleet> --layout fleet --repository <owner/repository>; ordinary checkouts and linked-worktree Git markers are covered.
- [ ] AC-02: AC-02: Supported fleet and organization layouts retain their existing selection behavior. A fleet invocation selecting an existing repository audits that repository and preserves its stable owner/repository identifier, findings and projection rebuild behavior.
- [ ] AC-03: AC-03: A readable supported root whose explicit selectors match nothing returns an explicit empty_selection result. Missing roots, unreadable selected paths, invalid Git roots and unfiltered zero discovery have distinct diagnostics and cannot be reported as successful coverage.
- [ ] AC-04: AC-04: Admission failures return structured JSON through the existing CLI failed-status handling with a nonzero exit. Failed admission and empty selection do not append successful zero-coverage completion events; admission runs before audit-start events.
- [ ] AC-05: AC-05: Regression tests cover exact checkout rejection, canonical fleet-selector success, intentional empty selection, absent roots, simulated permission failures, invalid Git markers and existing nested-layout behavior. Excluded paths remain excluded from Git probing.
- [ ] AC-06: AC-06: Audit execution preserves target HEAD, refs, index bytes, Git configuration, tracked contents and untracked files. Git probes disable optional writes and automatic fetching; audit state is stored outside fixture repositories.
- [ ] AC-07: AC-07: The focused regression suite, existing discovery/service/CLI tests, scripts/verify and project/governance-check.sh pass without weakening checks or modifying files outside the declared implementation scope.


## Implementation evidence and bounded handoff — 2026-10-24T18:20:07Z

Disposition: STOPPED — immutable scope is insufficient for AC-06. Status remains
IN_PROGRESS / PUBLICATION as requested; this is not ready for publication.
No acceptance criterion is claimed complete by this partial implementation.

The model-turn instruction authorizes scoped implementation only, forbids changes
to intent.json and all Git publication effects, and reserves broad verification
and todo2code compare-workspace for the trusted runner. Those instructions were
followed. No allocation, branch change, commit, push or PR operation was performed.

### Partial material changes retained for review

- `src/diagit/application/service.py`: root/coverage admission precedes event
  persistence; structured failures and empty-selection outcomes do not create
  audit start/completion events.
- `src/diagit/infrastructure/git_probe.py`: typed root errors, quoted canonical
  fleet invocation, strict admission observation and optional-write/lazy-fetch
  suppression for this module's Git commands. This does not suppress writes by
  downstream modules.
- `tests/test_audit_coverage.py`: deterministic regression demonstrating the
  outstanding read-only violation. The test intentionally remains failing; no
  skip, xfail or relaxed assertion conceals the failure.

### Focused checks

Environment: `.venv/bin/python`. The bare `python`
executable is unavailable; the existing repository environment was used instead.

- `python -m pytest -o addopts='' -q tests/test_git_probe.py tests/test_service.py tests/test_audit_cli.py`:
  **41 passed**. `addopts` is cleared only for this focused invocation because
  the configured pytest plugin invokes the broad governance gate, which the
  user expressly reserved for the runner. No gate configuration was changed.
- `python -m pytest -o addopts='' -q tests/test_audit_coverage.py -k read_only`:
  **1 failed** at `tests/test_audit_coverage.py:25`: index bytes differ after
  a successful audit of a clean checkout whose tracked README has stale stat
  metadata. All target changes happen in a disposable fixture; audit state is
  outside the fixture repository.
- Focused Ruff and mypy over the three scoped material files: **passed**.
- `git diff --check`: **passed**.
- Full verification, governance gate and todo2code compare-workspace: **not run**,
  per the model-turn restriction. AC-07 remains pending.

### Exact blocker and next observable action

`inspect_repository()` calls `derive_worktree_findings()` in
`src/diagit/infrastructure/worktree_probe.py`. Its `_git()` at line 57 does not
suppress optional writes; `_dirty()` at line 87 calls `git status`, refreshing
index stat entries. The new regression reproduces that mutation despite
`git_probe._git()` passing `--no-optional-locks` and `GIT_OPTIONAL_LOCKS=0`.
Additionally, `merge_conflicts()` at line 131 invokes
`git merge-tree --write-tree`, which requires a separate read-only design review
for object-store writes; that risk was found by source inspection, not asserted
as reproduced by this test.

`worktree_probe.py` is outside the immutable allowedPaths. Removing its findings,
weakening the test, or globally patching its subprocess/environment behavior
would not be an acceptable scoped repair. No out-of-scope edit was made.

Next observable action: the trusted controller must resolve scope for the
read-only downstream Git probe, then provide fresh fenced admission before work
resumes. Re-run the focused read-only regression after that repair, complete the
remaining admission/CLI regression matrix, and let the runner perform its
single authoritative verification/publication sequence. Do not publish this
partial diff as satisfying issue #64.

### Checkpoint bindings for the runner

- Ticket / request / issue: ticket-071 / PLF-19953 /
  semcod/diagit#64; parent PLF-19935.
- Session: `58f0efce-0598-43b9-81be-5fd88ac16e4f`.
- Plan: `artifact:project-plan/58f0efce-0598-43b9-81be-5fd88ac16e4f`,
  SHA-256 `5282d0bedcd4915bab332d23d7747b6828dc8d11ef855394762004acab5c9dec`.
- Slice: `artifact:project-slice/58f0efce-0598-43b9-81be-5fd88ac16e4f`,
  1/1, SHA-256 `b04ae3e553eb5bb7704a51d8ef16dc7482bc8065cfb0b1e6ed0476315e866147`.
- Branch: `ticket/071-project-job-58f0efce`.
- HEAD and immutable acceptedBaseSha:
  `9a85155b82ec365c8d74e04068d718ea1f3dbdbf`.
- Worktree:
  `.worktrees/ticket-071--project-job-58f0efce`.
- Intent SHA-256, unchanged from runner checkpoint:
  `1e316dead0f021c0599be7cfd79cf40ea97c9d77988b477d2c3bb8853724ac09`.
- Lease: `allocation-ticket-071-project-job-58f0efce`; owner
  `agent:coding-agent`; revision 1, fencing token 1; expires
  `2026-10-24T20:17:00Z`. Observed only, never renewed or transferred.
- Runner's preceding continuity checkpoint:
  `receipt:continuity.ticket-071.3.2e9b902c59487fecd11bddb132c5c7779084cb83cc0f2dd6ca0b5e3e6c75f5a9`.
- Remote/PR observation: runner lease reports `pullRequest: null`; no fresh
  network/account observation or publication effect was performed this turn.
- Workspace: partial uncommitted edits in the three listed material paths and
  this README; runner-supplied intent retained byte-for-byte.
- Recovery: this bounded handoff is inside the only authorized evidence carrier.
  The runner must snapshot the dirty work and append its managed continuity
  record through `.governance/work_continuity.py`; this turn has no permission
  to write `.subactor/sessions`, `.subactor/recovery` or external receipts.

Delivery ledger: partial implementation and blocker evidence completed;
locally committed: none; pushed/PR-open: none performed; merged/deployed: none.
