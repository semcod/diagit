# Ticket 107: Refresh uv.lock to match pyproject 0.12.5 and current dependency floors

- **ID**: ticket-107
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-09

## Goal and scope

`uv lock --check` reports that `uv.lock` needs an update. The lock still records `diagit 0.12.1`
while `pyproject.toml` and `VERSION` are at `0.12.5` (`PYTHON_UV_LOCK_VERSION_DRIFT`), the `urtlog`
extra added by ticket-105 is missing from the lock, and `wellmanifest-priority` is still locked from a
git revision although `pyproject.toml` declares the registry range `>=0.1.0.dev0,<0.2`.

This ticket regenerates `uv.lock` with `uv lock`. No `pyproject.toml` specifier, product code, test or
documentation change is made.

## Acceptance criteria

- [ ] AC-01: `uv lock --check` passes.
- [ ] AC-02: `uv sync --frozen --no-dev --all-extras --no-editable` installs `diagit 0.12.5` and `uritime-urtlog 0.4.2`; `import urtlog` works.
- [ ] AC-03: `project/governance-check.sh` passes for the exact changed file set.
- [ ] AC-04: The diff touches `uv.lock` only, besides the ticket tracking files.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 44/100 |
| Complexity | M |
| Estimated effort | 48 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
