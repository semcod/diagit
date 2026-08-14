from __future__ import annotations

from pathlib import Path

import pytest

from diagit.messages import (
    AuditFleet,
    AuditForgeAccounts,
    AuditOrganization,
    Findings,
    FleetSummary,
    OrganizationFindings,
    OrganizationSummary,
    RebuildProjection,
    RecommendForgeProvider,
    RepositoryReport,
)
from diagit.uri import InvalidProcessUri, parse_process_uri


def test_uri_catalog_maps_to_messages() -> None:
    assert parse_process_uri("diagit://fleet/query/summary") == FleetSummary()
    assert parse_process_uri("diagit://projection/rebuild") == RebuildProjection()
    assert parse_process_uri("diagit://github/subactor/audit") == AuditOrganization("subactor")
    assert parse_process_uri("diagit://github/subactor/query/summary") == OrganizationSummary("subactor")
    assert parse_process_uri(
        "diagit://github/subactor/query/findings?severity=SEVERITY_ERROR&limit=5&offset=10"
    ) == OrganizationFindings(
        "subactor", severity="SEVERITY_ERROR", limit=5, offset=10
    )
    assert parse_process_uri(
        "diagit://fleet/query/findings?code=NO_LICENSE&limit=5&offset=10"
    ) == Findings(
        code="NO_LICENSE", limit=5, offset=10
    )
    assert parse_process_uri("diagit://repository/subactor/core/query/report") == RepositoryReport(
        "subactor/core"
    )
    assert parse_process_uri("diagit://fleet/audit?root=%2Ftmp%2Fgithub&workers=3") == AuditFleet(
        Path("/tmp/github"), 3
    )
    assert parse_process_uri(
        "diagit://fleet/audit?root=%2Ftmp%2Fgithub&layout=organization"
    ) == AuditFleet(Path("/tmp/github"), layout="organization")
    assert parse_process_uri("diagit://forge/audit?providers=github%2Cgitlab&max_items=200") == AuditForgeAccounts(
        ("github", "gitlab"), 200
    )
    assert parse_process_uri(
        "diagit://forge/query/recommend?requires=actions%2Cprojects&visibility=private&prefer_self_managed=true"
    ) == RecommendForgeProvider(("actions", "projects"), "private", True)


@pytest.mark.parametrize(
    "uri",
    [
        "https://fleet/query/summary",
        "diagit://fleet/delete/everything",
        "diagit://fleet/audit?command=rm",
        "diagit://fleet/audit?layout=ambiguous",
        "diagit://repository/a%2Fb/c/query/report",
    ],
)
def test_uri_catalog_rejects_unknown_processes(uri: str) -> None:
    with pytest.raises((InvalidProcessUri, ValueError)):
        parse_process_uri(uri)
