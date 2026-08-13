"""GitHub observation and narrowly allowlisted control operations via gh."""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Protocol
from urllib.parse import quote

from diagit.domain import finding
from diagit.v1 import audit_pb2

_OWNER = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]{1,100}")

_ORGANIZATION_QUERY = """
query($organization: String!) {
  organization(login: $organization) {
    repositories(first: 100, orderBy: {field: NAME, direction: ASC}) {
      totalCount
      pageInfo { hasNextPage }
      nodes {
        name isArchived
        defaultBranchRef { name }
        refs(refPrefix: "refs/heads/", first: 100) {
          totalCount pageInfo { hasNextPage endCursor }
          nodes { name target { oid } }
        }
        pullRequests(states: OPEN, first: 100, orderBy: {field: CREATED_AT, direction: ASC}) {
          totalCount pageInfo { hasNextPage endCursor }
          nodes {
            number title isDraft url headRefName baseRefName headRefOid
            mergeable mergeStateStatus reviewDecision createdAt updatedAt
          }
        }
      }
    }
  }
}
"""

_REPOSITORY_REFS_PAGE_QUERY = """
query($owner: String!, $repository: String!, $after: String!) {
  repository(owner: $owner, name: $repository) {
    refs(refPrefix: "refs/heads/", first: 100, after: $after) {
      pageInfo { hasNextPage endCursor }
      nodes { name target { oid } }
    }
  }
}
"""

_REPOSITORY_PULLS_PAGE_QUERY = """
query($owner: String!, $repository: String!, $after: String!) {
  repository(owner: $owner, name: $repository) {
    pullRequests(states: OPEN, first: 100, after: $after, orderBy: {field: CREATED_AT, direction: ASC})
    {
      pageInfo { hasNextPage endCursor }
      nodes {
        number title isDraft url headRefName baseRefName headRefOid
        mergeable mergeStateStatus reviewDecision createdAt updatedAt
      }
    }
  }
}
"""

_REPOSITORY_PULL_DETAILS_QUERY = """
query($owner: String!, $repository: String!, $after: String) {
  repository(owner: $owner, name: $repository) {
    pullRequests(states: OPEN, first: 20, after: $after, orderBy: {field: CREATED_AT, direction: ASC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number
        commits(last: 1) { nodes { commit { statusCheckRollup { state } } } }
      }
    }
  }
}
"""


class GitHubError(RuntimeError):
    pass


class GitHubProvider(Protocol):
    def audit_organization(self, organization: str) -> list[audit_pb2.RemoteRepositorySnapshot]: ...

    def close_pull_request(self, repository_id: str, number: int, expected_head: str) -> str: ...

    def delete_branch(self, repository_id: str, branch: str, expected_head: str) -> str: ...

    def rename_branch_to_main(
        self, repository_id: str, branch: str, expected_head: str
    ) -> str: ...

    def archive_branch(
        self, repository_id: str, branch: str, expected_head: str, tag: str
    ) -> str: ...

    def restore_branch(
        self, repository_id: str, branch: str, expected_head: str, tag: str
    ) -> str: ...


def _identity(full_name: str) -> tuple[str, str]:
    try:
        owner, repository = full_name.split("/", 1)
    except ValueError as exc:
        raise GitHubError(f"invalid repository identity: {full_name}") from exc
    if not _OWNER.fullmatch(owner) or not _REPOSITORY.fullmatch(repository):
        raise GitHubError(f"invalid repository identity: {full_name}")
    return owner, repository


def _validate_ref_name(value: str, *, kind: str) -> None:
    forbidden = ("..", "//", "@{", "\\", "~", "^", ":", "?", "*", "[")
    if (
        not value
        or value.startswith(("-", "/", "."))
        or value.endswith(("/", ".", ".lock"))
        or any(token in value for token in forbidden)
        or any(ord(character) < 32 or ord(character) == 127 for character in value)
    ):
        raise GitHubError(f"invalid {kind} ref: {value!r}")


