"""Pure domain rules for repository observations and findings."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any

from diagit.diagnostics import diagnostic
from diagit.v1 import audit_pb2


def finding(
    code: str,
    severity: Any | None = None,
    message: str | None = None,
    evidence: Mapping[str, str] | None = None,
) -> audit_pb2.Finding:
    """Create a finding with a stable, repository-independent fingerprint."""
    definition = diagnostic(code)
    if severity is not None and severity != definition.severity:
        raise ValueError(f"severity for {code} differs from the diagnostic registry")
    if message is not None and message != definition.message:
        raise ValueError(f"message for {code} differs from the diagnostic registry")
    normalized = dict(sorted((evidence or {}).items()))
    material = "\0".join(
        (definition.diagnostic_id, definition.message, *(f"{key}={value}" for key, value in normalized.items()))
    )
    return audit_pb2.Finding(
        code=code,
        severity=definition.severity,
        message=definition.message,
        fingerprint=hashlib.sha256(material.encode()).hexdigest(),
        evidence=normalized,
        diagnostic_id=definition.diagnostic_id,
        category=definition.category,
        error_class=definition.error_class,
        retryable=definition.retryable,
    )


def derive_findings(snapshot: audit_pb2.RepositorySnapshot) -> list[audit_pb2.Finding]:
    """Derive deterministic findings from a repository snapshot."""
    findings: list[audit_pb2.Finding] = []
    if not snapshot.head_sha:
        findings.append(
            finding("EMPTY_REPOSITORY", audit_pb2.SEVERITY_INFO, "Repository has no commits yet.")
        )
    if snapshot.branch == "HEAD":
        findings.append(finding("DETACHED_HEAD", audit_pb2.SEVERITY_ERROR, "Repository has a detached HEAD."))
    if snapshot.dirty:
        findings.append(
            finding(
                "DIRTY_WORKTREE",
                audit_pb2.SEVERITY_WARNING,
                "Repository contains uncommitted changes.",
                {"changed": str(snapshot.changed_files), "untracked": str(snapshot.untracked_files)},
            )
        )
    if not snapshot.remote_url:
        findings.append(finding("NO_ORIGIN", audit_pb2.SEVERITY_WARNING, "Repository has no origin remote."))
    if snapshot.remote_url and not snapshot.upstream:
        findings.append(finding("NO_UPSTREAM", audit_pb2.SEVERITY_INFO, "Current branch has no upstream."))
    if snapshot.ahead > 0:
        findings.append(
            finding(
                "AHEAD_OF_UPSTREAM",
                audit_pb2.SEVERITY_WARNING,
                "Local branch contains commits absent from its locally known upstream.",
                {"ahead": str(snapshot.ahead)},
            )
        )
    if snapshot.behind > 0:
        findings.append(
            finding(
                "BEHIND_UPSTREAM",
                audit_pb2.SEVERITY_WARNING,
                "Local branch lacks commits present in its locally known upstream.",
                {"behind": str(snapshot.behind)},
            )
        )
    if not snapshot.has_readme:
        findings.append(finding("NO_README", audit_pb2.SEVERITY_WARNING, "Repository has no root README."))
    if not snapshot.has_license:
        findings.append(
            finding("NO_LICENSE", audit_pb2.SEVERITY_INFO, "Repository has no root license file.")
        )
    if snapshot.workflow_count == 0 and not snapshot.has_local_verify:
        findings.append(
            finding(
                "NO_CI_OR_LOCAL_VERIFY",
                audit_pb2.SEVERITY_WARNING,
                "Repository declares neither a GitHub workflow nor a local verification entry point.",
            )
        )
    return findings
