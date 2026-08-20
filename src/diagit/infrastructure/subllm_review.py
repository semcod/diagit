"""Advisory SubLLM opinions on worktree findings and control plans.

The advisory opinion is never the trust root. Deterministic checks decide
whether a plan may be applied; this module only explains, summarises and
recommends. Every failure path — no `subllm` installed, no credential, a
provider outage, a malformed answer — degrades to an `advisory_unavailable`
result carrying the reason. Nothing here raises into a caller, because an
unreachable model must not be able to block or to green-light a repair.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any

_APPLICATION = "diagit"
_MAX_ITEMS = 40
_MAX_OUTPUT_TOKENS = 700


@dataclass(frozen=True)
class Advisory:
    role: str
    status: str
    summary: str = ""
    model: str = ""
    items: list[dict[str, str]] = field(default_factory=list)
    unavailable_reason: str = ""

    @property
    def available(self) -> bool:
        return self.status == "advisory"

    def as_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "status": self.status,
            "model": self.model,
            "summary": self.summary,
            "items": self.items,
            "unavailable_reason": self.unavailable_reason or None,
        }


def _unavailable(role: str, reason: str) -> Advisory:
    return Advisory(role=role, status="advisory_unavailable", unavailable_reason=reason)


def _route(function: str) -> Any:
    """The resolved SubLLM route for a function, credential included.

    Returned whole rather than unpacked: `ResolvedRoute.litellm_kwargs()` also
    carries `api_base`, `extra_headers` and per-provider request fields, and it
    refuses the Cursor SDK transport that must not go through LiteLLM at all.
    Rebuilding those by hand silently drops them for any provider that needs a
    custom base URL.
    """
    try:
        from subllm import MissingCredentialError, resolve
    except ImportError as error:  # optional dependency
        raise RuntimeError(f"subllm is not installed: {error}") from error
    try:
        return resolve(_APPLICATION, function)
    except MissingCredentialError as error:
        raise RuntimeError(f"no credential for a {function} route: {error}") from error


def _ask(function: str, system: str, user: str) -> tuple[str, str]:
    route = _route(function)
    import litellm

    # SubLLM owns provider transport, so the call is assembled there. Nothing
    # about the credential is handled here beyond passing the route through.
    response = litellm.completion(
        **route.litellm_kwargs(),
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        max_tokens=_MAX_OUTPUT_TOKENS,
        temperature=0,
        timeout=int(os.environ.get("DIAGIT_ADVISORY_TIMEOUT_SEC", "60")),
    )
    return str(response.choices[0].message.content or "").strip(), route.litellm_model


def _ask_json(function: str, system: str, user: str) -> tuple[dict[str, Any], str]:
    text, model = _ask(function, system + " Answer with JSON only.", user)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise RuntimeError("advisory response contained no JSON object")
    payload = json.loads(text[start : end + 1])
    if not isinstance(payload, dict):
        raise TypeError("advisory response was not a JSON object")
    return payload, model


def explain_overlap(evidence: dict[str, str]) -> Advisory:
    """Describe what actually collides between two worktrees."""
    role = "overlap-explanation"
    try:
        payload, model = _ask_json(
            "worktree-overlap",
            "You explain git merge conflicts between two branches of one repository. "
            "Be concrete and brief. Keys: summary (one sentence), order "
            "(which branch should merge first and why, one sentence).",
            json.dumps(
                {
                    "left_branch": evidence.get("left_branch", ""),
                    "right_branch": evidence.get("right_branch", ""),
                    "conflicting_paths": evidence.get("conflicting_paths", "").split(","),
                    "conflict_count": evidence.get("conflict_count", ""),
                },
                sort_keys=True,
            ),
        )
    except Exception as error:  # noqa: BLE001 - an advisory must never raise
        return _unavailable(role, str(error)[:300])
    return Advisory(
        role=role,
        status="advisory",
        model=model,
        summary=str(payload.get("summary", ""))[:600],
        items=[{"order": str(payload.get("order", ""))[:600]}],
    )


def classify_branches(
    repository_id: str, branches: list[str], default_ref: str
) -> Advisory:
    """Summarise branches that carry unique commits, so a human can triage."""
    role = "branch-classification"
    selected = sorted(branches)[:_MAX_ITEMS]
    if not selected:
        return _unavailable(role, "no branches to classify")
    try:
        payload, model = _ask_json(
            "worktree-branch-triage",
            "You triage stale git branches. For each branch return an object with "
            "keys branch, guess (what the work likely was, few words) and "
            "recommendation (one of keep, review, drop). Never recommend drop "
            "unless the name clearly marks it as a temporary or superseded branch. "
            "Return {\"branches\": [...]}.",
            json.dumps(
                {"repository": repository_id, "default_ref": default_ref, "branches": selected},
                sort_keys=True,
            ),
        )
    except Exception as error:  # noqa: BLE001 - an advisory must never raise
        return _unavailable(role, str(error)[:300])
    rows = payload.get("branches")
    items = [
        {
            "branch": str(row.get("branch", ""))[:200],
            "guess": str(row.get("guess", ""))[:200],
            "recommendation": str(row.get("recommendation", ""))[:20],
        }
        for row in (rows if isinstance(rows, list) else [])
        if isinstance(row, dict)
    ]
    return Advisory(
        role=role,
        status="advisory",
        model=model,
        summary=f"{len(items)} branch(es) triaged in {repository_id}",
        items=items[:_MAX_ITEMS],
    )


def review_plan(plan: dict[str, Any], findings: list[dict[str, Any]]) -> Advisory:
    """Second opinion on a control plan whose deterministic checks already passed."""
    role = "plan-review"
    try:
        payload, model = _ask_json(
            "worktree-plan-review",
            "You review a git maintenance plan that removes worktree registrations "
            "whose directory no longer exists. Deterministic checks have already "
            "passed and your verdict is advisory. Keys: verdict (one of agree, "
            "concern), summary (one sentence), concerns (array of short strings).",
            json.dumps({"plan": plan, "findings": findings[:_MAX_ITEMS]}, sort_keys=True)[:12000],
        )
    except Exception as error:  # noqa: BLE001 - an advisory must never raise
        return _unavailable(role, str(error)[:300])
    concerns = payload.get("concerns")
    return Advisory(
        role=role,
        status="advisory",
        model=model,
        summary=str(payload.get("summary", ""))[:600],
        items=[{"verdict": str(payload.get("verdict", ""))[:20]}]
        + [
            {"concern": str(item)[:300]}
            for item in (concerns if isinstance(concerns, list) else [])
        ][:_MAX_ITEMS],
    )