def _pull_check_state(row: dict[str, object]) -> str:
    commits = row.get("commits")
    commit_nodes = commits.get("nodes", []) if isinstance(commits, dict) else []
    latest = commit_nodes[-1] if isinstance(commit_nodes, list) and commit_nodes else None
    commit = latest.get("commit") if isinstance(latest, dict) else None
    rollup = commit.get("statusCheckRollup") if isinstance(commit, dict) else None
    return str(rollup.get("state", "")) if isinstance(rollup, dict) else ""


class GitHubCliProvider:
    """Use authenticated gh without exposing its token in arguments or logs."""

    def __init__(
        self,
        executable: str = "gh",
        credential_provider: Callable[[], str] | None = None,
        credential_ttl_seconds: int = 20,
    ) -> None:
        self.executable = executable
        self.credential_provider = credential_provider
        self.credential_ttl_seconds = credential_ttl_seconds
        self._credential = ""
        self._credential_expires_at = 0.0

    def _environment(self) -> dict[str, str]:
        environment = dict(os.environ)
        if self.credential_provider is None:
            return environment
        now = time.monotonic()
        if now >= self._credential_expires_at:
            credential = self.credential_provider()
            if not credential:
                raise GitHubError("github_vault_lease_empty")
            self._credential = credential
            self._credential_expires_at = now + self.credential_ttl_seconds
        environment["GH_TOKEN"] = self._credential
        return environment

    def _run(self, args: Sequence[str], *, allow_failure: bool = False) -> str:
        result = subprocess.run(
            (self.executable, *args),
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
            env=self._environment(),
        )
        if result.returncode and not allow_failure:
            raise GitHubError((result.stderr.strip() or f"gh exited {result.returncode}")[:1000])
        return result.stdout if result.returncode == 0 else ""

    def _remaining_connection_nodes(
        self,
        *,
        owner: str,
        repository: str,
        connection: str,
        page_info: dict[str, object],
    ) -> list[dict[str, object]]:
        nodes: list[dict[str, object]] = []
        query = (
            _REPOSITORY_REFS_PAGE_QUERY
            if connection == "refs"
            else _REPOSITORY_PULLS_PAGE_QUERY
        )
        while page_info.get("hasNextPage"):
            cursor = page_info.get("endCursor")
            if not isinstance(cursor, str) or not cursor:
                raise GitHubError(f"missing pagination cursor for {owner}/{repository}:{connection}")
            payload = json.loads(
                self._run(
                    (
                        "api",
                        "graphql",
                        "-f",
                        f"query={query}",
                        "-F",
                        f"owner={owner}",
                        "-F",
                        f"repository={repository}",
                        "-F",
                        f"after={cursor}",
                    )
                )
            )
            repository_data = payload.get("data", {}).get("repository")
            page = repository_data.get(connection) if isinstance(repository_data, dict) else None
            if not isinstance(page, dict):
                raise GitHubError(f"pagination failed for {owner}/{repository}:{connection}")
            nodes.extend(node for node in page.get("nodes", []) if isinstance(node, dict))
            page_info = page.get("pageInfo") or {}
        return nodes

    def _pull_check_states(self, *, owner: str, repository: str) -> dict[int, str]:
        states: dict[int, str] = {}
        cursor: str | None = None
        while True:
            args: list[str] = [
                "api",
                "graphql",
                "-f",
                f"query={_REPOSITORY_PULL_DETAILS_QUERY}",
                "-F",
                f"owner={owner}",
                "-F",
                f"repository={repository}",
            ]
            if cursor is not None:
                args.extend(("-F", f"after={cursor}"))
            payload = json.loads(self._run(tuple(args)))
            repository_data = payload.get("data", {}).get("repository")
            page = repository_data.get("pullRequests") if isinstance(repository_data, dict) else None
            if not isinstance(page, dict):
                raise GitHubError(f"pull request detail pagination failed for {owner}/{repository}")
            for row in page.get("nodes", []):
                if isinstance(row, dict):
                    states[int(row["number"])] = _pull_check_state(row)
            page_info = page.get("pageInfo") or {}
            if not page_info.get("hasNextPage"):
                return states
            next_cursor = page_info.get("endCursor")
            if not isinstance(next_cursor, str) or not next_cursor:
                raise GitHubError(f"missing pull request detail cursor for {owner}/{repository}")
            cursor = next_cursor

    def audit_organization(self, organization: str) -> list[audit_pb2.RemoteRepositorySnapshot]:
        if not _OWNER.fullmatch(organization):
            raise GitHubError(f"invalid organization: {organization}")
        payload = json.loads(
            self._run(
                ("api", "graphql", "-f", f"query={_ORGANIZATION_QUERY}", "-F", f"organization={organization}")
            )
        )
        repositories = payload.get("data", {}).get("organization", {}).get("repositories")
        if not isinstance(repositories, dict):
            raise GitHubError(f"organization is unavailable: {organization}")
        if repositories.get("pageInfo", {}).get("hasNextPage"):
            raise GitHubError("organization exceeds the bounded 100-repository audit window")
        snapshots: list[audit_pb2.RemoteRepositorySnapshot] = []
        for row in repositories.get("nodes", []):
            refs = row.get("refs") or {}
            pulls = row.get("pullRequests") or {}
            owner, repository = organization, row["name"]
            branch_rows = list(refs.get("nodes", []))
            branch_rows.extend(
                self._remaining_connection_nodes(
                    owner=owner,
                    repository=repository,
                    connection="refs",
                    page_info=refs.get("pageInfo") or {},
                )
            )
            pull_rows = list(pulls.get("nodes", []))
            pull_rows.extend(
                self._remaining_connection_nodes(
                    owner=owner,
                    repository=repository,
                    connection="pullRequests",
                    page_info=pulls.get("pageInfo") or {},
                )
            )
            pull_check_states = (
                self._pull_check_states(owner=owner, repository=repository) if pull_rows else {}
            )
            snapshot = audit_pb2.RemoteRepositorySnapshot(
                repository_id=f"{organization}/{row['name']}",
                default_branch=(row.get("defaultBranchRef") or {}).get("name", ""),
                archived=bool(row.get("isArchived")),
                branches=[
                    audit_pb2.BranchSnapshot(
                        name=branch["name"], head_sha=(branch.get("target") or {}).get("oid", "")
                    )
                    for branch in branch_rows
                ],
                open_pull_requests=[
                    audit_pb2.PullRequestSnapshot(
                        number=pull["number"],
                        title=pull.get("title", ""),
                        head_branch=pull.get("headRefName", ""),
                        head_sha=pull.get("headRefOid", ""),
                        base_branch=pull.get("baseRefName", ""),
                        draft=bool(pull.get("isDraft")),
                        url=pull.get("url", ""),
                        mergeable=pull.get("mergeable", ""),
                        merge_state_status=pull.get("mergeStateStatus", ""),
                        check_state=pull_check_states.get(int(pull["number"]), ""),
                        created_at=pull.get("createdAt", ""),
                        updated_at=pull.get("updatedAt", ""),
                        review_decision=pull.get("reviewDecision") or "",
                    )
                    for pull in pull_rows
                ],
            )
            for branch in snapshot.branches:
                if branch.name == "main" or snapshot.default_branch != "main":
                    branch.merged_into_main = branch.name == "main"
                    continue
                owner, repository = _identity(snapshot.repository_id)
                comparison_raw = self._run(
                    (
                        "api",
                        f"repos/{owner}/{repository}/compare/main...{quote(branch.name, safe='')}",
                    ),
                    allow_failure=True,
                )
                if not comparison_raw:
                    # GitHub returns 404 for valid branches with disconnected history.
                    # Conservatively classify them as unmerged instead of aborting the fleet audit.
                    branch.ahead_of_main = 1
                    branch.behind_main = 0
                    branch.merged_into_main = False
                    continue
                comparison = json.loads(comparison_raw)
                branch.ahead_of_main = int(comparison.get("ahead_by", 0))
                branch.behind_main = int(comparison.get("behind_by", 0))
                branch.merged_into_main = branch.ahead_of_main == 0
            snapshot.findings.extend(remote_findings(snapshot))
            snapshots.append(snapshot)
        return snapshots

    def close_pull_request(self, repository_id: str, number: int, expected_head: str) -> str:
        owner, repository = _identity(repository_id)
        current = json.loads(self._run(("api", f"repos/{owner}/{repository}/pulls/{number}")))
        if current.get("state") == "closed":
            return "already_closed"
        if current.get("head", {}).get("sha") != expected_head:
            raise GitHubError(f"pull request head changed: {repository_id}#{number}")
        self._run(("api", f"repos/{owner}/{repository}/pulls/{number}", "-X", "PATCH", "-f", "state=closed"))
        for attempt in range(4):
            verified = json.loads(self._run(("api", f"repos/{owner}/{repository}/pulls/{number}")))
            if verified.get("state") == "closed":
                break
            if attempt < 3:
                time.sleep(0.25)
        else:
            raise GitHubError(f"pull request read-back failed: {repository_id}#{number}")
        return "closed"

    def delete_branch(self, repository_id: str, branch: str, expected_head: str) -> str:
        owner, repository = _identity(repository_id)
        if branch == "main" or not branch or branch.startswith("-"):
            raise GitHubError(f"protected branch cannot be deleted: {branch}")
        encoded = quote(branch, safe="")
        endpoint = f"repos/{owner}/{repository}/git/ref/heads/{encoded}"
        current_raw = self._run(("api", endpoint), allow_failure=True)
        if not current_raw:
            return "already_absent"
        current = json.loads(current_raw)
        if current.get("object", {}).get("sha") != expected_head:
            raise GitHubError(f"branch head changed: {repository_id}:{branch}")
        self._run(("api", f"repos/{owner}/{repository}/git/refs/heads/{encoded}", "-X", "DELETE"))
        for attempt in range(4):
            if not self._run(("api", endpoint), allow_failure=True):
                break
            if attempt < 3:
                time.sleep(0.25)
        else:
            raise GitHubError(f"branch read-back failed: {repository_id}:{branch}")
        return "deleted"

    def rename_branch_to_main(
        self, repository_id: str, branch: str, expected_head: str
    ) -> str:
        owner, repository = _identity(repository_id)
        _validate_ref_name(branch, kind="branch")
        if branch == "main":
            return "already_main"
        metadata = json.loads(self._run(("api", f"repos/{owner}/{repository}")))
        if metadata.get("default_branch") == "main":
            current = json.loads(self._run(("api", f"repos/{owner}/{repository}/git/ref/heads/main")))
            if current.get("object", {}).get("sha") == expected_head:
                return "already_main"
            raise GitHubError(f"main already exists with a different head: {repository_id}")
        if metadata.get("default_branch") != branch:
            raise GitHubError(f"default branch changed: {repository_id}")
        encoded = quote(branch, safe="")
        current = json.loads(
            self._run(("api", f"repos/{owner}/{repository}/git/ref/heads/{encoded}"))
        )
        if current.get("object", {}).get("sha") != expected_head:
            raise GitHubError(f"branch head changed: {repository_id}:{branch}")
        self._run(
            (
                "api",
                f"repos/{owner}/{repository}/branches/{encoded}/rename",
                "-X",
                "POST",
                "-f",
                "new_name=main",
            )
        )
        for attempt in range(8):
            metadata = json.loads(self._run(("api", f"repos/{owner}/{repository}")))
            main_raw = self._run(
                ("api", f"repos/{owner}/{repository}/git/ref/heads/main"), allow_failure=True
            )
            if metadata.get("default_branch") == "main" and main_raw:
                if json.loads(main_raw).get("object", {}).get("sha") != expected_head:
                    raise GitHubError(f"renamed main has a different head: {repository_id}")
                return "renamed"
            if attempt < 7:
                time.sleep(0.25)
        raise GitHubError(f"branch rename read-back failed: {repository_id}:{branch}")

    def _exact_tag_sha(self, repository_id: str, tag: str) -> str:
        owner, repository = _identity(repository_id)
        encoded = quote(tag, safe="")
        raw = self._run(
            ("api", f"repos/{owner}/{repository}/git/ref/tags/{encoded}"), allow_failure=True
        )
        if not raw:
            return ""
        payload = json.loads(raw)
        rows = payload if isinstance(payload, list) else [payload]
        expected_ref = f"refs/tags/{tag}"
        match = next((row for row in rows if row.get("ref") == expected_ref), None)
        return str((match or {}).get("object", {}).get("sha", ""))

    def archive_branch(
        self, repository_id: str, branch: str, expected_head: str, tag: str
    ) -> str:
        owner, repository = _identity(repository_id)
        _validate_ref_name(branch, kind="branch")
        _validate_ref_name(tag, kind="tag")
        encoded = quote(branch, safe="")
        current_raw = self._run(
            ("api", f"repos/{owner}/{repository}/git/ref/heads/{encoded}"),
            allow_failure=True,
        )
        existing = self._exact_tag_sha(repository_id, tag)
        if not current_raw:
            if existing == expected_head:
                return "already_archived"
            raise GitHubError(f"branch is absent without the expected archive: {repository_id}:{branch}")
        current = json.loads(current_raw)
        if current.get("object", {}).get("sha") != expected_head:
            raise GitHubError(f"branch head changed: {repository_id}:{branch}")
        if existing and existing != expected_head:
            raise GitHubError(f"archive tag conflicts: {repository_id}:{tag}")
        if not existing:
            self._run(
                (
                    "api",
                    f"repos/{owner}/{repository}/git/refs",
                    "-X",
                    "POST",
                    "-f",
                    f"ref=refs/tags/{tag}",
                    "-f",
                    f"sha={expected_head}",
                )
            )
        for attempt in range(8):
            archived = self._exact_tag_sha(repository_id, tag)
            if archived == expected_head:
                return "already_archived" if existing else "archived"
            if attempt < 7:
                time.sleep(0.25)
        raise GitHubError(f"archive tag read-back failed: {repository_id}:{tag}")

    def restore_branch(
        self, repository_id: str, branch: str, expected_head: str, tag: str
    ) -> str:
        owner, repository = _identity(repository_id)
        _validate_ref_name(branch, kind="branch")
        _validate_ref_name(tag, kind="tag")
        if branch == "main":
            raise GitHubError("restore cannot replace main")
        if self._exact_tag_sha(repository_id, tag) != expected_head:
            raise GitHubError(f"archive tag head differs: {repository_id}:{tag}")
        encoded = quote(branch, safe="")
        existing_raw = self._run(
            ("api", f"repos/{owner}/{repository}/git/ref/heads/{encoded}"), allow_failure=True
        )
        if existing_raw:
            if json.loads(existing_raw).get("object", {}).get("sha") == expected_head:
                return "already_restored"
            raise GitHubError(f"restore branch already exists: {repository_id}:{branch}")
        self._run(
            (
                "api",
                f"repos/{owner}/{repository}/git/refs",
                "-X",
                "POST",
                "-f",
                f"ref=refs/heads/{branch}",
                "-f",
                f"sha={expected_head}",
            )
        )
        for attempt in range(4):
            restored_raw = self._run(
                ("api", f"repos/{owner}/{repository}/git/ref/heads/{encoded}"),
                allow_failure=True,
            )
            if restored_raw and json.loads(restored_raw).get("object", {}).get("sha") == expected_head:
                return "restored"
            if attempt < 3:
                time.sleep(0.25)
        raise GitHubError(f"restore read-back failed: {repository_id}:{branch}")


