"""Cross-repository diagnostics for a locally observed Git fleet."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from diagit.domain import finding
from diagit.v1 import audit_pb2

_SCP_REMOTE = re.compile(
    r"^(?:[^/@\s]+@)?(?P<host>\[[^\]]+\]|[^:/\s]+):(?P<path>[^?#]+)$"
)


@dataclass(frozen=True)
class RemoteRepositoryIdentity:
    """Provider-independent identity extracted from a Git remote URL."""

    canonical_remote: str
    repository_id: str


def remote_repository_identity(remote_url: str) -> RemoteRepositoryIdentity | None:
    """Normalize common URL and SCP-like Git remotes without contacting them."""
    value = remote_url.strip()
    if not value:
        return None

    host = ""
    remote_path = ""
    if "://" in value:
        parsed = urlsplit(value)
        if parsed.scheme.casefold() == "file" or not parsed.hostname:
            return None
        host = parsed.hostname.casefold().rstrip(".")
        try:
            port = parsed.port
        except ValueError:
            return None
        default_port = {"http": 80, "https": 443, "ssh": 22}.get(parsed.scheme.casefold())
        if port is not None and port != default_port:
            host = f"{host}:{port}"
        remote_path = parsed.path
    else:
        match = _SCP_REMOTE.fullmatch(value)
        if match is None:
            return None
        host = match.group("host").strip("[]").casefold().rstrip(".")
        remote_path = match.group("path")

    parts = [part for part in remote_path.strip("/").split("/") if part]
    if len(parts) < 2 or any(part in {".", ".."} for part in parts):
        return None
    owner, repository = parts[-2:]
    if repository.casefold().endswith(".git"):
        repository = repository[:-4]
    if not owner or not repository:
        return None
    repository_id = f"{owner}/{repository}"
    return RemoteRepositoryIdentity(
        canonical_remote=f"{host}/{repository_id.casefold()}",
        repository_id=repository_id,
    )


def apply_fleet_findings(
    snapshots: list[audit_pb2.RepositorySnapshot],
    checkout_metadata: Mapping[str, tuple[str, bool]],
) -> None:
    """Attach path/remote and duplicate-checkout findings to fleet snapshots.

    ``checkout_metadata`` maps an absolute checkout path to its common Git
    directory and a flag identifying linked worktrees. Linked worktrees are
    collapsed into their owning repository so intentional worktree layouts do
    not become duplicate or path-mismatch findings.
    """
    by_remote: dict[str, list[audit_pb2.RepositorySnapshot]] = defaultdict(list)

    for snapshot in snapshots:
        identity = remote_repository_identity(snapshot.remote_url)
        if identity is None or not snapshot.path:
            continue
        by_remote[identity.canonical_remote].append(snapshot)
        _, linked_worktree = checkout_metadata.get(snapshot.path, ("", False))
        if (
            not linked_worktree
            and snapshot.repository_id.casefold() != identity.repository_id.casefold()
        ):
            snapshot.findings.append(
                finding(
                    "REMOTE_PATH_MISMATCH",
                    evidence={
                        "local_repository": snapshot.repository_id,
                        "remote_repository": identity.repository_id,
                        "path": snapshot.path,
                    },
                )
            )

    for canonical_remote, members in sorted(by_remote.items()):
        independent: dict[str, audit_pb2.RepositorySnapshot] = {}
        for snapshot in sorted(members, key=lambda item: item.path):
            common_directory, linked_worktree = checkout_metadata.get(
                snapshot.path, ("", False)
            )
            checkout_key = common_directory or str(Path(snapshot.path).resolve())
            current = independent.get(checkout_key)
            if current is None or (
                checkout_metadata.get(current.path, ("", False))[1]
                and not linked_worktree
            ):
                independent[checkout_key] = snapshot
        representatives = sorted(independent.values(), key=lambda item: item.path)
        if len(representatives) < 2:
            continue
        evidence = {
            "canonical_remote": canonical_remote,
            "checkout_count": str(len(representatives)),
            "paths": "\n".join(snapshot.path for snapshot in representatives),
        }
        for snapshot in representatives:
            snapshot.findings.append(finding("DUPLICATE_REMOTE_CHECKOUT", evidence=evidence))
