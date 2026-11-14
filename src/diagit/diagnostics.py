"""Versioned diagnostic registry and canonical finding metadata."""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
from typing import Any

from diagit.v1 import audit_pb2

REGISTRY_SCHEMA = "diagit.diagnostic-registry/v2"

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


def _validate_boundary(raw: object) -> dict[str, Any]:
    if not isinstance(raw, dict) or raw.get("owner") != "diagit":
        raise DiagnosticRegistryError("diagnostic registry lacks valid responsibility_boundary")
    owns = raw.get("owns")
    excludes = raw.get("excludes")
    peers = raw.get("peer_boundaries")
    contract = raw.get("daemon_polling_contract")
    if (
        not isinstance(owns, list)
        or not owns
        or not isinstance(excludes, list)
        or not excludes
        or not isinstance(peers, dict)
        or "monag" not in peers
        or not isinstance(contract, dict)
        or not isinstance(contract.get("recommended_invocation"), str)
    ):
        raise DiagnosticRegistryError("diagnostic registry responsibility_boundary is incomplete")
    return copy.deepcopy(raw)


@lru_cache(maxsize=1)
def _loaded_registry() -> tuple[dict[str, DiagnosticDefinition], dict[str, Any]]:
    resource = files("diagit").joinpath("diagnostics.v2.json")
    payload = json.loads(resource.read_text(encoding="utf-8"))
    if payload.get("schema") != REGISTRY_SCHEMA or payload.get("version") != 2:
        raise DiagnosticRegistryError("diagnostic registry has an unsupported schema")
    boundary = _validate_boundary(payload.get("responsibility_boundary"))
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
    return definitions, boundary


def registry() -> dict[str, DiagnosticDefinition]:
    definitions, _ = _loaded_registry()
    return definitions


def responsibility_boundary() -> dict[str, Any]:
    _, boundary = _loaded_registry()
    return copy.deepcopy(boundary)


def diagnostic(code: str) -> DiagnosticDefinition:
    try:
        return registry()[code]
    except KeyError as exc:
        raise DiagnosticRegistryError(f"unregistered diagnostic code: {code}") from exc


def diagnostics_catalog() -> list[dict[str, Any]]:
    return [
        definition.as_dict()
        for definition in sorted(registry().values(), key=lambda item: item.diagnostic_id)
    ]
