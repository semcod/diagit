"""GitHub observation and narrowly allowlisted control operations via gh."""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from urllib.parse import quote

from diagit.domain import finding
from diagit.v1 import audit_pb2

_OWNER = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]{1,100}")
_SHA = re.compile(r"[0-9a-fA-F]{40,64}")
_PAGE_SIZE = 100
_MAX_CONNECTION_ITEMS = 10_000


class GitHubError(RuntimeError):
    pass


class GitHubProvider(Protocol):
    def audit_organization(self, organization: str) -> list[audit_pb2.RemoteRepositorySnapshot]: ...

    def audit_repositories(
        self, organization: str, repository_ids: Sequence[str]
    ) -> list[audit_pb2.RemoteRepositorySnapshot]: ...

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

    def count_commits(
        self,
        repository_id: str,
        actor: str,
        since: datetime,
        until: datetime,
    ) -> tuple[int, list[dict[str, Any]]]: ...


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


def _json_payload(raw: str, *, context: str) -> object:
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError) as exc:
        raise GitHubError(f"invalid GitHub REST response for {context}") from exc


def _json_object(raw: str, *, context: str) -> dict[str, object]:
    payload = _json_payload(raw, context=context)
    if not isinstance(payload, dict):
        raise GitHubError(f"unexpected GitHub REST object for {context}")
    return payload


def _json_rows(raw: str, *, context: str) -> list[dict[str, object]]:
    payload = _json_payload(raw, context=context)
    if not isinstance(payload, list) or any(not isinstance(row, dict) for row in payload):
        raise GitHubError(f"unexpected GitHub REST collection for {context}")
    return payload


def _mergeable(value: object) -> str:
    if value is True:
        return "MERGEABLE"
    if value is False:
        return "CONFLICTING"
    return "UNKNOWN"


def _branch_snapshot(row: dict[str, object], *, repository_id: str) -> audit_pb2.BranchSnapshot:
    name = row.get("name")
    commit = row.get("commit")
    head_sha = commit.get("sha") if isinstance(commit, dict) else None
    if not isinstance(name, str):
        raise GitHubError(f"branch name is unavailable: {repository_id}")
    _validate_ref_name(name, kind="branch")
    if not isinstance(head_sha, str) or not _SHA.fullmatch(head_sha):
        raise GitHubError(f"branch head is invalid: {repository_id}:{name}")
    return audit_pb2.BranchSnapshot(name=name, head_sha=head_sha)


def _review_decision(
    reviews: Sequence[dict[str, object]], *, requested_reviewers: object, requested_teams: object
) -> str:
    latest: dict[str, tuple[tuple[str, int, int], str]] = {}
    for position, review in enumerate(reviews):
        state = str(review.get("state") or "").upper()
        if state not in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}:
            continue
        user = review.get("user")
        reviewer = str(user.get("login") or user.get("id") or "") if isinstance(user, dict) else ""
        if not reviewer:
            raise GitHubError("pull request review is missing its reviewer identity")
        submitted_at = str(review.get("submitted_at") or "")
        review_id = review.get("id")
        rank = (submitted_at, review_id if isinstance(review_id, int) else -1, position)
        if reviewer not in latest or rank > latest[reviewer][0]:
            latest[reviewer] = (rank, state)
    decisions = {state for _, state in latest.values()}
    if "CHANGES_REQUESTED" in decisions:
        return "CHANGES_REQUESTED"
    if (
        isinstance(requested_reviewers, list)
        and requested_reviewers
        or isinstance(requested_teams, list)
        and requested_teams
    ):
        return "REVIEW_REQUIRED"
    if "APPROVED" in decisions:
        return "APPROVED"
    return ""


