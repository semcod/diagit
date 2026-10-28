# ticket-072: Return useful partial fleet audits within an overall budget, with explicit coverage, per-repository timings and a validated resume cursor.

- **ID**: ticket-072
- **Owner**: agent:coding-agent
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION

## Goal and scope

A tested four-file implementation of semcod/diagit#66 prepared for subsequent independent review, with bounded partial audit results and resumable coverage.

SESSION_EXECUTION_AUTHORIZATION: validated native ticket PLF-20341; Willman request 860f6142-4d96-40ae-aee4-39bb10e1a50b; protected publication only.

## Acceptance criteria

- [x] AC-01: AC-01: Add audit --budget-seconds with finite positive validation and --resume for a persisted cursor. A monotonic overall deadline covers discovery, admission, repository probes and fleet post-processing. With two workers, a hanging Git probe alongside fast fixtures returns completed findings and exits within the configured budget plus at most one second of cleanup; cancellation must not wait for executor shutdown.
- [x] AC-02: AC-02: Results expose status, incomplete, scanned, total, skipped, timed_out, discovery_complete and unfinished check phases. total is null until selected discovery is complete; known coverage counts are disjoint and reconcile to total. Excluded repositories are outside selected coverage. A deadline, interrupted probe or deferred required phase cannot produce healthy full coverage or inventory-absence conclusions from unscanned repositories.
- [x] AC-03: AC-03: Persist an atomic incomplete receipt before probing and refresh it as completed observations arrive. SIGINT and SIGTERM produce valid final JSON, a durable receipt and resume cursor, with nonzero exit. Progress goes to stderr at most once per second. --findings, --severity and --fail-on-error use this run's observations rather than the previous completed projection; capped output explicitly reports truncation.
- [x] AC-04: AC-04: Resume validates receipt version, digest, run identity, canonical root, layout, selectors, probe options, inventory digests and discovered selection identity before reusing completed observations. Retry only unfinished repositories and phases; retain original observation times and avoid duplicate completion records. Reject malformed, tampered or mismatched cursors and paths escaping the state directory. Interrupted discovery resumes discovery and keeps total unknown until established.
- [x] AC-05: AC-05: Record monotonic elapsed time and terminal outcome for each attempted repository, plus discovery and post-processing durations. Persist complete timing evidence, bound inline samples with explicit truncation, and identify timed-out phases without claiming an unmeasured cause of fleet slowness.
- [x] AC-06: AC-06: Existing audit calls without new options retain successful output, findings, exit behavior and root-admission diagnostics. Successful bounded audits retain full fleet, shared-stash and desired-inventory checks. Organization, repository, exclusion and layout filters retain existing semantics, and excluded repositories are never Git-probed.
- [x] AC-07: AC-07: Partial receipts do not emit AuditRunCompleted or enter the completed-run query view. Preserve protobuf schemas and EventStore hash/sequence validation; write existing completion events only after all selected work and required phases finish. Cancellation during persistence leaves a readable event chain and valid receipt. Rebuild and resumed completion preserve findings without rewriting historical events.
- [x] AC-08: AC-08: Auditing, timeout, cancellation and resume preserve target HEAD, refs, index, object store, configuration, tracked and untracked contents. Keep optional Git writes and lazy fetching disabled, use audit state outside fixture repositories, and terminate only subprocesses owned by this audit. No dependency, credential, network-control or repository-cleanup changes.
- [x] AC-09: AC-09: Implement only the four frozen files after fresh owner, scope and fenced-lease checks. The new budget tests, existing audit/filter/event regressions, scripts/verify and project/governance-check.sh pass. Complete one bounded implementation attempt within 44 minutes; preserve a blocker and next action if ownership or required checks prevent delivery.
