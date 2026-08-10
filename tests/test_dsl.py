from __future__ import annotations

from pathlib import Path

import pytest

from diagit.dsl import DslError, grammar_text, parse_dsl, restrict_audit_root
from diagit.messages import AuditFleet, Findings, FleetSummary, RebuildProjection, RepositoryReport


def fenced(statement: str) -> str:
    return f"```diagitdsl\n{statement}\n```"


def test_gbnf_dsl_maps_to_cqrs_messages() -> None:
    assert parse_dsl(fenced("QUERY SUMMARY")) == FleetSummary()
    assert parse_dsl(fenced("COMMAND REBUILD")) == RebuildProjection()
    assert parse_dsl(fenced('QUERY REPOSITORY ID "subactor/diagit"')) == RepositoryReport(
        "subactor/diagit"
    )
    assert parse_dsl(
        fenced('QUERY FINDINGS CODE "DIRTY_WORKTREE" SEVERITY "*" LIMIT 25 OFFSET 50')
    ) == Findings(code="DIRTY_WORKTREE", limit=25, offset=50)
    assert parse_dsl(
        fenced('COMMAND AUDIT ROOT "/home/tom/github" WORKERS 16 REGISTRIES true')
    ) == AuditFleet(Path("/home/tom/github"), workers=16, check_registries=True)


def test_dsl_and_api_root_are_fail_closed(tmp_path: Path) -> None:
    message = parse_dsl(fenced('COMMAND AUDIT ROOT "/etc" WORKERS 1 REGISTRIES false'))
    with pytest.raises(DslError, match="escapes") as failure:
        restrict_audit_root(message, tmp_path)
    assert failure.value.code == "DIAGIT-ROOT-ESCAPE"


@pytest.mark.parametrize(
    "source",
    [
        "QUERY SUMMARY",
        fenced("query summary"),
        fenced('QUERY FINDINGS CODE "*" SEVERITY "*" LIMIT 1001 OFFSET 0'),
        fenced('QUERY REPOSITORY ID "not-a-repository"'),
    ],
)
def test_dsl_rejects_ungrammatical_requests(source: str) -> None:
    with pytest.raises(DslError):
        parse_dsl(source)


def test_packaged_grammar_declares_every_supported_request() -> None:
    grammar = grammar_text()
    assert 'root ::= "```diagitdsl"' in grammar
    assert "COMMAND AUDIT" in grammar
    assert "QUERY FINDINGS" in grammar
    assert "QUERY REPOSITORY" in grammar
