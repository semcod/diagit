# Ticket 140 · Extract focused repair planning and projection helpers

- **ID**: ticket-140
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-02

## Goal and scope

PLF-26082, semcod/diagit#141. SESSION_EXECUTION_AUTHORIZATION follows
the owner's instruction to continue the Planfile backlog.
Separate planning, event projection and comparison logic in four long
functions. Preserve the public API, serialized plans, dispatch order,
SQLite updates and read-only comparisons. No external actions or policy
changes. Independent review is required.

## Acceptance criteria

- [x] AC-01: Extract cohesive helpers in all four functions and check equivalence.
- [x] AC-02: Verify the full suite, strict types, lint and repository gate.

Verification on Python 3.13 included 308 passing tests, Ruff, mypy, the DSL gate and wheel checks. A comparison with e390bce reproduced all 487 results including serialized plans and SQLite state. Earlier runs each missed a short audit deadline under load. The complete rerun passed with the original deadlines.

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
