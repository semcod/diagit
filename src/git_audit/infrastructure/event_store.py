"""Append-only, length-delimited protobuf event storage."""

from __future__ import annotations

import fcntl
import os
import uuid
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import BinaryIO

from google.protobuf.message import DecodeError

from git_audit.v1 import audit_pb2


class CorruptEventStore(RuntimeError):
    pass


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
            fcntl.flock(handle, fcntl.LOCK_SH)
            yield from self._events_from_handle(handle, after_sequence)

    @staticmethod
    def _events_from_handle(handle: BinaryIO, after_sequence: int = 0) -> Iterator[audit_pb2.AuditEvent]:
        while (size := _read_varint(handle)) is not None:
            payload = handle.read(size)
            if len(payload) != size:
                raise CorruptEventStore("truncated event payload")
            event = audit_pb2.AuditEvent()
            try:
                event.ParseFromString(payload)
            except DecodeError as exc:
                raise CorruptEventStore("invalid protobuf event") from exc
            if event.sequence > after_sequence:
                yield event

    def append(self, events: Iterable[audit_pb2.AuditEvent]) -> list[audit_pb2.AuditEvent]:
        pending = list(events)
        if not pending:
            return []
        with self.path.open("a+b") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            handle.seek(0)
            last_sequence = max((event.sequence for event in self._events_from_handle(handle)), default=0)
            handle.seek(0, os.SEEK_END)
            for event in pending:
                last_sequence += 1
                event.sequence = last_sequence
                event.event_id = event.event_id or str(uuid.uuid4())
                event.schema_version = 1
                event.occurred_at.GetCurrentTime()
                payload = event.SerializeToString()
                handle.write(_encode_varint(len(payload)))
                handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        return pending
