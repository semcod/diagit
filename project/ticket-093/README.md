# Ticket 093: Resolve onedev password path cleanly, add worktrees details, parallelize probes

- **ID**: ticket-093
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-11-22

## Goal and scope

Fixes semcod/diagit#90:
- Add `resolve_onedev_password_file` searching explicit `--onedev-password-file`, `ONEDEV_AGENT_PASSWORD_FILE`, `~/.config/onedev-agent/admin-password`, `/etc/onedev-agent/admin-password`, and legacy fallback, and catch `OneDevControlError` in `diagit onedev` to return structured JSON instead of an unhandled traceback.
- Add `--details` and `--dirty-only` flags to `diagit worktrees` with per-worktree records and lease freshness breakdown (`live`, `expired`, `terminal`, `none`).
- Parallelize per-worktree `_dirty` / `_is_ancestor` checks in `worktree_probe.entries()` using `ThreadPoolExecutor` when `len(parsed) > 2`.

## Acceptance criteria

- [x] AC-01: `resolve_onedev_password_file` checks XDG/system paths and `diagit onedev` emits structured JSON error on missing password.
- [x] AC-02: `diagit worktrees --details` / `--dirty-only` exposes per-worktree status and lease freshness counts.
- [x] AC-03: `worktree_probe.entries()` parallelizes probes while preserving deterministic order.
- [x] AC-04: Unit tests, `./project/governance-check.sh`, and `wellman check` pass.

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
| Estimated effort | 57 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
