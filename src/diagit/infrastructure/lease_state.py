"""Classify ``.subactor/leases/*.json`` change leases as live or stale.

A lease file that still exists is not proof of live work: an owner that died
leaves ``phase: claimed`` behind with an ``expiresAt`` in the past. The ticket
radar used to count every file as an active lease, which hid exactly those
stranded claims. Read-only; never modifies or releases a lease.
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

LIVE_PHASES = frozenset({"claimed", "editing", "validating", "publication_frozen", "dispatching"})
TERMINAL_PHASES = frozenset({"released", "merged", "closed", "cancelled", "approved"})


def _expiry(value: object) -> float | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip()).timestamp()
    except ValueError:
        return None


def classify_lease(data: object, now: float) -> str:
    """Return ``live``, ``stale`` or ``terminal`` for one parsed lease document."""
    if not isinstance(data, dict):
        return "live"  # Unreadable ownership is never reported as free.
    phase = str(data.get("phase") or data.get("status") or "").strip().lower()
    if phase in TERMINAL_PHASES:
        return "terminal"
    if phase == "expired":
        return "stale"
    expires = _expiry(data.get("expiresAt"))
    if expires is not None and now >= expires:
        return "stale"
    return "live"


def count_leases(leases_dir: Path, now: float | None = None) -> tuple[int, int]:
    """Return ``(live, stale)`` lease counts for one repository lease directory."""
    reference = time.time() if now is None else now
    live = stale = 0
    for path in sorted(leases_dir.glob("*.json")):
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        state = classify_lease(data, reference)
        live += state == "live"
        stale += state == "stale"
    return live, stale
