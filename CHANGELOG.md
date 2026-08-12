# Changelog

## 0.10.0 - 2026-08-10

- Added a Wellmanifest-governed GBNF request DSL shared by CLI, shell, process
  URI, and loopback-only REST adapters.
- Added uppercase command help, stable error and critical-security pages, a
  digest-bound DSL manifest, and deterministic publication evidence.
- Added SHA-256 chaining and strict sequence validation to version 2 Protobuf
  audit events while retaining version 1 replay compatibility.
- Added explicit findings pagination and removed silent result truncation.
- Kept remote GitHub control and arbitrary shell execution outside the DSL
  grammar and REST surface.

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

### Fixed

- Accept organization directories as local audit roots while retaining canonical
  `owner/repository` identifiers, support bare-name repository selectors, and
  avoid probing inaccessible unselected repository markers.

## [0.10.1] - 2026-08-10

### Test
- Update tests/test_release_probe.py

### Other
- Update project/governance-check.sh
- Update uv.lock

## [0.10.0] - 2026-08-10

### Docs
- Update CHANGELOG.md
- Update README.md
- Update docs/AUDIT.md
- Update docs/CRITICAL/DIAGIT-EVENT-INTEGRITY.md
- Update docs/CRITICAL/DIAGIT-ROOT-ESCAPE.md
- Update docs/DSL_ARCHITECTURE.md
- Update docs/ERROR/DIAGIT-NOT-FOUND.md
- Update docs/ERROR/DIAGIT-REQUEST-INVALID.md
- Update docs/FINDINGS.md
- Update docs/REBUILD.md
- ... and 2 more files

### Test
- Update tests/test_api.py
- Update tests/test_dsl.py
- Update tests/test_event_store.py
- Update tests/test_service.py
- Update tests/test_shell.py
- Update tests/test_uri.py

### Other
- Update VERSION
- Update dsl-manifest.json
- Update examples/dsl/lowercase.invalid.dsl
- Update examples/dsl/summary.valid.dsl
- Update proto/diagit/v1/audit.proto
- Update scripts/dsl_findings.py
- Update scripts/verify
- Update scripts/verify-dsl
- Update src/diagit/grammars/diagit-request.v1.gbnf
- Update src/diagit/v1/audit_pb2.pyi
- ... and 1 more files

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