def remote_findings(
    snapshot: audit_pb2.RemoteRepositorySnapshot, *, now: datetime | None = None
) -> list[audit_pb2.Finding]:
    findings: list[audit_pb2.Finding] = []
    if snapshot.default_branch != "main":
        findings.append(
            finding(
                "DEFAULT_BRANCH_NOT_MAIN",
                audit_pb2.SEVERITY_ERROR,
                "Remote repository default branch is not main.",
                {"default_branch": snapshot.default_branch},
            )
        )
    extra = sorted(branch.name for branch in snapshot.branches if branch.name != "main")
    if extra:
        findings.append(
            finding(
                "EXTRA_REMOTE_BRANCHES",
                audit_pb2.SEVERITY_WARNING,
                "Remote repository contains branches other than main.",
                {"count": str(len(extra)), "branches": json.dumps(extra, separators=(",", ":"))},
            )
        )
    for branch in snapshot.branches:
        if branch.name != "main" and not branch.merged_into_main:
            findings.append(
                finding(
                    "UNMERGED_REMOTE_BRANCH",
                    audit_pb2.SEVERITY_ERROR,
                    "Remote branch contains commits absent from main and requires Repair/Validator review.",
                    {
                        "branch": branch.name,
                        "head_sha": branch.head_sha,
                        "ahead_of_main": str(branch.ahead_of_main),
                    },
                )
            )
    for pull in snapshot.open_pull_requests:
        evidence = {
            "number": str(pull.number),
            "head_sha": pull.head_sha,
            "draft": str(pull.draft).lower(),
            "mergeable": pull.mergeable,
            "merge_state_status": pull.merge_state_status,
            "check_state": pull.check_state or "MISSING",
            "review_decision": pull.review_decision or "NONE",
        }
        findings.append(
            finding(
                "OPEN_PULL_REQUEST",
                evidence=evidence,
            )
        )
        if pull.check_state in {"ERROR", "FAILURE"}:
            findings.append(finding("PR_CHECKS_FAILED", evidence=evidence))
        elif pull.check_state in {"EXPECTED", "PENDING"}:
            findings.append(finding("PR_CHECKS_PENDING", evidence=evidence))
        elif not pull.check_state:
            findings.append(finding("PR_CHECKS_MISSING", evidence=evidence))
        if pull.review_decision == "CHANGES_REQUESTED":
            findings.append(finding("PR_CHANGES_REQUESTED", evidence=evidence))
        elif pull.review_decision == "REVIEW_REQUIRED":
            findings.append(finding("PR_REVIEW_REQUIRED", evidence=evidence))
        if pull.mergeable == "CONFLICTING" or pull.merge_state_status == "DIRTY":
            findings.append(finding("PR_MERGE_CONFLICT", evidence=evidence))
        elif pull.mergeable in {"", "UNKNOWN"}:
            findings.append(finding("PR_MERGEABILITY_UNKNOWN", evidence=evidence))
        if (
            not pull.draft
            and pull.check_state == "SUCCESS"
            and pull.mergeable == "MERGEABLE"
            and pull.merge_state_status == "CLEAN"
            and pull.review_decision in {"", "APPROVED"}
        ):
            findings.append(finding("PR_GREEN_MERGEABLE", evidence=evidence))
        if pull.draft and pull.updated_at:
            observed_at = now or datetime.now(UTC)
            try:
                updated_at = datetime.fromisoformat(pull.updated_at)
            except ValueError:
                updated_at = observed_at
            if observed_at - updated_at >= timedelta(days=30):
                findings.append(finding("PR_DRAFT_STALE", evidence=evidence | {"updated_at": pull.updated_at}))
    return findings
