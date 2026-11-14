from __future__ import annotations

import json
from pathlib import Path

import pytest

from diagit.infrastructure.fleet_probe import (
    ORG_ALIASES_FILENAME,
    ORG_ALIASES_SCHEMA,
    apply_fleet_findings,
    load_workspace_org_aliases,
    parse_org_aliases,
    remote_repository_identity,
    resolve_organization_aliases,
)
from diagit.v1 import audit_pb2


def _snapshot(repository_id: str, path: str, remote_url: str) -> audit_pb2.RepositorySnapshot:
    return audit_pb2.RepositorySnapshot(
        repository_id=repository_id,
        path=path,
        remote_url=remote_url,
    )


def test_remote_identity_normalizes_https_ssh_and_scp_urls() -> None:
    urls = (
        "https://token@github.com/SubActor/Diagit.git",
        "ssh://git@github.com/SubActor/Diagit.git",
        "git@github.com:SubActor/Diagit.git",
    )
    identities = [remote_repository_identity(url) for url in urls]
    assert all(identity is not None for identity in identities)
    assert {identity.canonical_remote for identity in identities if identity} == {
        "github.com/subactor/diagit"
    }
    assert {identity.repository_id for identity in identities if identity} == {
        "SubActor/Diagit"
    }
    assert remote_repository_identity("/srv/git/diagit.git") is None
    assert remote_repository_identity("file:///srv/git/diagit.git") is None


def test_fleet_findings_report_mismatch_and_independent_duplicate() -> None:
    primary = _snapshot(
        "subactor/diagit",
        "/fleet/subactor/diagit",
        "https://github.com/subactor/diagit.git",
    )
    duplicate = _snapshot(
        "semcod/diagit-copy",
        "/fleet/semcod/diagit-copy",
        "git@github.com:subactor/diagit.git",
    )
    apply_fleet_findings(
        [primary, duplicate],
        {
            primary.path: ("/fleet/subactor/diagit/.git", False),
            duplicate.path: ("/fleet/semcod/diagit-copy/.git", False),
        },
    )

    assert [item.code for item in primary.findings] == ["DUPLICATE_REMOTE_CHECKOUT"]
    assert [item.code for item in duplicate.findings] == [
        "REMOTE_PATH_MISMATCH",
        "DUPLICATE_REMOTE_CHECKOUT",
    ]
    assert duplicate.findings[0].evidence == {
        "local_repository": "semcod/diagit-copy",
        "remote_repository": "subactor/diagit",
        "path": "/fleet/semcod/diagit-copy",
    }


def test_linked_worktree_is_not_a_duplicate_or_path_mismatch() -> None:
    primary = _snapshot(
        "subactor/diagit",
        "/fleet/subactor/diagit",
        "https://github.com/subactor/diagit.git",
    )
    linked = _snapshot(
        "subactor/diagit-ticket",
        "/fleet/subactor/diagit-ticket",
        "https://github.com/subactor/diagit.git",
    )
    common = "/fleet/subactor/diagit/.git"
    apply_fleet_findings(
        [primary, linked],
        {primary.path: (common, False), linked.path: (common, True)},
    )
    assert not primary.findings
    assert not linked.findings


def test_declared_organization_aliases_suppress_false_mismatch_but_keep_genuine_mismatches() -> None:
    heyasa_repo = _snapshot(
        "paxlet-com/heyasa",
        "/fleet/paxlet-com/heyasa",
        "git@github.com:heyasa/heyasa.git",
    )
    paxlet_repo = _snapshot(
        "paxlet-com/paxlet-web",
        "/fleet/paxlet-com/paxlet-web",
        "https://github.com/paxlet-com/paxlet-web.git",
    )
    wrong_owner = _snapshot(
        "paxlet-com/foreign-lib",
        "/fleet/paxlet-com/foreign-lib",
        "git@github.com:rogue-org/foreign-lib.git",
    )
    wrong_repo_name = _snapshot(
        "paxlet-com/local-rename",
        "/fleet/paxlet-com/local-rename",
        "git@github.com:heyasa/actual-upstream.git",
    )
    duplicate_heyasa = _snapshot(
        "heyasa/heyasa",
        "/fleet/heyasa/heyasa",
        "https://github.com/heyasa/heyasa.git",
    )
    snapshots = [heyasa_repo, paxlet_repo, wrong_owner, wrong_repo_name, duplicate_heyasa]
    metadata = {snap.path: (f"{snap.path}/.git", False) for snap in snapshots}

    aliases = parse_org_aliases(("paxlet-com=heyasa", "paxlet-com=paxlet-com"))
    assert aliases == {"paxlet-com": ("heyasa", "paxlet-com")}

    apply_fleet_findings(snapshots, metadata, organization_aliases=aliases)

    # Aliased heyasa/heyasa and direct paxlet-com/paxlet-web do NOT emit REMOTE_PATH_MISMATCH
    assert [f.code for f in paxlet_repo.findings] == []
    assert [f.code for f in heyasa_repo.findings] == ["DUPLICATE_REMOTE_CHECKOUT"]
    assert [f.code for f in duplicate_heyasa.findings] == ["DUPLICATE_REMOTE_CHECKOUT"]
    # Undeclared owner and mismatched repository name STILL emit REMOTE_PATH_MISMATCH
    assert [f.code for f in wrong_owner.findings] == ["REMOTE_PATH_MISMATCH"]
    assert [f.code for f in wrong_repo_name.findings] == ["REMOTE_PATH_MISMATCH"]


def test_workspace_org_aliases_config_discovery_and_symlink_rejection(tmp_path: Path) -> None:
    assert load_workspace_org_aliases(tmp_path) == {}

    config_file = tmp_path / ORG_ALIASES_FILENAME
    config_file.write_text(
        json.dumps(
            {
                "schema": ORG_ALIASES_SCHEMA,
                "organization_aliases": {
                    "Paxlet-Com": ["Heyasa", "paxlet-com"],
                    "legacy-dir": "semcod",
                },
            }
        ),
        encoding="utf-8",
    )
    merged = resolve_organization_aliases(tmp_path, ("paxlet-com=subactor",))
    assert merged == {
        "legacy-dir": ("semcod",),
        "paxlet-com": ("heyasa", "paxlet-com", "subactor"),
    }

    # Symlinked config is rejected fail-closed
    config_file.unlink()
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps({"organization_aliases": {"a": "b"}}), encoding="utf-8")
    config_file.symlink_to(outside)
    with pytest.raises(ValueError, match="symlink is forbidden"):
        load_workspace_org_aliases(tmp_path)

    for bad_spec in ("missing-equals", "=heyasa", "paxlet-com=", "../escape=heyasa", "paxlet/sub=heyasa"):
        with pytest.raises(ValueError, match="org_alias"):
            parse_org_aliases((bad_spec,))
