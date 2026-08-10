from __future__ import annotations

from pathlib import Path

import pytest

from diagit.infrastructure.event_store import CorruptEventStore, EventStore
from diagit.v1 import audit_pb2


def test_protobuf_events_round_trip_with_monotonic_sequences(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "events.pb")
    events = store.append(
        [
            audit_pb2.AuditEvent(
                stream_id="run-1", run_started=audit_pb2.AuditRunStarted(run_id="run-1", root="/tmp")
            ),
            audit_pb2.AuditEvent(
                stream_id="run-1",
                run_completed=audit_pb2.AuditRunCompleted(run_id="run-1", repository_count=0),
            ),
        ]
    )
    assert [event.sequence for event in events] == [1, 2]
    restored = list(store.events())
    assert [event.WhichOneof("payload") for event in restored] == ["run_started", "run_completed"]
    assert all(event.event_id and event.schema_version == 2 for event in restored)
    assert restored[0].previous_hash == ""
    assert len(restored[0].event_hash) == 64
    assert restored[1].previous_hash == restored[0].event_hash
    assert len(restored[1].event_hash) == 64


def test_truncated_event_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "events.pb"
    path.write_bytes(b"\x05abc")
    with pytest.raises(CorruptEventStore, match="truncated"):
        list(EventStore(path).events())


def test_tampered_event_hash_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "events.pb"
    store = EventStore(path)
    store.append([
        audit_pb2.AuditEvent(
            stream_id="run-1",
            run_started=audit_pb2.AuditRunStarted(run_id="run-1", root="/tmp"),
        )
    ])
    payload = bytearray(path.read_bytes())
    payload[-1] ^= 1
    path.write_bytes(payload)

    with pytest.raises(CorruptEventStore, match="hash mismatch"):
        list(store.events())
