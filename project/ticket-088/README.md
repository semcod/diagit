# Ticket 088: Coordinate the audit CLI and its DSL parser contract

- **ID**: ticket-088
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-11-18

## Goal and scope

Resolve the allocation dependency in Planfile PLF-004 (GitHub #84) for the PLF-002 audit pagination change. The DSL manifest owner needs to allocate the exact parser adapter, its audit CLI test, and the manifest digest in one ticket. SESSION_EXECUTION_AUTHORIZATION covers implementing, testing and requesting independent publication.

## Acceptance criteria

- [x] AC-01: The repository allocator accepts the three-file scope for the DSL manifest owner.
- [x] AC-02: Adjacent application modules and broader source globs are rejected for that owner. The application workstream still rejects DSL manifest writes.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 48/100 |
| Complexity | M |
| Estimated effort | 44 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
