from __future__ import annotations

from diagit.infrastructure.fleet_probe import (
    apply_fleet_findings,
    remote_repository_identity,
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
