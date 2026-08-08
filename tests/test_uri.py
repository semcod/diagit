from __future__ import annotations

from pathlib import Path

import pytest

from git_audit.messages import AuditFleet, Findings, FleetSummary, RebuildProjection, RepositoryReport
from git_audit.uri import InvalidProcessUri, parse_process_uri


def test_uri_catalog_maps_to_messages() -> None:
    assert parse_process_uri("git-audit://fleet/query/summary") == FleetSummary()
    assert parse_process_uri("git-audit://projection/rebuild") == RebuildProjection()
    assert parse_process_uri("git-audit://fleet/query/findings?code=NO_LICENSE&limit=5") == Findings(
        code="NO_LICENSE", limit=5
    )
    assert parse_process_uri("git-audit://repository/subactor/core/query/report") == RepositoryReport(
        "subactor/core"
    )
    assert parse_process_uri("git-audit://fleet/audit?root=%2Ftmp%2Fgithub&workers=3") == AuditFleet(
        Path("/tmp/github"), 3
    )


@pytest.mark.parametrize(
    "uri",
    [
        "https://fleet/query/summary",
        "git-audit://fleet/delete/everything",
        "git-audit://fleet/audit?command=rm",
        "git-audit://repository/a%2Fb/c/query/report",
    ],
)
def test_uri_catalog_rejects_unknown_processes(uri: str) -> None:
    with pytest.raises((InvalidProcessUri, ValueError)):
        parse_process_uri(uri)
