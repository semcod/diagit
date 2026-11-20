"""Ticket radar separates live change leases from stranded (expired) claims."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from diagit.infrastructure.lease_state import classify_lease, count_leases
from diagit.infrastructure.ticket_radar import inspect_repository_ticket_radar

NOW = 1_795_100_000.0  # 2026-11-19T10:53:20Z
PAST, FUTURE = "2026-11-18T16:45:12Z", "2026-11-30T00:00:00Z"


@pytest.mark.parametrize(
    ("document", "expected"),
    [
        ({"phase": "claimed", "expiresAt": FUTURE}, "live"),
        ({"phase": "editing"}, "live"),
        ({"phase": "claimed", "expiresAt": PAST}, "stale"),
        ({"phase": "validating", "expiresAt": PAST}, "stale"),
        ({"phase": "expired", "expiresAt": FUTURE}, "stale"),
        ({"phase": "released", "expiresAt": PAST}, "terminal"),
        ({"phase": "merged"}, "terminal"),
        ({"phase": "claimed", "expiresAt": "not-a-date"}, "live"),
        (None, "live"),
    ],
)
def test_classify_lease(document: object, expected: str) -> None:
    assert classify_lease(document, NOW) == expected


def _write(leases: Path, name: str, document: object) -> None:
    leases.mkdir(parents=True, exist_ok=True)
    text = document if isinstance(document, str) else json.dumps(document)
    (leases / f"{name}.json").write_text(text, encoding="utf-8")


def test_count_leases_splits_live_and_stale(tmp_path: Path) -> None:
    leases = tmp_path / ".subactor" / "leases"
    _write(leases, "ticket-1", {"phase": "claimed", "expiresAt": FUTURE})
    _write(leases, "ticket-2", {"phase": "claimed", "expiresAt": PAST})
    _write(leases, "ticket-3", {"phase": "released"})
    _write(leases, "ticket-4", "{broken")
    assert count_leases(leases, NOW) == (2, 1)


def test_repository_radar_reports_stale_leases(tmp_path: Path) -> None:
    leases = tmp_path / ".subactor" / "leases"
    _write(leases, "ticket-920", {"phase": "claimed", "expiresAt": PAST, "ownerActor": "agent:codex"})
    _write(leases, "ticket-921", {"phase": "released"})
    report = inspect_repository_ticket_radar(tmp_path)
    assert report["active_leases"] == 0
    assert report["stale_leases"] == 1
