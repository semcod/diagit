# Ticket 052: replace-priority-git-url-with-package-contract

- **ID**: ticket-052
- **Owner**: antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: VALIDATION
- **Created**: 2026-09-24

## Goal and scope

1. Replace the Git URL runtime dependency on `wellmanifest-priority` in `pyproject.toml` with a bounded version contract (`wellmanifest-priority>=0.1.0.dev0,<0.2`).
2. Ensure minimal and offline Control images do not require git and external network access during build when consuming the Priority package contract.

## Acceptance criteria

- [x] AC-01: `pyproject.toml` declares `wellmanifest-priority` with a bounded package version contract instead of a Git URL.
- [x] AC-02: Full verification suite and governance checks pass with `GOV-PASS` (0 errors, 0 warnings).
