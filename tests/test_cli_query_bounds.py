"""Out-of-range query paging is a usage error, not a traceback (ticket-082)."""

from __future__ import annotations

from pathlib import Path

import pytest

from diagit.cli import main


@pytest.mark.parametrize(
    "argv",
    [
        ["query", "findings", "--limit", "5000"],
        ["query", "findings", "--limit", "0"],
        ["query", "findings", "--offset", "-1"],
        ["query", "worktrees", "--limit", "1001"],
        ["remote", "findings", "--organization", "semcod", "--limit", "5000"],
    ],
)
def test_out_of_range_paging_exits_with_usage_error(
    argv: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--state-dir", str(tmp_path), *argv])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "Traceback" not in err
    assert "--limit" in err or "--offset" in err


def test_in_range_limit_still_queries(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["--state-dir", str(tmp_path), "query", "findings", "--limit", "1000"])
    assert code in {0, 4}
    assert "Traceback" not in capsys.readouterr().err
