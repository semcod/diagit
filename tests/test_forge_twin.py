from __future__ import annotations

from typing import Any

from diagit.application import forge_service
from diagit.application.forge_service import ForgeTwinService, recommend
from diagit.messages import AuditForgeAccounts, RecommendForgeProvider


def twin(provider: str, *, self_managed: bool, features: tuple[str, ...], visibility: str = "private") -> dict[str, Any]:
    return {
        "ok": True, "schema": "urirun.forge-account-twin/v1", "provider": provider,
        "instance_id": f"{provider}.example.test", "subject": {"id": "1", "username": "tom"},
        "scopes": [{"id": "scope:1", "name": "org", "kind": "organization"}],
        "repositories": [{"id": "repo:1", "full_name": "org/repo", "visibility": visibility,
                           "features": list(features), "default_branch": "main"}],
        "capabilities": {"actions": "actions" in features, "projects": "projects" in features,
                         "self_managed": self_managed},
        "collection": {"complete": True, "requests": 3, "errors": [], "truncated": False},
        "map_hash": "sha256:" + "a" * 64, "observed_at": "2026-08-08T12:00:00Z",
        "mutation_attempted": False,
    }


def test_recommendation_names_blockers_and_prefers_self_managed() -> None:
    result = recommend(
        [twin("github", self_managed=False, features=("actions",)),
         twin("gitlab", self_managed=True, features=("actions", "projects"))],
        RecommendForgeProvider(("actions", "projects"), "private", True),
    )
    assert result["status"] == "selected"
    assert result["selected"]["provider"] == "gitlab"
    assert result["candidates"][1]["blockers"] == ["capability_missing:projects"]
    assert result["policy_source"]["repository"] == "https://github.com/uri-twin/uri-twin-forge.git"
    assert result["policy_source"]["revision"] == "3061d584b5e82626ebd3ba2cf886114b6c0e519e"


def test_audit_appends_protobuf_event_and_rebuilds_projection(monkeypatch: Any, tmp_path: Any) -> None:
    monkeypatch.setattr(forge_service, "_load_collector", lambda provider: lambda **kwargs: twin(
        provider, self_managed=provider == "gitlab", features=("actions", "projects")
    ))
    service = ForgeTwinService(tmp_path)
    try:
        result = service.execute(AuditForgeAccounts(("github", "gitlab"), 100))
        assert result["status"] == "complete" and result["observed"] == 2
        assert result["policy_source"]["tag"] == "v0.1.0"
        selected = service.query(RecommendForgeProvider(("projects",), "private", True))
        assert selected["selected"]["provider"] == "gitlab"
        assert service.projection.rebuild(service.store.events()) > 0
        assert len(service.projection.forge_twins()) == 2
    finally:
        service.close()
