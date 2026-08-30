"""Typed, non-authorizing priority readings derived from Diagit projections."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Protocol

from wellmanifest_priority import (  # type: ignore[import-untyped]
    READINGS_SCHEMA,
    document_identity,
    load_readings,
    validate,
)

from diagit.messages import Findings, FleetSummary
from diagit.uri import InvalidProcessUri, parse_process_uri


class PriorityReadingsError(ValueError):
    """The requested priority projection is not safe or cannot be observed."""


class QueryService(Protocol):
    def query(self, query: FleetSummary | Findings) -> object: ...


def _count_findings(service: QueryService, query: Findings) -> int:
    if query.offset != 0:
        raise PriorityReadingsError("priority producer URI must start at offset zero")
    total = 0
    offset = 0
    while True:
        page = service.query(
            Findings(
                code=query.code,
                severity=query.severity,
                limit=query.limit,
                offset=offset,
            )
        )
        if not isinstance(page, list):
            raise PriorityReadingsError("Diagit findings producer returned a non-list result")
        total += len(page)
        if len(page) < query.limit:
            return total
        offset += query.limit


def build_priority_readings(
    document: Mapping[str, Any],
    service: QueryService,
    *,
    observed_at: str | None = None,
) -> dict[str, Any]:
    """Build a readings/v1 subset for allowlisted local Diagit producers.

    Producer strings are parsed only by Diagit's URI allowlist. Non-Diagit
    signals remain absent so the priority document's ``hold`` policy applies.
    """
    findings = validate(document)
    if findings:
        codes = ",".join(sorted({item.code for item in findings}))
        raise PriorityReadingsError(f"invalid priority document: {codes}")

    summary = service.query(FleetSummary())
    if not isinstance(summary, dict) or summary.get("status") != "complete":
        raise PriorityReadingsError("priority readings require a completed Diagit fleet audit")
    run_id = summary.get("run_id")
    completed_at = summary.get("completed_at")
    if not isinstance(run_id, str) or not run_id:
        raise PriorityReadingsError("completed Diagit audit has no run identity")
    if not isinstance(completed_at, str) or not completed_at:
        raise PriorityReadingsError("completed Diagit audit has no observation time")

    envelope_time = observed_at or datetime.now(UTC).isoformat().replace("+00:00", "Z")
    readings: dict[str, dict[str, Any]] = {}
    counts: dict[str, int] = {}
    for signal in document.get("signals") or []:
        producer = signal.get("producer")
        if not isinstance(producer, str) or not producer.startswith("diagit://"):
            continue
        if signal.get("kind") != "metric":
            raise PriorityReadingsError("Diagit priority producers currently support metric signals only")
        try:
            process = parse_process_uri(producer)
        except (InvalidProcessUri, ValueError) as error:
            raise PriorityReadingsError(f"unsupported Diagit priority producer: {producer}") from error
        if not isinstance(process, Findings):
            raise PriorityReadingsError("Diagit priority producer must be a fleet findings query")
        if producer not in counts:
            counts[producer] = _count_findings(service, process)
        readings[str(signal["name"])] = {
            "observedAt": completed_at,
            "producerRef": producer,
            "value": counts[producer],
        }

    payload: dict[str, Any] = {
        "schema": READINGS_SCHEMA,
        "document": document_identity(document),
        "observedAt": envelope_time,
        "revision": f"diagit:fleet:{run_id}",
        "readings": readings,
    }
    return dict(load_readings(document, payload).payload)
