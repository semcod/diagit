"""Append-only, length-delimited protobuf event storage."""

try:
    import fcntl

    def _lock_sh(handle: BinaryIO) -> None:
        fcntl.flock(handle, fcntl.LOCK_SH)

    def _lock_ex(handle: BinaryIO) -> None:
        fcntl.flock(handle, fcntl.LOCK_EX)

except ImportError:

    def _lock_sh(handle: BinaryIO) -> None:
        pass

    def _lock_ex(handle: BinaryIO) -> None:
        pass

import hashlib
import os
import uuid
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import BinaryIO

from google.protobuf.message import DecodeError

from diagit.v1 import audit_pb2


class CorruptEventStore(RuntimeError):
    code = "DIAGIT-EVENT-INTEGRITY"


def _event_digest(event: audit_pb2.AuditEvent) -> str:
    canonical = audit_pb2.AuditEvent()
    canonical.CopyFrom(event)
    canonical.event_hash = ""
    return hashlib.sha256(canonical.SerializeToString(deterministic=True)).hexdigest()


def _encode_varint(value: int) -> bytes:
    encoded = bytearray()
    while value > 0x7F:
        encoded.append((value & 0x7F) | 0x80)
        value >>= 7
    encoded.append(value)
    return bytes(encoded)


def _read_varint(handle: BinaryIO) -> int | None:
    read = handle.read
    value = 0
    for shift in range(0, 70, 7):
        raw = read(1)
        if not raw:
            if shift == 0:
                return None
            raise CorruptEventStore("truncated event length")
        byte = raw[0]
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value
    raise CorruptEventStore("invalid event length")


class EventStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def events(self, after_sequence: int = 0) -> Iterator[audit_pb2.AuditEvent]:
        if not self.path.exists():
            return
        with self.path.open("rb") as handle:
            _lock_sh(handle)
            yield from self._events_from_handle(handle, after_sequence)

    @staticmethod
    def _events_from_handle(handle: BinaryIO, after_sequence: int = 0) -> Iterator[audit_pb2.AuditEvent]:
        expected_sequence = 1
        previous_hash = ""
        while (size := _read_varint(handle)) is not None:
            payload = handle.read(size)
            if len(payload) != size:
                raise CorruptEventStore("truncated event payload")
            event = audit_pb2.AuditEvent()
            try:
                event.ParseFromString(payload)
            except DecodeError as exc:
                raise CorruptEventStore("invalid protobuf event") from exc
            if event.sequence != expected_sequence:
                raise CorruptEventStore(
                    f"non-contiguous event sequence: expected {expected_sequence}, got {event.sequence}"
                )
            digest = _event_digest(event)
            if event.schema_version >= 2:
                if event.previous_hash != previous_hash:
                    raise CorruptEventStore(f"event {event.sequence} previous hash mismatch")
                if event.event_hash != digest:
                    raise CorruptEventStore(f"event {event.sequence} hash mismatch")
            previous_hash = digest
            expected_sequence += 1
            if event.sequence > after_sequence:
                yield event

    def append(self, events: Iterable[audit_pb2.AuditEvent]) -> list[audit_pb2.AuditEvent]:
        pending = list(events)
        if not pending:
            return []
        with self.path.open("a+b") as handle:
            _lock_ex(handle)
            handle.seek(0)
            existing = list(self._events_from_handle(handle))
            last_sequence = existing[-1].sequence if existing else 0
            previous_hash = _event_digest(existing[-1]) if existing else ""
            handle.seek(0, os.SEEK_END)
            for event in pending:
                last_sequence += 1
                event.sequence = last_sequence
                event.event_id = event.event_id or str(uuid.uuid4())
                event.schema_version = 2
                event.occurred_at.GetCurrentTime()
                event.previous_hash = previous_hash
                event.event_hash = ""
                event.event_hash = _event_digest(event)
                previous_hash = event.event_hash
                payload = event.SerializeToString(deterministic=True)
                handle.write(_encode_varint(len(payload)))
                handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        return pending
