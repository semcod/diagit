"""Regression evidence for repository-root audit admission and read-only coverage."""

from __future__ import annotations

import os
from pathlib import Path

from diagit.application.service import AuditService
from diagit.messages import AuditFleet


def test_read_only_audit_preserves_git_index(fleet: Path, tmp_path: Path) -> None:
    repository = fleet / "example" / "demo"
    tracked = repository / "README.md"
    # A clean file with stale stat data forces status to refresh the index
    # unless every downstream Git probe disables optional writes.
    original = tracked.stat()
    os.utime(tracked, ns=(original.st_atime_ns, original.st_mtime_ns + 2_000_000_000))
    index = repository / ".git" / "index"
    before = index.read_bytes()
    service = AuditService(tmp_path / "state")
    try:
        result = service.execute(AuditFleet(fleet, layout="fleet", workers=1))
        assert result["status"] == "complete"
        assert index.read_bytes() == before
    finally:
        service.close()
