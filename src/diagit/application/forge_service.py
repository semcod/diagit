"""CQRS handlers for provider-neutral Git forge digital twins."""

from __future__ import annotations

import importlib
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from diagit.infrastructure.event_store import EventStore
from diagit.infrastructure.projection import Projection
from diagit.messages import AuditForgeAccounts, RecommendForgeProvider
from diagit.v1 import audit_pb2

_COLLECTORS = {
    "github": ("urirun_connector_github", "account_query_twin"),
    "gitlab": ("urirun_connector_gitlab.core", "account_query_twin"),
    "gitea": ("urirun_connector_gitea.core", "account_query_twin"),
    "bitbucket": ("urirun_connector_bitbucket.core", "account_query_twin"),
}

FORGE_TWIN_POLICY_SOURCE = {
    "schema": "uri-twin.source/v1",
    "repository": "https://github.com/uri-twin/uri-twin-forge.git",
    "revision": "3061d584b5e82626ebd3ba2cf886114b6c0e519e",
    "tag": "v0.1.0",
    "baseline_path": "baseline/forge-surface.v1.json",
}


def _protobuf_twin(document: dict[str, Any]) -> audit_pb2.ForgeAccountTwin:
    if document.get("schema") != "urirun.forge-account-twin/v1":
        raise ValueError("forge_twin_schema_invalid")
    collection = document.get("collection") or {}
    snapshot = audit_pb2.ForgeAccountTwin(
        schema=document["schema"], provider=str(document.get("provider") or ""),
        instance_id=str(document.get("instance_id") or ""), map_hash=str(document.get("map_hash") or ""),
        observed_at=str(document.get("observed_at") or ""), complete=bool(collection.get("complete")),
        requests=int(collection.get("requests") or 0), errors=[str(item) for item in collection.get("errors", [])],
        capabilities={str(key): bool(value) for key, value in (document.get("capabilities") or {}).items()},
    )
    subject = document.get("subject") or {}
    snapshot.subject.CopyFrom(audit_pb2.ForgeSubject(
        id=str(subject.get("id") or ""), username=str(subject.get("username") or ""),
        display_name=str(subject.get("display_name") or ""),
        account_type=str(subject.get("account_type") or ""),
    ))
    snapshot.scopes.extend(audit_pb2.ForgeScope(
        id=str(row.get("id") or ""), name=str(row.get("name") or ""), kind=str(row.get("kind") or ""),
        role=str(row.get("role") or ""), private=bool(row.get("private")), url=str(row.get("url") or ""),
        parent_id=str(row.get("parent_id") or ""),
    ) for row in document.get("scopes", []))
    snapshot.repositories.extend(audit_pb2.ForgeRepository(
        id=str(row.get("id") or ""), full_name=str(row.get("full_name") or ""),
        scope_id=str(row.get("scope_id") or ""), project_id=str(row.get("project_id") or ""),
        default_branch=str(row.get("default_branch") or ""), visibility=str(row.get("visibility") or ""),
        archived=bool(row.get("archived")), fork=bool(row.get("fork")), url=str(row.get("url") or ""),
        updated_at=str(row.get("updated_at") or ""), size_bytes=int(row.get("size_bytes") or 0),
        features=[str(item) for item in row.get("features", [])],
    ) for row in document.get("repositories", []))
    if not snapshot.provider or not snapshot.instance_id or not snapshot.map_hash:
        raise ValueError("forge_twin_identity_invalid")
    return snapshot


def _load_collector(provider: str) -> Callable[..., dict[str, Any]]:
    try:
        module_name, attribute = _COLLECTORS[provider]
    except KeyError as error:
        raise ValueError(f"forge_provider_unknown:{provider}") from error
    try:
        module = importlib.import_module(module_name)
    except ImportError as error:
        raise RuntimeError(f"forge_connector_unavailable:{provider}") from error
    return cast(Callable[..., dict[str, Any]], getattr(module, attribute))


def recommend(twins: list[dict[str, Any]], query: RecommendForgeProvider) -> dict[str, Any]:
    required = set(query.required_features)
    candidates: list[dict[str, Any]] = []
    for twin in twins:
        capabilities = twin.get("capabilities") or {}
        repositories = list(twin.get("repositories") or [])
        missing = sorted(feature for feature in required if not capabilities.get(feature))
        matching = [row for row in repositories if not query.visibility or row.get("visibility") == query.visibility]
        blockers = [f"capability_missing:{item}" for item in missing]
        if query.visibility and not matching:
            blockers.append(f"visibility_unavailable:{query.visibility}")
        complete = bool(twin.get("complete"))
        score = len(matching) + (20 if complete else 0)
        if query.prefer_self_managed and capabilities.get("self_managed"):
            score += 50
        if blockers:
            score = -1
        candidates.append({
            "provider": twin.get("provider", ""), "instance_id": twin.get("instance_id", ""),
            "score": score, "eligible": not blockers, "matching_repositories": len(matching),
            "complete": complete, "map_hash": twin.get("map_hash", ""), "blockers": blockers,
        })
    candidates.sort(key=lambda row: (-int(row["eligible"]), -int(row["score"]), row["provider"], row["instance_id"]))
    selected = next((row for row in candidates if row["eligible"]), None)
    return {"status": "selected" if selected else "no_match", "selected": selected, "candidates": candidates,
            "policy_source": dict(FORGE_TWIN_POLICY_SOURCE),
            "requirements": {"features": sorted(required), "visibility": query.visibility,
                             "prefer_self_managed": query.prefer_self_managed}}


class ForgeTwinService:
    def __init__(self, state_dir: Path) -> None:
        state_dir = state_dir.expanduser().resolve()
        self.store = EventStore(state_dir / "events.pb")
        self.projection = Projection(state_dir / "projection.sqlite3")
        self.projection.apply(self.store.events(after_sequence=self.projection.last_sequence))

    def close(self) -> None:
        self.projection.close()

    def execute(self, command: AuditForgeAccounts) -> dict[str, Any]:
        events: list[audit_pb2.AuditEvent] = []
        failures: list[dict[str, str]] = []
        for provider in command.providers:
            try:
                result = _load_collector(provider)(max_items=command.max_items)
                if not result.get("ok"):
                    raise RuntimeError(str(result.get("error") or "forge_twin_collection_failed"))
                snapshot = _protobuf_twin(result)
                events.append(audit_pb2.AuditEvent(
                    stream_id=f"forge:{snapshot.provider}:{snapshot.instance_id}",
                    forge_account_twin_observed=audit_pb2.ForgeAccountTwinObserved(snapshot=snapshot),
                ))
            except (RuntimeError, ValueError) as error:
                failures.append({"provider": provider, "error": str(error)})
        applied = self.store.append(events)
        self.projection.apply(applied)
        return {"status": "complete" if not failures else ("partial" if events else "failed"),
                "observed": len(events), "failed": failures, "providers": list(command.providers),
                "policy_source": dict(FORGE_TWIN_POLICY_SOURCE)}

    def query(self, query: RecommendForgeProvider) -> dict[str, Any]:
        return recommend(self.projection.forge_twins(), query)
