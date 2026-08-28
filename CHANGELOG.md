# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.0.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Register stable diagnostics for governed skill conformance, adoption,
  repository-profile and responsibility-boundary review, ticket-currency
  audits, and protected secret intake.

- Detect independent local checkouts sharing a normalized HTTPS/SSH `origin`
  and canonical `owner/repository` path mismatches across fleet audits, while
  collapsing registered linked worktrees by their common Git directory.

- Carry the complete redacted authority-grant metadata and a closed,
  action-id-bound governance object to OneDev. Repository bootstrap now exposes
  private visibility, `main`, desired profile and inventory digests as typed
  fields instead of requiring an executor to interpret instruction prose.

- Add versioned desired repository inventories for local and GitHub audits,
  with stable typed findings for missing, unmanaged, archived-but-required and
  policy-divergent repositories. Complete and selected coverage remain
  semantically distinct.
- Adopt the exact merged skills-agent catalog, routing policy, priority profile
  and executable-task registry. Repair plans now bind one registered operation,
  skill and ready OneDev task, describe exact external grant requirements and
  carry the expected independent Validator/EQL terminal receipt.
- Add `diagit onedev monitor`; submitted repairs remain pending until a
  plan-digest-bound, secret-free terminal receipt proves independent exact-head
  validation and satisfied EQL read-back.

- Register `EXPECTED_REPOSITORY_MISSING` as the stable desired-state diagnostic
  for separately authorized repository bootstrap routing.
- Add a bounded `diagit watch` mode for repeated local-fleet or GitHub
  organization audits and per-cycle repair-plan preparation. Continuous mode
  remains plan-only and requires a separate exact-digest authority grant before
  OneDev can run Doctor, Repair and Validator.

### Changed

- Deduplicate stable repair actions that were already submitted or validated,
  so repeated observation cannot enqueue the same repair again.

### Fixed

- Bound `coverage=selected` remote audits to the repositories declared by the
  desired inventory. Diagit still verifies organization visibility in one
  bounded listing, but no longer spends GitHub API quota deeply scanning
  unrelated repositories before reconciling the selected desired state.
- Keep green pull-request acceptance on the independent exact-head Validator
  boundary instead of misrouting it as a governed OneDev repair operation.
- Move the bounded GitHub organization, branch, pull-request, check and review
  audit from the shared GraphQL quota to paginated REST while preserving
  disconnected-history and fail-closed behavior.
- Stop classifying declarative deployment files and E2E health probes as direct
  OpenRouter transports merely because provider configuration appears elsewhere
  in the same file, and distinguish inference calls from key-management or
  credential-vault origins.
- Accept the established `OPENROUTER_SITE_URL` compatibility alias when it is
  bound to `HTTP-Referer`, while retaining all application-name, header and
  repository-name fallback requirements.

## [0.10.2] - 2026-08-13

### Added

- Discover Git worktrees one level below a recognized non-git grouping
  directory (`projekty`, `projects`, `repos`, `repositories`) during fleet
  audits, and keep the canonical `owner/repository` identity so GitHub and
  OneDev adapters stay two-segment.

## [0.10.1] - 2026-08-12

### Added

- Added explicit `auto`, `fleet`, and `organization` repository-layout selection
  to CLI, REST, process URI, and the CQRS audit command.

### Fixed

- Compare Python and SemVer prerelease versions semantically during registry
  audits.
- Accept organization directories as audit roots while retaining canonical
  `owner/repository` identifiers and supporting bare-name repository selectors.
- Filter unselected directories before probing `.git`, retain selected
  unreadable candidates as typed `PROBE_FAILED` observations, and tolerate
  unrelated inaccessible paths.
- Stop treating environment templates and OpenRouter policy implementations as
  direct OpenRouter consumers.
- Recognize applications routed through `subllm` as centrally attributed without
  masking an unrelated direct OpenRouter client in the same repository.

## [0.10.0] - 2026-08-10

- Added a Wellmanifest-governed GBNF request DSL shared by CLI, shell, process
  URI, and loopback-only REST adapters.
- Added uppercase command help, stable error and critical-security pages, a
  digest-bound DSL manifest, and deterministic publication evidence.
- Added SHA-256 chaining and strict sequence validation to version 2 Protobuf
  audit events while retaining version 1 replay compatibility.
- Added explicit findings pagination and removed silent result truncation.
- Kept remote GitHub control and arbitrary shell execution outside the DSL
  grammar and REST surface.

## [0.9.1] - 2026-08-08

- Prevented stale shared-registry cache responses from producing false
  package-version drift.

## [0.9.0] - 2026-08-08

- Added opt-in npm and PyPI publication-state auditing with standardized release
  diagnostics.
- Added local checks for package publication policy, file boundaries, and release
  tag integrity.

## [0.8.1] - 2026-08-08

- Added an event-sourced forge-provider twin map and pinned forge decisions to
  the canonical `uri-twin/uri-twin-forge` source revision.

## [0.7.0] - 2026-08-08

- Added a cwd-aware operator service for bare `diagit` invocations from a
  GitHub fleet root, organization, or repository directory.
- Added repository-level progress and immediate audit, repair preparation,
  delegation, scope selection, and exit shortcuts.
- Added explicitly confirmed, short-lived per-plan authority grants for OneDev
  delegation without weakening digest or Validator gates.

## [0.6.0] - 2026-08-08

- Added deterministic repair-plan sets compiled from registered findings in the
  latest organization audit.
- Added a versioned repair-plan-set schema and per-repository AQL planfiles for
  OneDev Doctor, Repair, and Validator delegation.
- Enforced consistency between package, project, and `VERSION` versions.

## [0.5.0] - 2026-08-08

- Added structured pull-request mergeability, check-rollup, and timestamp
  observations to protobuf snapshots.
- Added standardized PR diagnostics and protected green mergeable pull requests
  from archival cleanup.

## [0.4.0] - 2026-08-08

- Added the versioned diagnostic registry with stable identifiers and enriched
  CQRS findings.
- Added paginated GitHub observation plus authority-gated branch rename,
  archive-before-delete, and restore operations.

## [0.3.0] - 2026-08-08

- Embedded AQL, OQL, URI, and EQL definitions in executable control plans.
- Bound OneDev delegations to independent Validator evidence and exact plan
  digests.

## [0.2.0] - 2026-08-08

- Added bounded GitHub organization audits, governed control plans, private
  authority grants, and read-back-validated remote actions.

## [0.1.1] - 2026-08-08

- Completed the package rename to `diagit` and hardened packaging and event-store
  tests.

## [0.1.0] - 2026-08-08

- Added the initial event-sourced, read-only Git fleet auditor.