def _check_rollup_state(
    check_runs: Sequence[dict[str, object]], statuses: Sequence[dict[str, object]]
) -> str:
    observed: set[str] = set()
    failure_conclusions = {
        "action_required",
        "cancelled",
        "failure",
        "stale",
        "startup_failure",
        "timed_out",
    }
    success_conclusions = {"neutral", "skipped", "success"}
    for check in check_runs:
        status = str(check.get("status") or "").lower()
        conclusion = str(check.get("conclusion") or "").lower()
        if status != "completed":
            observed.add("PENDING")
        elif conclusion in failure_conclusions:
            observed.add("FAILURE")
        elif conclusion in success_conclusions:
            observed.add("SUCCESS")
        else:
            observed.add("ERROR")
    # This REST collection is newest-first. Only the latest state for a context
    # contributes to GitHub's combined status; retaining historical failures
    # would incorrectly mark a subsequently repaired commit as failed.
    seen_contexts: set[str] = set()
    for status_row in statuses:
        context = status_row.get("context")
        if not isinstance(context, str) or not context:
            raise GitHubError("GitHub commit status is missing its context")
        if context in seen_contexts:
            continue
        seen_contexts.add(context)
        state = str(status_row.get("state") or "").lower()
        if state == "failure":
            observed.add("FAILURE")
        elif state == "error":
            observed.add("ERROR")
        elif state == "pending":
            observed.add("PENDING")
        elif state == "success":
            observed.add("SUCCESS")
        else:
            raise GitHubError(f"unknown GitHub commit status state: {state or '<empty>'}")
    for state in ("FAILURE", "ERROR", "PENDING", "SUCCESS"):
        if state in observed:
            return state
    return ""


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

    @staticmethod
    def _page_endpoint(endpoint: str, *, page: int) -> str:
        separator = "&" if "?" in endpoint else "?"
        return f"{endpoint}{separator}per_page={_PAGE_SIZE}&page={page}"

    def _rest_array_page(
        self, endpoint: str, *, page: int, context: str
    ) -> list[dict[str, object]]:
        raw = self._run(("api", self._page_endpoint(endpoint, page=page)))
        return _json_rows(raw, context=context)

    def _rest_array(
        self,
        endpoint: str,
        *,
        context: str,
        max_items: int = _MAX_CONNECTION_ITEMS,
    ) -> list[dict[str, object]]:
        rows: list[dict[str, object]] = []
        page = 1
        while True:
            current = self._rest_array_page(endpoint, page=page, context=context)
            if len(rows) + len(current) > max_items:
                raise GitHubError(f"{context} exceeds the bounded {max_items}-item audit window")
            rows.extend(current)
            if len(current) < _PAGE_SIZE:
                return rows
            page += 1

    def _rest_object_items(
        self,
        endpoint: str,
        *,
        key: str,
        context: str,
        max_items: int = _MAX_CONNECTION_ITEMS,
    ) -> list[dict[str, object]]:
        rows: list[dict[str, object]] = []
        page = 1
        while True:
            raw = self._run(("api", self._page_endpoint(endpoint, page=page)))
            payload = _json_object(raw, context=context)
            current = payload.get(key)
            if not isinstance(current, list) or any(not isinstance(row, dict) for row in current):
                raise GitHubError(f"unexpected GitHub REST collection for {context}")
            if len(rows) + len(current) > max_items:
                raise GitHubError(f"{context} exceeds the bounded {max_items}-item audit window")
            rows.extend(current)
            if len(current) < _PAGE_SIZE:
                return rows
            page += 1

    def _pull_snapshot(
        self, *, owner: str, repository: str, number: int
    ) -> audit_pb2.PullRequestSnapshot | None:
        identity = f"{owner}/{repository}#{number}"
        detail = _json_object(
            self._run(("api", f"repos/{owner}/{repository}/pulls/{number}")), context=identity
        )
        if detail.get("number") != number:
            raise GitHubError(f"pull request identity changed: {identity}")
        if detail.get("state") != "open":
            return None
        head = detail.get("head")
        base = detail.get("base")
        if not isinstance(head, dict) or not isinstance(base, dict):
            raise GitHubError(f"pull request refs are unavailable: {identity}")
        head_sha = str(head.get("sha") or "")
        if not _SHA.fullmatch(head_sha):
            raise GitHubError(f"pull request head is invalid: {identity}")
        reviews = self._rest_array(
            f"repos/{owner}/{repository}/pulls/{number}/reviews",
            context=f"reviews for {identity}",
            max_items=_MAX_CONNECTION_ITEMS,
        )
        encoded_sha = quote(head_sha, safe="")
        check_runs = self._rest_object_items(
            f"repos/{owner}/{repository}/commits/{encoded_sha}/check-runs?filter=latest",
            key="check_runs",
            context=f"check runs for {identity}",
            max_items=_MAX_CONNECTION_ITEMS,
        )
        statuses = self._rest_array(
            f"repos/{owner}/{repository}/commits/{encoded_sha}/statuses",
            context=f"commit statuses for {identity}",
        )
        merge_state = detail.get("mergeable_state")
        return audit_pb2.PullRequestSnapshot(
            number=number,
            title=str(detail.get("title") or ""),
            head_branch=str(head.get("ref") or ""),
            head_sha=head_sha,
            base_branch=str(base.get("ref") or ""),
            draft=bool(detail.get("draft")),
            url=str(detail.get("html_url") or ""),
            mergeable=_mergeable(detail.get("mergeable")),
            merge_state_status=str(merge_state).upper() if isinstance(merge_state, str) else "",
            check_state=_check_rollup_state(check_runs, statuses),
            created_at=str(detail.get("created_at") or ""),
            updated_at=str(detail.get("updated_at") or ""),
            review_decision=_review_decision(
                reviews,
                requested_reviewers=detail.get("requested_reviewers"),
                requested_teams=detail.get("requested_teams"),
            ),
        )

    def _organization_repositories(self, organization: str) -> list[dict[str, object]]:
        if not _OWNER.fullmatch(organization):
            raise GitHubError(f"invalid organization: {organization}")
        repositories_endpoint = (
            f"orgs/{organization}/repos?type=all&sort=full_name&direction=asc"
        )
        repositories = self._rest_array_page(
            repositories_endpoint, page=1, context=f"repositories for {organization}"
        )
        if len(repositories) > _PAGE_SIZE or (
            len(repositories) == _PAGE_SIZE
            and self._rest_array_page(
                repositories_endpoint, page=2, context=f"repositories for {organization}"
            )
        ):
            raise GitHubError("organization exceeds the bounded 100-repository audit window")
        return repositories

    def _audit_repository_rows(
        self, organization: str, repositories: Sequence[dict[str, object]]
    ) -> list[audit_pb2.RemoteRepositorySnapshot]:
        snapshots: list[audit_pb2.RemoteRepositorySnapshot] = []
        for row in repositories:
            repository_name = row.get("name")
            if not isinstance(repository_name, str) or not _REPOSITORY.fullmatch(repository_name):
                raise GitHubError(f"invalid repository returned for organization: {organization}")
            owner, repository = organization, repository_name
            branch_rows = self._rest_array(
                f"repos/{owner}/{repository}/branches",
                context=f"branches for {owner}/{repository}",
            )
            pull_rows = self._rest_array(
                f"repos/{owner}/{repository}/pulls?state=open&sort=created&direction=asc",
                context=f"open pull requests for {owner}/{repository}",
            )
            pulls: list[audit_pb2.PullRequestSnapshot] = []
            for pull_row in pull_rows:
                number = pull_row.get("number")
                if not isinstance(number, int) or number < 1:
                    raise GitHubError(f"invalid pull request returned for {owner}/{repository}")
                pull = self._pull_snapshot(owner=owner, repository=repository, number=number)
                if pull is not None:
                    pulls.append(pull)
            snapshot = audit_pb2.RemoteRepositorySnapshot(
                repository_id=f"{organization}/{repository}",
                default_branch=str(row.get("default_branch") or ""),
                archived=bool(row.get("archived")),
                branches=[
                    _branch_snapshot(branch, repository_id=f"{organization}/{repository}")
                    for branch in branch_rows
                ],
                open_pull_requests=pulls,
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

    def audit_organization(self, organization: str) -> list[audit_pb2.RemoteRepositorySnapshot]:
        return self._audit_repository_rows(
            organization, self._organization_repositories(organization)
        )

    def audit_repositories(
        self, organization: str, repository_ids: Sequence[str]
    ) -> list[audit_pb2.RemoteRepositorySnapshot]:
        requested: set[str] = set()
        for repository_id in repository_ids:
            owner, repository = _identity(repository_id)
            if owner.lower() != organization.lower():
                raise GitHubError(
                    f"repository owner differs from audit organization: {repository_id}"
                )
            requested.add(repository)
        if len(requested) > _PAGE_SIZE:
            raise GitHubError("selected audit exceeds the bounded 100-repository window")
        repositories = self._organization_repositories(organization)
        selected = [row for row in repositories if row.get("name") in requested]
        return self._audit_repository_rows(organization, selected)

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

    def count_commits(
        self,
        repository_id: str,
        actor: str,
        since: datetime,
        until: datetime,
    ) -> tuple[int, list[dict[str, Any]]]:
        """Query commit count and return page evidence for author and time window."""
        owner, repository = _identity(repository_id)
        author_param = actor.replace("github:", "").strip()
        since_iso = since.strftime("%Y-%m-%dT%H:%M:%SZ")
        until_iso = until.strftime("%Y-%m-%dT%H:%M:%SZ")
        pages: list[dict[str, Any]] = []
        total_commits = 0
        for page in range(1, 101):
            endpoint = f"repos/{owner}/{repository}/commits?author={author_param}&since={since_iso}&until={until_iso}&per_page={_PAGE_SIZE}&page={page}"
            raw = self._run(("api", endpoint), allow_failure=True)
            if not raw:
                break
            page_data = json.loads(raw)
            if not isinstance(page_data, list) or len(page_data) == 0:
                break
            total_commits += len(page_data)
            pages.append({"page": page, "endpoint": endpoint, "raw": raw, "count": len(page_data)})
            if len(page_data) < _PAGE_SIZE:
                break
        return total_commits, pages


def remote_findings(
    snapshot: audit_pb2.RemoteRepositorySnapshot, *, now: datetime | None = None
) -> list[audit_pb2.Finding]:
    findings: list[audit_pb2.Finding] = []
    # GitHub keeps the configured default-branch name on a repository which
    # has never received a ref.  The empty branch collection is the material
    # observation; treating the configured name as a live branch made empty
    # repositories disappear from remote audits.
    if not snapshot.branches:
        findings.append(finding("EMPTY_REPOSITORY", evidence={"ref_count": "0"}))
    elif snapshot.default_branch != "main":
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
            # A consumer ordering a backlog needs to know how long this has
            # been waiting, and which ticket it belongs to. The branch name
            # usually carries the ticket; when a tool names the branch after
            # itself, only the title still does.
            "created_at": pull.created_at,
            "head_branch": pull.head_branch,
            "title": pull.title[:160],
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
