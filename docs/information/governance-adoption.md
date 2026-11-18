---
{
  "schema": "wellmanifest.docs/document/v1",
  "id": "governance-adoption",
  "kind": "information",
  "version": 3,
  "title": "Published governance adoption in Diagit",
  "status": "proposed",
  "owner": "semcod/diagit",
  "created": "2026-09-10",
  "updated": "2026-11-18",
  "review_after": "2027-02-18",
  "source_revision": "86e9587857ec48efdfae4d899d71839da488383c",
  "affected_repositories": [
    "semcod/diagit"
  ],
  "evidence": [
    "https://github.com/semcod/diagit/issues/46",
    "https://github.com/wellmanifest/new-project/tree/d31beca68b9964c6af493a44974b247626294b65"
  ]
}
---

# Published governance adoption in Diagit

<!-- docs:section purpose -->
## Purpose

Adopt the authenticated Wellmanifest/new-project 0.20.20 release on the current Diagit base, completing the governance work attempted by stale PR43.

<!-- docs:section scope -->
## Scope

HOME remains subactor/diagit; governance is ADOPT wellmanifest/new-project. The Goal adoption generator used published revision d31beca68b9964c6af493a44974b247626294b65. Product source, dependencies and the existing request DSL are unchanged. The initial target ownership map assigns the packaging entrypoints and adopted DSL binding to integration; the accepted base had no governance ownership manifest. The repository has since moved to semcod/diagit.

<!-- docs:section content -->
## Implementation

The adopted package supplies governance schemas, gates, hooks and the pytest packaging entrypoint. Pytest loads wellmanifest_governance before collecting application tests. The separate .governance/dsl-manifest.json binds adopted schemas and validator code by SHA-256, preserving Wellmanifest ownership of standard semantics and Diagit responsibility for local validation.

The existing scripts/verify remains the product gate. Run it with an installed Diagit test environment and WELLMANIFEST_DSL_ROOT pointing to the workflow-pinned wellmanifest/dsl revision 8b5ef587a0eda2d16b6f979b991f66c7b3590fbe. Keep that dependency outside the source tree or in the established ignored vendor location, so manifest discovery does not mistake its own contracts for Diagit contracts.

<!-- docs:section evidence -->
## Validation

Local validation of the adoption working tree on the exact base above passed on 2026-09-10: GOV-PASS, 169 pytest tests, mypy over 57 files, DSL validate/changes/gate, wheel build and all existing wheel-content assertions. Wheel version is 0.12.1. The first PR47 run on nvidia-subactor passed Ruff and mypy but exposed an unignored CI dependency checkout. The exact /vendor/wellmanifest-dsl/ exclusion prevents downloaded external source from being misclassified as candidate implementation; tracked DSL contracts remain checked. Ruff also passed with --no-respect-gitignore: its default traversal in this hidden linked checkout reported no Python files because the primary checkout ignores .worktrees. The explicit run covered src and tests.

<!-- docs:section limitations -->
## Limits

These are local development results, not protected publication receipts. The local pre-commit guard rejected the commit with GOV-WORKTREE-OVERLAP-001: two clean historical PR43 checkouts at 46654c0b64b495efbcbae3f3615c2e38b2dc8c9a overlap this adoption. Their branches were preserved in private recovery bundle SHA-256 36d37b3ae708b8accbaba555fbcde69be21d45c8a2d52a5873bdfeb006ad3f6f and restored to an isolated bare repository to verify recoverability. The user explicitly authorized the handoff. After rechecking both clean trees and the recovery bundle, both historical checkouts were detached at the accepted base. Their original branches, registrations and leases remain preserved; ticket-046 is the sole active implementation checkout. The independent local OneDev profile and Validator policy still need verification. The older PR43 remains open until its material changes are compared and an independently merged replacement exists. This adoption does not establish Windows coverage for other repositories or fleet-wide autonomy.

<!-- docs:section next_actions -->
## Publication

Publish the candidate, obtain deployed OneDev verification for its exact head and current base, and submit it to the independent local Validator. Close PR43 only after the replacement is merged and any distinct material deliverable is accounted for.
