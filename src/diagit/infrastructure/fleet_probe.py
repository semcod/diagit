"""Cross-repository diagnostics for a locally observed Git fleet."""

from __future__ import annotations

import json
import os
import re
import stat
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from diagit.domain import finding
from diagit.v1 import audit_pb2

ORG_ALIASES_FILENAME = ".diagit-aliases.json"
ORG_ALIASES_SCHEMA = "diagit.organization-aliases/v1"
_MAX_ALIAS_FILE_BYTES = 65_536
_ORG_TOKEN = re.compile(r"^[A-Za-z0-9_.-]+$")
_SCP_REMOTE = re.compile(
    r"^(?:[^/@\s]+@)?(?P<host>\[[^\]]+\]|[^:/\s]+):(?P<path>[^?#]+)$"
)


class OrganizationAliasError(ValueError):
    """Invalid organization directory alias specification or workspace config."""


@dataclass(frozen=True)
class RemoteRepositoryIdentity:
    """Provider-independent identity extracted from a Git remote URL."""

    canonical_remote: str
    repository_id: str


def _validate_org_token(value: object, label: str) -> str:
    if not isinstance(value, str):
        raise OrganizationAliasError(f"invalid org_alias {label}: must be a string")
    cleaned = value.strip()
    if (
        not cleaned
        or len(cleaned) > 100
        or cleaned in {".", ".."}
        or _ORG_TOKEN.fullmatch(cleaned) is None
    ):
        raise OrganizationAliasError(f"invalid org_alias {label}: {value!r}")
    return cleaned.casefold()


def parse_org_aliases(entries: Sequence[str]) -> dict[str, tuple[str, ...]]:
    """Parse repeatable ``DIR=OWNER[,OWNER...]`` CLI organization alias specs."""
    mapping: dict[str, set[str]] = defaultdict(set)
    for raw in entries:
        if not isinstance(raw, str) or "=" not in raw:
            raise OrganizationAliasError(f"invalid org_alias (expected DIR=OWNER): {raw!r}")
        raw_local, raw_targets = raw.split("=", 1)
        local_key = _validate_org_token(raw_local, "local organization directory")
        parts = [part.strip() for part in raw_targets.split(",")]
        if not parts or any(not part for part in parts):
            raise OrganizationAliasError(f"invalid org_alias remote owner list: {raw!r}")
        for part in parts:
            mapping[local_key].add(_validate_org_token(part, "remote organization owner"))
    return {key: tuple(sorted(values)) for key, values in sorted(mapping.items())}


def load_workspace_org_aliases(root: Path) -> dict[str, tuple[str, ...]]:
    """Read ``<root>/.diagit-aliases.json`` safely without following symlinks."""
    try:
        root_st = os.stat(root)
    except OSError:
        return {}
    if not stat.S_ISDIR(root_st.st_mode) or not os.access(root, os.R_OK | os.X_OK):
        return {}

    alias_path = root / ORG_ALIASES_FILENAME
    try:
        st = os.lstat(alias_path)
    except (FileNotFoundError, NotADirectoryError):
        return {}
    except OSError as exc:
        raise OrganizationAliasError(f"invalid org_alias config at {alias_path}: {exc}") from exc

    if stat.S_ISLNK(st.st_mode):
        raise OrganizationAliasError(f"invalid org_alias config: symlink is forbidden ({alias_path})")
    if not stat.S_ISREG(st.st_mode):
        raise OrganizationAliasError(f"invalid org_alias config: must be a regular file ({alias_path})")
    if st.st_size > _MAX_ALIAS_FILE_BYTES:
        raise OrganizationAliasError(
            f"invalid org_alias config: exceeds {_MAX_ALIAS_FILE_BYTES} bytes ({alias_path})"
        )

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(alias_path, flags)
    except OSError as exc:
        raise OrganizationAliasError(f"invalid org_alias config at {alias_path}: {exc}") from exc
    try:
        with os.fdopen(fd, "rb") as handle:
            raw_bytes = handle.read(_MAX_ALIAS_FILE_BYTES + 1)
    except OSError as exc:
        raise OrganizationAliasError(f"invalid org_alias config at {alias_path}: {exc}") from exc

    if len(raw_bytes) > _MAX_ALIAS_FILE_BYTES:
        raise OrganizationAliasError(
            f"invalid org_alias config: exceeds {_MAX_ALIAS_FILE_BYTES} bytes ({alias_path})"
        )
    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OrganizationAliasError(f"invalid org_alias config JSON at {alias_path}: {exc}") from exc

    if not isinstance(payload, dict):
        raise OrganizationAliasError("invalid org_alias config: root must be a JSON object")
    allowed_keys = {"schema", "organization_aliases"}
    if "organization_aliases" not in payload or set(payload) - allowed_keys:
        raise OrganizationAliasError(
            "invalid org_alias config: expected keys 'organization_aliases' (and optional 'schema')"
        )
    if "schema" in payload and payload["schema"] != ORG_ALIASES_SCHEMA:
        raise OrganizationAliasError(
            f"invalid org_alias config: unsupported schema {payload['schema']!r}"
        )
    raw_map = payload["organization_aliases"]
    if not isinstance(raw_map, dict):
        raise OrganizationAliasError("invalid org_alias config: 'organization_aliases' must be an object")

    mapping: dict[str, set[str]] = defaultdict(set)
    for raw_local, raw_targets in raw_map.items():
        local_key = _validate_org_token(raw_local, "local organization directory")
        if isinstance(raw_targets, str):
            target_items: Sequence[object] = (raw_targets,)
        elif isinstance(raw_targets, list) and raw_targets:
            target_items = raw_targets
        else:
            raise OrganizationAliasError(
                f"invalid org_alias config targets for {raw_local!r}: expected string or non-empty list"
            )
        for item in target_items:
            mapping[local_key].add(_validate_org_token(item, "remote organization owner"))

    return {key: tuple(sorted(values)) for key, values in sorted(mapping.items())}


