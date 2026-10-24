# ticket-071: Fix issue #64 by returning typed root-admission and zero-coverage diagnostics instead of successful empty audits.

- **ID**: ticket-071
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION

## Goal and scope

A bounded, tested fix for semcod/diagit#64 suitable for subsequent independent protected publication.

SESSION_EXECUTION_AUTHORIZATION: validated native ticket PLF-19953; Willman request 58f0efce-0598-43b9-81be-5fd88ac16e4f; explicit user execution authorization in interactive session; protected publication only.

## Acceptance criteria

- [x] AC-01: AC-01: Auditing an unsupported exact repository checkout returns status=failed, code=unsupported_root and repository_count=0, with a safely quoted canonical invocation using --root <fleet> --layout fleet --repository <owner/repository>; ordinary checkouts and linked-worktree Git markers are covered.
- [x] AC-02: AC-02: Supported fleet and organization layouts retain their existing selection behavior. A fleet invocation selecting an existing repository audits that repository and preserves its stable owner/repository identifier, findings and projection rebuild behavior.
- [x] AC-03: AC-03: A readable supported root whose explicit selectors match nothing returns an explicit empty_selection result. Missing roots, unreadable selected paths, invalid Git roots and unfiltered zero discovery have distinct diagnostics and cannot be reported as successful coverage.
- [x] AC-04: AC-04: Admission failures return structured JSON through the existing CLI failed-status handling with a nonzero exit. Failed admission and empty selection do not append successful zero-coverage completion events; admission runs before audit-start events.
- [x] AC-05: AC-05: Regression tests cover exact checkout rejection, canonical fleet-selector success, intentional empty selection, absent roots, simulated permission failures, invalid Git markers and existing nested-layout behavior. Excluded paths remain excluded from Git probing.
- [x] AC-06: AC-06: Audit execution preserves target HEAD, refs, index bytes, Git configuration, tracked contents and untracked files. Git probes disable optional writes and automatic fetching; audit state is stored outside fixture repositories.
- [x] AC-07: AC-07: The focused regression suite, existing discovery/service/CLI tests, scripts/verify and project/governance-check.sh pass without weakening checks or modifying files outside the declared implementation scope.

## Implementation evidence

- `src/diagit/application/service.py`: root/coverage admission precedes event persistence; structured failures and empty-selection outcomes do not create audit start/completion events.
- `src/diagit/infrastructure/git_probe.py`: typed root errors, quoted canonical fleet invocation, strict admission observation and optional-write/lazy-fetch suppression.
- `src/diagit/infrastructure/worktree_probe.py`: pass `--no-optional-locks`, `GIT_OPTIONAL_LOCKS=0`, and `GIT_NO_LAZY_FETCH=1` in `_git()`, and isolate `merge_conflicts()` (`git merge-tree --write-tree`) with a disposable `GIT_OBJECT_DIRECTORY` and `GIT_ALTERNATE_OBJECT_DIRECTORIES` so read-only audits never mutate `.git/index` or `.git/objects/`.
- `tests/test_audit_coverage.py`: regression tests covering `AC-01` through `AC-06`, including index and object-store byte invariance under conflicting linked worktrees.
