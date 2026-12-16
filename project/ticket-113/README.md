# Ticket 113: Preview read-only Diagit queries from Polish and English with ApiFit

- **ID**: ticket-113
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-16

## Goal and scope

Use ApiFit to select read-only queries and verify the corresponding fenced Diagit DSL with the native parser before returning a preview.

SESSION_EXECUTION_AUTHORIZATION: User requested further Semcod ApiFit integrations and validation.

## Acceptance criteria

- [x] AC-01: The optional python -m diagit.ask command maps summary, findings and repository prompts in Polish and English to matching CLI arguments and typed DSL queries.
- [x] AC-02: Unsupported or conflicting output and missing ApiFit stop the preview. No preview invokes a command, model or service. Existing commands remain available without ApiFit.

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
