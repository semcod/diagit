"""Versioned diagnostic registry and canonical finding metadata."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
from typing import Any

from diagit.v1 import audit_pb2

REGISTRY_SCHEMA = "diagit.diagnostic-registry/v1"

_SEVERITIES = {
    "INFO": audit_pb2.SEVERITY_INFO,
    "WARNING": audit_pb2.SEVERITY_WARNING,
    "ERROR": audit_pb2.SEVERITY_ERROR,
    "CRITICAL": audit_pb2.SEVERITY_CRITICAL,
}


class DiagnosticRegistryError(ValueError):
    pass


@dataclass(frozen=True)
class DiagnosticDefinition:
    diagnostic_id: str
    code: str
    category: str
    severity: Any
    severity_name: str
    error_class: str
    retryable: bool
    message: str
    repair_uri: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.diagnostic_id,
            "code": self.code,
            "category": self.category,
            "severity": self.severity_name,
            "error_class": self.error_class,
            "retryable": self.retryable,
            "message": self.message,
            "repair_uri": self.repair_uri or None,
        }


@lru_cache(maxsize=1)
def registry() -> dict[str, DiagnosticDefinition]:
    resource = files("diagit").joinpath("diagnostics.v1.json")
    payload = json.loads(resource.read_text(encoding="utf-8"))
    if payload.get("schema") != REGISTRY_SCHEMA or payload.get("version") != 1:
        raise DiagnosticRegistryError("diagnostic registry has an unsupported schema")
    definitions: dict[str, DiagnosticDefinition] = {}
    identifiers: set[str] = set()
    for row in payload.get("diagnostics", []):
        code = str(row.get("code", ""))
        diagnostic_id = str(row.get("id", ""))
        severity_name = str(row.get("severity", ""))
        if not code or code in definitions:
            raise DiagnosticRegistryError(f"duplicate or missing diagnostic code: {code!r}")
        if not diagnostic_id or diagnostic_id in identifiers:
            raise DiagnosticRegistryError(f"duplicate or missing diagnostic id: {diagnostic_id!r}")
        if severity_name not in _SEVERITIES:
            raise DiagnosticRegistryError(f"invalid severity for {code}: {severity_name!r}")
        definition = DiagnosticDefinition(
            diagnostic_id=diagnostic_id,
            code=code,
            category=str(row.get("category", "")),
            severity=_SEVERITIES[severity_name],
            severity_name=severity_name,
            error_class=str(row.get("error_class", "")),
            retryable=bool(row.get("retryable", False)),
            message=str(row.get("message", "")),
            repair_uri=str(row.get("repair_uri", "")),
        )
        if not definition.category or not definition.error_class or not definition.message:
            raise DiagnosticRegistryError(f"incomplete diagnostic definition: {code}")
        definitions[code] = definition
        identifiers.add(diagnostic_id)
    if not definitions:
        raise DiagnosticRegistryError("diagnostic registry is empty")
    return definitions


def diagnostic(code: str) -> DiagnosticDefinition:
    try:
        return registry()[code]
    except KeyError as exc:
        raise DiagnosticRegistryError(f"unregistered diagnostic code: {code}") from exc


def diagnostics_catalog() -> list[dict[str, Any]]:
    return [definition.as_dict() for definition in sorted(registry().values(), key=lambda item: item.diagnostic_id)]
