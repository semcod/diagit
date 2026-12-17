"""Advisory OQLLM opinions on worktree findings and control plans.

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
import urllib.request
from dataclasses import dataclass, field
from typing import Any

_MAX_ITEMS = 40
_MAX_OUTPUT_TOKENS = 700
_MODEL = "qwen3.5:4b"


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


def _ask(function: str, system: str, user: str) -> tuple[str, str]:
    from diagit.ask_read import _oqllm_key, _oqllm_origin

    origin = _oqllm_origin()
    body = {
        "model": _MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "max_tokens": _MAX_OUTPUT_TOKENS,
        "temperature": 0,
        "reasoning_effort": "none",
    }
    request = urllib.request.Request(
        origin + "/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + _oqllm_key(),
        },
    )

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args: Any, **kwargs: Any) -> Any:
            return None

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(request, timeout=int(os.environ.get("DIAGIT_ADVISORY_TIMEOUT_SEC", "60"))) as response:
        raw = response.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise RuntimeError("advisory response exceeds 1 MiB")
    reply = json.loads(raw)
    if not isinstance(reply, dict) or reply.get("error"):
        raise RuntimeError("advisory backend error")
    choices = reply.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise RuntimeError("advisory response contained no choices")
    message = choices[0].get("message")
    if not isinstance(message, dict) or not isinstance(message.get("content"), str):
        raise TypeError("advisory response contained no content")
    return message["content"].strip(), str(reply.get("model") or _MODEL)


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
