# Ticket 086: Normalize Python version findings and report audit pagination

- **ID**: ticket-086
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-11-18

## Goal and scope

Resolve Planfile PLF-002. SESSION_EXECUTION_AUTHORIZATION covers implementing, testing and submitting this repair for independent publication. Compare Python version declarations and PyPI metadata using PEP 440. Read plain version files only when they contain a version. This slice covers version diagnostics. PLF-002 also tracks audit pagination, which needs the CLI parser-contract digest covered by a coordinated write.

## Acceptance criteria

- [x] AC-01: Equivalent Python versions produce no drift finding, while distinct versions still do.
- [x] AC-02: Documentation in a version file produces no registry candidate or spurious drift.
- [ ] Follow-up under PLF-002: publish the pagination fields together with the matching CLI parser-contract digest.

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
