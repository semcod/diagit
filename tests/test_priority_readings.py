from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from wellmanifest_priority import load_readings  # type: ignore[import-untyped]

from diagit.application.service import AuditService
from diagit.cli import main
from diagit.messages import AuditFleet, Findings, FleetSummary
from diagit.priority_readings import PriorityReadingsError, build_priority_readings


def priority_document(*, producer: str = "diagit://fleet/query/findings?severity=SEVERITY_ERROR&limit=2") -> dict[str, Any]:
    return {
        "schema": "wellmanifest.priority/v1",
        "id": "subactor.test",
        "version": "1.0.0",
        "effect": "propose-only",
        "signals": [
            {
                "name": "error_findings",
                "kind": "metric",
                "producer": producer,
                "unit": "findings",
                "window": "15m",
                "absent": "hold",
            },
            {
                "name": "ready_queue_items",
                "kind": "metric",
                "producer": "queue-agent://snapshot/query/summary.ready",
                "unit": "items",
                "window": "15m",
                "absent": "hold",
            },
        ],
        "priorities": [
            {
                "id": "clear_errors",
                "tier": "standard",
                "intent": "Clear observed errors.",
                "because": "Errors are verified failures.",
                "base": 10,
                "satisfiedWhen": {"signal": "error_findings", "op": "==", "value": 0},
            }
        ],
    }


class StubService:
    def __init__(self, finding_count: int = 5) -> None:
        self.finding_count = finding_count
        self.queries: list[object] = []

    def query(self, query: FleetSummary | Findings) -> object:
        self.queries.append(query)
        if isinstance(query, FleetSummary):
            return {
                "status": "complete",
                "run_id": "run-123",
                "completed_at": "2026-08-20T08:00:00Z",
            }
        remaining = max(0, self.finding_count - query.offset)
        return [{} for _ in range(min(query.limit, remaining))]


def test_builds_digest_bound_paginated_subset() -> None:
    document = priority_document()
    service = StubService()

    payload = build_priority_readings(
        document,
        service,
        observed_at="2026-08-20T08:00:01Z",
    )

    envelope = load_readings(document, payload)
    assert envelope.revision == "diagit:fleet:run-123"
    assert payload["readings"] == {
        "error_findings": {
            "observedAt": "2026-08-20T08:00:00Z",
            "producerRef": "diagit://fleet/query/findings?severity=SEVERITY_ERROR&limit=2",
            "value": 5.0,
        }
    }
    finding_queries = [query for query in service.queries if isinstance(query, Findings)]
    assert [query.offset for query in finding_queries] == [0, 2, 4]


def test_rejects_non_findings_diagit_producer() -> None:
    document = priority_document(producer="diagit://fleet/query/summary")
    with pytest.raises(PriorityReadingsError, match="fleet findings query"):
        build_priority_readings(document, StubService(), observed_at="2026-08-20T08:00:01Z")


def test_requires_completed_audit() -> None:
    class EmptyService:
        def query(self, query: FleetSummary | Findings) -> object:
            return {"status": "empty"}

    with pytest.raises(PriorityReadingsError, match="completed Diagit fleet audit"):
        build_priority_readings(priority_document(), EmptyService())


def test_cli_emits_readings_from_projection(
    fleet: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    state_dir = tmp_path / "state"
    service = AuditService(state_dir)
    service.execute(AuditFleet(fleet, workers=1))
    service.close()
    document_path = tmp_path / "priority.json"
    document = priority_document()
    document_path.write_text(json.dumps(document), encoding="utf-8")

    assert main([
        "--state-dir",
        str(state_dir),
        "priority",
        "readings",
        "--document",
        str(document_path),
    ]) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["schema"] == "wellmanifest.priority/readings/v1"
    assert payload["readings"]["error_findings"]["value"] == 0
    load_readings(document, payload)
