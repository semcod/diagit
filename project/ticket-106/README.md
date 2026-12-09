# Ticket 106: Give the integration workstream ownership of uv.lock

- **ID**: ticket-106
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-09

## Goal and scope

`uv.lock` is declared in `delivery.dependencyManifestPaths` but no workstream owns it, so the
allocator refuses every ticket that has to refresh the lock:
`GOV-WORK-START-001: path(s) not owned by workstream 'integration': uv.lock (owned by no workstream)`.
The same gap keeps `pyproject.toml` at `0.12.5` while `uv.lock` still records `0.12.1`
(`PYTHON_UV_LOCK_VERSION_DRIFT`) and `uv lock --check` reports that the lockfile needs an update.

`integration` already owns `pyproject.toml`, `package.json`, `go.mod`, `Cargo.toml` and `pom.xml`;
this ticket adds `uv.lock` next to `pyproject.toml` in
`coordination.workstreams.integration.ownedPaths` of `.governance/manifest.json`, matching the
`integration` ownership used by `semcod/planfile` and `subactor/onedev-agent`.

Scope is limited to that ownership list. No lock content, dependency version, product code or
managed adoption file changes; the lock refresh itself is a follow-up `integration` ticket.

## Acceptance criteria

- [ ] AC-01: `coordination.workstreams.integration.ownedPaths` contains `uv.lock` and the manifest still validates against `.governance/manifest.schema.json`.
- [ ] AC-02: `project/governance-check.sh` passes for the exact changed file set of this ticket.
- [ ] AC-03: After merge, an `integration` ticket can be allocated with `--path uv.lock`.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 56/100 |
| Complexity | M |
| Estimated effort | 44 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
