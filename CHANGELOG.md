# Changelog

## 0.9.1 - 2026-08-08

- Prevented stale shared-registry cache responses from producing false package-version drift.

## 0.9.0 - 2026-08-08

- Added opt-in npm and PyPI publication-state auditing with standardized release diagnostics.
- Added local checks for package publication policy, file boundaries, and release tag integrity.

## 0.7.0 - 2026-08-08

- Added a cwd-aware operator service for bare `diagit` invocations from a
  GitHub fleet root, organization, or repository directory.
- Added repository-level progress and immediate audit, repair preparation,
  delegation, scope-selection, and exit shortcuts.
- Added explicitly confirmed, short-lived per-plan authority grants for OneDev
  delegation without weakening digest or Validator gates.

## 0.6.0 - 2026-08-08

- Added deterministic repair-plan sets compiled from registered findings in
  the latest organization audit.
- Added a versioned repair-plan-set schema and per-repository AQL planfiles for
  OneDev Doctor, Repair, and Validator delegation.
- Enforced consistency between the package, project, and `VERSION` versions.

## 0.5.0 - 2026-08-08

- Added structured pull-request mergeability, check-rollup, and timestamp
  observations to protobuf snapshots.
- Added eight standardized PR diagnostics in the append-only v2 registry.
- Added finding-code, diagnostic-ID, and severity aggregates to organization
  summaries.
- Prevented green, mergeable PR heads from entering archive-and-delete plans;
  they now require an explicit merge workflow.

## 0.4.0 - 2026-08-08

- Added the versioned `diagit.diagnostic-registry/v1` catalog with stable
  `DIAGIT-<DOMAIN>-NNN` identifiers and compatibility codes.
- Enriched protobuf findings and CQRS queries with category, error class, and
  retryability while preserving prior event compatibility.
- Added paginated GitHub branch/PR observation and fail-closed handling for
  disconnected histories.
- Added `diagit diagnostics list/show` and packaged registry validation.
- Added authority-gated branch rename, archive-before-delete, and restore
  operations with exact-SHA preconditions and ordered URI dependencies.

## 0.3.0 - 2026-08-08

- Embedded a complete `subactor.process-envelope.v2` in executable control
  plans, covering AQL, OQL, exact URI processes, and EQL.
- Added fail-closed AQL/OQL/URI binding validation before every action.
- Bound OneDev delegations to the accepted plan digest, authority grant, and
  independent `validator-agent` evidence requirement.

## 0.2.0 - 2026-08-08

- Added bounded GitHub organization audits for default branches, remote branches,
  and open pull requests.
- Added digest-bound `diagit.control-plan/v1` DSL and private, expiring authority
  grants.
- Added read-back-validated GitHub actions and OneDev Agent handoff to the existing
  Doctor → Repair → Validator lifecycle.
- Blocked automatic deletion and PR closure whenever a branch contains commits
  absent from `main`.

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.1] - 2026-08-08

### Docs
- Update README.md

### Test
- Update tests/test_event_store.py
- Update tests/test_git_probe.py
- Update tests/test_service.py
- Update tests/test_uri.py

### Other
- Update .env.example
- Update .gitignore
- Update MANIFEST.in
- Update proto/diagit/v1/audit.proto
- Update src/diagit/py.typed
- Update src/diagit/v1/audit_pb2.pyi
- Update uv.lock