def resolve_organization_aliases(
    root: Path, cli_aliases: Sequence[str] = ()
) -> dict[str, tuple[str, ...]]:
    """Merge workspace ``.diagit-aliases.json`` and CLI ``--org-alias`` declarations."""
    merged: dict[str, set[str]] = defaultdict(set)
    for key, values in load_workspace_org_aliases(root).items():
        merged[key].update(values)
    for key, values in parse_org_aliases(cli_aliases).items():
        merged[key].update(values)
    return {key: tuple(sorted(values)) for key, values in sorted(merged.items())}


def _remote_path_matches(
    local_repository_id: str,
    remote_repository_id: str,
    normalized_aliases: Mapping[str, Collection[str]],
) -> bool:
    if local_repository_id.casefold() == remote_repository_id.casefold():
        return True
    if "/" not in local_repository_id or "/" not in remote_repository_id:
        return False
    local_owner, local_repo = local_repository_id.split("/", 1)
    remote_owner, remote_repo = remote_repository_id.split("/", 1)
    if local_repo.casefold() != remote_repo.casefold():
        return False
    allowed_owners = normalized_aliases.get(local_owner.casefold(), ())
    return remote_owner.casefold() in allowed_owners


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
    organization_aliases: Mapping[str, Collection[str]] | None = None,
) -> None:
    """Attach path/remote and duplicate-checkout findings to fleet snapshots.

    ``checkout_metadata`` maps an absolute checkout path to its common Git
    directory and a flag identifying linked worktrees. Linked worktrees are
    collapsed into their owning repository so intentional worktree layouts do
    not become duplicate or path-mismatch findings.

    ``organization_aliases`` maps a local organization directory name to one or
    more explicitly allowed remote organization owners (for example
    ``paxlet-com -> ("heyasa", "paxlet-com")``). Repository names must still
    match, and independent duplicate checkouts remain reported.
    """
    normalized_aliases: dict[str, set[str]] = defaultdict(set)
    if organization_aliases:
        for local_org, remote_orgs in organization_aliases.items():
            key = local_org.casefold()
            for remote_org in remote_orgs:
                normalized_aliases[key].add(remote_org.casefold())

    by_remote: dict[str, list[audit_pb2.RepositorySnapshot]] = defaultdict(list)

    for snapshot in snapshots:
        identity = remote_repository_identity(snapshot.remote_url)
        if identity is None or not snapshot.path:
            continue
        by_remote[identity.canonical_remote].append(snapshot)
        _, linked_worktree = checkout_metadata.get(snapshot.path, ("", False))
        if not linked_worktree and not _remote_path_matches(
            snapshot.repository_id, identity.repository_id, normalized_aliases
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
