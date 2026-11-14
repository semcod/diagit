"""Bounded, read-only probes of local Git repositories."""

from __future__ import annotations

import fnmatch
import json
import os
import pickle
import re
import select
import shlex
import signal
import stat
import subprocess
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, TypeVar

from diagit.domain import derive_findings, finding
from diagit.infrastructure.release_probe import derive_registry_findings, derive_release_findings
from diagit.infrastructure.worktree_probe import derive_worktree_findings
from diagit.v1 import audit_pb2

_CREDENTIALS = re.compile(r"(?P<scheme>://)[^/@]+@")
_README_NAMES = ("README", "README.md", "README.rst", "README.txt")
_LICENSE_NAMES = ("LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING", "COPYING.md")
_OPENROUTER_MARKERS = ("openrouter.ai", "OPENROUTER_API_KEY")
_OPENROUTER_IDENTITY = "OPENROUTER_APP_NAME"
_OPENROUTER_APP_URL = "OPENROUTER_APP_URL"
_OPENROUTER_SITE_URL = "OPENROUTER_SITE_URL"
_OPENROUTER_TRANSPORT_MARKERS = (
    "chat/completions",
    "curl ",
    "fetch(",
    "httpx.",
    "openai(",
    "openrouterclient",
    "requests.",
    "urlopen(",
)
_OPENROUTER_ROUTE_MARKERS = (
    "OPENROUTER_BASE_URL",
    "OPENROUTER_CHAT_PATH",
    "VALLM_LLM_BASE_URL",
)
_OPENROUTER_MANAGEMENT_PATHS = ("/api/v1/keys",)
_DECLARATIVE_SUFFIXES = {".json", ".toml", ".yaml", ".yml"}
_IGNORED_SCAN_PARTS = {
    ".git", ".intent", ".living-runtime", ".mypy_cache", ".pytest_cache", ".ruff_cache",
    ".venv", "build", "coverage", "dist", "docs", "examples", "node_modules", "test",
    "tests", "vendor", "venv",
}
_IGNORED_GROUP_NAMES = _IGNORED_SCAN_PARTS | {"backups", "tmp", "temp"}
_GROUPING_DIRECTORY_NAMES = frozenset({"projekty", "projects", "repos", "repositories"})
_RUNTIME_SUFFIXES = {
    ".cjs", ".go", ".java", ".js", ".json", ".jsx", ".mjs", ".php", ".py", ".rs",
    ".sh", ".toml", ".ts", ".tsx", ".yaml", ".yml",
}


class GitProbeError(RuntimeError):
    """A repository could not be observed safely."""


class ProbeTimeoutError(GitProbeError):
    """A bounded probe or phase exceeded its monotonic deadline."""


class ProbeCancelledError(GitProbeError):
    """A probe or phase was interrupted by a cancellation signal."""


class RootAdmissionError(ValueError):
    """Typed failure to establish audit coverage before recording a run."""

    def __init__(self, code: str, path: Path) -> None:
        self.code = code
        self.path = path
        super().__init__(f"{code}: {path}")

    def __reduce__(self) -> tuple[type[RootAdmissionError], tuple[str, Path]]:
        return (self.__class__, (self.code, self.path))


_T = TypeVar("_T")


def _is_cancelled(cancel_event: Any) -> bool:
    if cancel_event is None:
        return False
    if callable(cancel_event):
        return bool(cancel_event())
    is_set = getattr(cancel_event, "is_set", None)
    return bool(is_set()) if callable(is_set) else bool(cancel_event)


def _read_all_fd(fd: int) -> bytes:
    chunks: list[bytes] = []
    while True:
        try:
            chunk = os.read(fd, 65536)
        except OSError:
            break
        if not chunk:
            break
        chunks.append(chunk)
    return b"".join(chunks)


def _terminate_process_groups(pids: Sequence[int], grace_seconds: float = 0.05) -> None:
    remaining: set[int] = set()
    for pid in pids:
        try:
            wpid, _ = os.waitpid(pid, os.WNOHANG)
            if wpid == pid:
                continue
        except ChildProcessError:
            continue
        remaining.add(pid)
        try:
            os.killpg(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
    if not remaining:
        return
    wait_until = time.monotonic() + grace_seconds
    while remaining and time.monotonic() < wait_until:
        for pid in list(remaining):
            try:
                wpid, _ = os.waitpid(pid, os.WNOHANG)
                if wpid == pid:
                    remaining.discard(pid)
            except ChildProcessError:
                remaining.discard(pid)
        if remaining:
            time.sleep(0.005)
    for pid in list(remaining):
        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            os.waitpid(pid, 0)
        except ChildProcessError:
            pass


def _spawn_process_group_worker(
    fn: Callable[..., _T], *args: Any, **kwargs: Any
) -> tuple[int, int]:
    read_fd, write_fd = os.pipe()
    pid = os.fork()
    if pid == 0:
        try:
            os.close(read_fd)
            try:
                os.setpgid(0, 0)
            except OSError:
                pass
            signal.signal(signal.SIGINT, signal.SIG_DFL)
            signal.signal(signal.SIGTERM, signal.SIG_DFL)
            try:
                value = fn(*args, **kwargs)
                payload = pickle.dumps((True, value), protocol=pickle.HIGHEST_PROTOCOL)
            except BaseException as exc:  # noqa: BLE001
                try:
                    payload = pickle.dumps((False, exc), protocol=pickle.HIGHEST_PROTOCOL)
                except BaseException:  # noqa: BLE001
                    payload = pickle.dumps(
                        (False, GitProbeError(f"{type(exc).__name__}: {exc}")),
                        protocol=pickle.HIGHEST_PROTOCOL,
                    )
            view = memoryview(payload)
            while view:
                written = os.write(write_fd, view)
                view = view[written:]
        except BaseException:  # noqa: BLE001, S110
            pass
        finally:
            try:
                os.close(write_fd)
            except OSError:
                pass
            os._exit(0)
    try:
        os.setpgid(pid, pid)
    except OSError:
        pass
    os.close(write_fd)
    return pid, read_fd


def run_in_process_group(
    fn: Callable[..., _T],
    *args: Any,
    deadline: float | None = None,
    cancel_event: Any = None,
    **kwargs: Any,
) -> _T:
    """Run ``fn`` in an audit-owned POSIX process group when bounded or cancellable."""
    if deadline is None and cancel_event is None:
        return fn(*args, **kwargs)
    if _is_cancelled(cancel_event):
        raise ProbeCancelledError("audit cancelled before phase start")
    if deadline is not None and time.monotonic() >= deadline:
        raise ProbeTimeoutError("audit deadline exceeded before phase start")
    pid, read_fd = _spawn_process_group_worker(fn, *args, **kwargs)
    chunks: list[bytes] = []
    try:
        while True:
            if _is_cancelled(cancel_event):
                _terminate_process_groups((pid,))
                raise ProbeCancelledError("audit cancelled during phase")
            now = time.monotonic()
            if deadline is not None and now >= deadline:
                _terminate_process_groups((pid,))
                raise ProbeTimeoutError("audit deadline exceeded during phase")
            wait_s = 0.02 if deadline is None else max(0.0, min(0.02, deadline - now))
            ready, _, _ = select.select([read_fd], [], [], wait_s)
            if ready:
                chunk = os.read(read_fd, 65536)
                if chunk:
                    chunks.append(chunk)
                    continue
                break
        try:
            os.waitpid(pid, 0)
        except ChildProcessError:
            pass
    finally:
        try:
            os.close(read_fd)
        except OSError:
            pass
        _terminate_process_groups((pid,))
    raw = b"".join(chunks)
    if not raw:
        if _is_cancelled(cancel_event):
            raise ProbeCancelledError("audit worker terminated by cancellation")
        raise ProbeTimeoutError("audit worker terminated without payload")
    ok, value = pickle.loads(raw)
    if ok:
        return value  # type: ignore[no-any-return]
    raise value


def run_pool_in_process_groups(
    items: Sequence[_T],
    worker_fn: Callable[[_T], Any],
    *,
    max_workers: int,
    deadline: float | None = None,
    cancel_event: Any = None,
    on_result: Callable[[_T, str, Any, int], None] | None = None,
) -> tuple[str, list[_T]]:
    """Supervise up to ``max_workers`` concurrent process-group workers under one deadline.

    ``on_result(item, outcome, payload_or_exc, duration_ms)`` is called in the parent as
    each worker finishes or is terminated (`outcome` in `{"completed", "failed", "timed_out", "cancelled"}`).
    Returns `(stop_reason, unstarted_items)` where `stop_reason` is `"complete"`, `"timed_out"`, or `"cancelled"`.
    """
    queue = list(items)
    idx = 0
    limit = max(1, int(max_workers))
    # fd -> (pid, item, started_monotonic, buffer_list)
    active: dict[int, tuple[int, _T, float, list[bytes]]] = {}
    stop_reason = "complete"

    def _finish_fd(fd: int) -> None:
        pid, item, started_at, buf = active.pop(fd)
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.waitpid(pid, 0)
        except ChildProcessError:
            pass
        elapsed_ms = max(0, round((time.monotonic() - started_at) * 1000))
        raw = b"".join(buf)
        if not raw:
            outcome = "cancelled" if _is_cancelled(cancel_event) else "timed_out"
            if on_result is not None:
                on_result(item, outcome, None, elapsed_ms)
            return
        ok, payload = pickle.loads(raw)
        if on_result is not None:
            on_result(item, "completed" if ok else "failed", payload, elapsed_ms)

    try:
        while idx < len(queue) or active:
            if _is_cancelled(cancel_event):
                stop_reason = "cancelled"
                break
            now = time.monotonic()
            if deadline is not None and now >= deadline:
                stop_reason = "timed_out"
                break
            while len(active) < limit and idx < len(queue):
                if _is_cancelled(cancel_event):
                    stop_reason = "cancelled"
                    break
                if deadline is not None and time.monotonic() >= deadline:
                    stop_reason = "timed_out"
                    break
                item = queue[idx]
                idx += 1
                started_at = time.monotonic()
                pid, rfd = _spawn_process_group_worker(worker_fn, item)
                active[rfd] = (pid, item, started_at, [])
            if stop_reason != "complete" or not active:
                if stop_reason != "complete":
                    break
                continue
            now = time.monotonic()
            wait_s = 0.02 if deadline is None else max(0.0, min(0.02, deadline - now))
            ready, _, _ = select.select(list(active.keys()), [], [], wait_s)
            for fd in ready:
                try:
                    chunk = os.read(fd, 65536)
                except OSError:
                    chunk = b""
                if chunk:
                    active[fd][3].append(chunk)
                else:
                    _finish_fd(fd)
        # Drain any workers that already closed their write pipe before termination
        if active:
            ready_now, _, _ = select.select(list(active.keys()), [], [], 0.0)
            for fd in list(ready_now):
                if fd not in active:
                    continue
                rest = _read_all_fd(fd)
                if rest:
                    active[fd][3].append(rest)
                if active[fd][3]:
                    _finish_fd(fd)
        if active:
            interrupted = list(active.items())
            active.clear()
            pids = [entry[0] for _, entry in interrupted]
            for fd, _ in interrupted:
                try:
                    os.close(fd)
                except OSError:
                    pass
            _terminate_process_groups(pids)
            term_outcome = "cancelled" if stop_reason == "cancelled" else "timed_out"
            now_end = time.monotonic()
            for _, (_, item, started_at, _) in interrupted:
                elapsed_ms = max(0, round((now_end - started_at) * 1000))
                if on_result is not None:
                    on_result(item, term_outcome, None, elapsed_ms)
    finally:
        if active:
            pids = [entry[0] for entry in active.values()]
            for fd in list(active.keys()):
                try:
                    os.close(fd)
                except OSError:
                    pass
            active.clear()
            _terminate_process_groups(pids)

    return stop_reason, queue[idx:]


def canonical_fleet_invocation(repository: Path) -> str:
    """Quote a checkout's parent layout as a runnable fleet selector."""
    return shlex.join([
        "diagit", "audit", "--root", str(repository.parent.parent),
        "--layout", "fleet", "--repository", f"{repository.parent.name}/{repository.name}",
    ])


def admit_repository_candidate(candidate: Path) -> None:
    """Validate one discovered repository candidate's readability and Git marker."""
    _visible_directories(candidate, strict=True)
    # Unknown marker access is an existing per-repository PROBE_FAILED
    # observation, rather than evidence that the repository is absent.
    if _git_marker_status(candidate) is None:
        return
    try:
        top = _git(candidate, "rev-parse", "--show-toplevel")
    except (GitProbeError, subprocess.SubprocessError):
        raise RootAdmissionError("invalid_git_root", candidate) from None
    except OSError:
        raise RootAdmissionError("unreadable_root", candidate) from None
    if Path(top).resolve() != candidate.resolve():
        raise RootAdmissionError("invalid_git_root", candidate)


def admit_audit_repositories(
    root: Path,
    organizations: tuple[str, ...] = (),
    repositories: tuple[str, ...] = (),
    excluded_repositories: tuple[str, ...] = (),
    layout: str = "auto",
) -> list[Path]:
    """Admit readable containers and validate selected, known Git markers."""
    candidates = discover_repositories(
        root, organizations, repositories, excluded_repositories, layout, strict=True,
    )
    for candidate in candidates:
        admit_repository_candidate(candidate)
    return candidates


def discover_repositories(
    root: Path,
    organizations: tuple[str, ...] = (),
    repositories: tuple[str, ...] = (),
    excluded_repositories: tuple[str, ...] = (),
    layout: str = "auto",
    *,
    strict: bool = False,
) -> list[Path]:
    """Discover Git worktrees below either a fleet root or an organization root."""
    if layout not in {"auto", "fleet", "organization"}:
        raise ValueError(f"repository layout must be auto, fleet, or organization: {layout}")
    root = root.expanduser().resolve()
    try:
        root_mode = root.stat().st_mode
    except FileNotFoundError:
        raise RootAdmissionError("missing_root", root) from None
    except OSError:
        raise RootAdmissionError("unreadable_root", root) from None
    if not stat.S_ISDIR(root_mode):
        raise RootAdmissionError("invalid_root", root)
    root_marker = _git_marker_status(root)
    if strict and root_marker is None:
        raise RootAdmissionError("unreadable_root", root)
    if strict and root_marker:
        try:
            _git(root, "rev-parse", "--show-toplevel")
        except (GitProbeError, subprocess.SubprocessError):
            raise RootAdmissionError("invalid_git_root", root) from None
        if layout == "auto":
            raise RootAdmissionError("unsupported_root", root)

    allowed = set(organizations)
    children = _visible_directories(root, strict=strict)
    direct_marker_status = {
        candidate: _git_marker_status(candidate)
        for candidate in children
    }
    direct_candidates = [
        candidate for candidate, status in direct_marker_status.items() if status is not False
    ]
    selected_direct = [
        candidate
        for candidate in direct_candidates
        if _repository_selected(candidate, root, repositories, excluded_repositories)
    ]
    if layout == "organization":
        if allowed and root.name not in allowed:
            selected_direct = []
        if strict and root_marker and not selected_direct:
            raise RootAdmissionError("unsupported_root", root)
        return selected_direct

    direct_candidate_set = set(direct_candidates)
    nested_directories: list[Path] = []
    for owner in children:
        if owner in direct_candidate_set or (allowed and owner.name not in allowed):
            continue
        nested_directories.extend(_visible_directories(owner, strict=strict))

    # An organization directory can itself be a repository. Treating that as
    # "this is one repository, stop here" hides every repository inside it: in
    # this fleet, `if-uri` and `wronai` each carry a .git of their own and
    # between them shadowed 126 repositories that no audit ever saw.
    #
    # These are collected separately from `nested_directories` on purpose. The
    # organization-vs-fleet decision below compares direct against nested
    # counts, and folding these in would make an organization root look like a
    # fleet root as soon as one of its repositories had a submodule.
    shadowed_directories = [
        child
        for owner in direct_candidates
        if not (allowed and owner.name not in allowed)
        for child in _visible_directories(owner, strict=strict)
        if _git_marker_status(child) is not False
    ]

    selected_nested = [
        candidate
        for candidate in nested_directories
        if _repository_selected(candidate, root, repositories, excluded_repositories)
        and _git_marker_status(candidate) is not False
    ]
    if layout == "fleet":
        organization_root = False
    elif allowed:
        organization_root = root.name in allowed
    elif repositories and bool(selected_direct) != bool(selected_nested):
        organization_root = bool(selected_direct)
    else:
        organization_root = len(direct_candidates) > len(nested_directories)
    if organization_root:
        if allowed and root.name not in allowed:
            selected_direct = []
        if strict and root_marker and not selected_direct:
            raise RootAdmissionError("unsupported_root", root)
        return selected_direct
    grouped = [
        child
        for grouping in nested_directories
        if grouping.name in _GROUPING_DIRECTORY_NAMES and _git_marker_status(grouping) is False
        for child in _visible_directories(grouping, strict=strict)
        if child.name not in _IGNORED_GROUP_NAMES
    ]
    selected_grouped = [
        candidate
        for candidate in grouped
        if _repository_selected(candidate, root, repositories, excluded_repositories)
        and _git_marker_status(candidate) is not False
    ]
    selected_shadowed = [
        candidate
        for candidate in shadowed_directories
        if _repository_selected(candidate, root, repositories, excluded_repositories)
    ]
    selected = sorted({*selected_nested, *selected_grouped, *selected_shadowed})
    if strict and root_marker and not selected:
        raise RootAdmissionError("unsupported_root", root)
    return selected


def _visible_directories(parent: Path, *, strict: bool = False) -> list[Path]:
    try:
        children = list(parent.iterdir())
    except OSError:
        if strict:
            raise RootAdmissionError("unreadable_root", parent) from None
        return []
    visible: list[Path] = []
    for child in children:
        try:
            if child.name.startswith(".") or child.is_symlink() or not child.is_dir():
                continue
        except OSError:
            if strict:
                raise RootAdmissionError("unreadable_root", child) from None
            continue
        visible.append(child)
    return sorted(visible)


def _git_marker_status(candidate: Path) -> bool | None:
    try:
        return (candidate / ".git").exists()
    except OSError:
        return None


def _repository_selected(
    candidate: Path,
    root: Path,
    repositories: tuple[str, ...],
    excluded_repositories: tuple[str, ...],
) -> bool:
    qualified_id = repository_identifier(candidate, root)

    def matches(pattern: str) -> bool:
        identifier = qualified_id if "/" in pattern else candidate.name
        return fnmatch.fnmatchcase(identifier, pattern)

    return (not repositories or any(matches(pattern) for pattern in repositories)) and not any(
        matches(pattern) for pattern in excluded_repositories
    )


def repository_identifier(repo: Path, root: Path) -> str:
    """Return a stable owner/repository ID for fleet, organization, and grouping paths."""
    relative = repo.absolute().relative_to(root.expanduser().resolve())
    parts = relative.parts
    name = parts[-1]
    owner = root.expanduser().resolve().name if len(parts) == 1 else parts[0]
    return f"{owner}/{name}"


def _git(repo: Path, *args: str, allow_failure: bool = False) -> str:
    result = subprocess.run(
        ("git", "--no-optional-locks", "-C", str(repo), *args),
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
        env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_LAZY_FETCH": "1"},
    )
    if result.returncode and not allow_failure:
        detail = result.stderr.strip()[:500] or f"exit {result.returncode}"
        raise GitProbeError(f"git {' '.join(args)} failed for {repo}: {detail}")
    return result.stdout.strip() if result.returncode == 0 else ""


def _resolved_git_path(repo: Path, value: str) -> Path:
    path = Path(value)
    return (path if path.is_absolute() else repo / path).resolve()


def checkout_metadata(repo: Path) -> tuple[str, bool]:
    """Return common Git storage and whether ``repo`` is a linked worktree."""
    try:
        common_raw = _git(repo, "rev-parse", "--git-common-dir", allow_failure=True)
        common_directory = str(_resolved_git_path(repo, common_raw)) if common_raw else ""
        return common_directory, (repo / ".git").is_file()
    except OSError:
        return "", False


def shared_stash_findings(repositories: list[Path]) -> dict[Path, audit_pb2.Finding]:
    """Report repository-level stash state once across audited linked worktrees."""
    groups: dict[Path, list[tuple[Path, bool]]] = {}
    for repository in repositories:
        repo = repository.absolute()
        common_raw = _git(repo, "rev-parse", "--git-common-dir", allow_failure=True)
        git_dir_raw = _git(repo, "rev-parse", "--git-dir", allow_failure=True)
        if not common_raw or not git_dir_raw:
            continue
        common_dir = _resolved_git_path(repo, common_raw)
        git_dir = _resolved_git_path(repo, git_dir_raw)
        groups.setdefault(common_dir, []).append((repo, git_dir == common_dir))

    findings: dict[Path, audit_pb2.Finding] = {}
    for worktrees in groups.values():
        representative, _ = min(
            worktrees,
            key=lambda item: (not item[1], str(item[0])),
        )
        stash_refs = _git(
            representative,
            "stash",
            "list",
            "--format=%H",
            allow_failure=True,
        ).splitlines()
        if stash_refs:
            findings[representative] = finding(
                "STASHED_CHANGES",
                evidence={
                    "count": str(len(stash_refs)),
                    "audited_worktrees": str(len(worktrees)),
                },
            )
    return findings


def _has_local_verify(repo: Path) -> bool:
    if (
        (repo / "scripts" / "verify").exists()
        or (repo / "scripts" / "verify.sh").exists()
        or (repo / "scripts" / "validate.sh").exists()
        or (repo / "scripts" / "validate.py").exists()
    ):
        return True
    if (
        (repo / "project" / "governance-check.sh").exists()
        or (repo / "project" / "governance-check.bat").exists()
        or (repo / "project.sh").exists()
    ):
        return True
    package_json = repo / "package.json"
    if package_json.is_file():
        try:
            scripts = json.loads(package_json.read_text(encoding="utf-8")).get("scripts", {})
            if isinstance(scripts, dict) and any(k in scripts for k in ("verify", "test", "lint", "check")):
                return True
        except (OSError, UnicodeError, json.JSONDecodeError):
            pass
    pyproject = repo / "pyproject.toml"
    if pyproject.is_file():
        try:
            text = pyproject.read_text(encoding="utf-8")
            if (
                re.search(r"(?m)^\s*(?:diagit\s+)?verify\s*=", text)
                or "tool.pytest" in text
                or "tool.unittest" in text
                or "tool.wellmanifest" in text
                or "tool.ruff" in text
                or "tool.mypy" in text
            ):
                return True
        except (OSError, UnicodeError):
            pass
    makefile = repo / "Makefile"
    if makefile.is_file():
        try:
            if re.search(r"(?m)^(?:verify|test|check|validate)\s*:", makefile.read_text(encoding="utf-8")):
                return True
        except (OSError, UnicodeError):
            pass
    if (repo / "Cargo.toml").is_file() or (repo / "go.mod").is_file():
        return True
    for test_dir_name in ("tests", "test"):
        test_dir = repo / test_dir_name
        if test_dir.is_dir():
            try:
                if any(f.is_file() and not f.name.startswith(".") for f in test_dir.iterdir()):
                    return True
            except (OSError, UnicodeError):
                pass
    return False


def _traits(repo: Path) -> list[str]:
    markers = {
        "node": ("package.json",),
        "python": ("pyproject.toml", "setup.py", "requirements.txt"),
        "rust": ("Cargo.toml",),
        "go": ("go.mod",),
        "java": ("pom.xml", "build.gradle", "build.gradle.kts"),
        "docker": ("Dockerfile", "docker-compose.yml", "compose.yml"),
    }
    return [trait for trait, names in markers.items() if any((repo / name).exists() for name in names)]


def _safe_text(path: Path) -> str:
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 512_000:
            return ""
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return ""


def _tracked_runtime_files(repo: Path) -> list[Path]:
    paths = _git(repo, "ls-files", "-z", allow_failure=True).split("\0")
    result: list[Path] = []
    for relative in paths:
        if not relative:
            continue
        path = Path(relative)
        if any(part in _IGNORED_SCAN_PARTS for part in path.parts[:-1]):
            continue
        if path.suffix.lower() in _RUNTIME_SUFFIXES or path.name in {
            "Dockerfile", "Makefile", "compose.yml", "docker-compose.yml",
        } or path.name.startswith(".env"):
            result.append(repo / path)
    return result


def _openrouter_findings(repo: Path) -> list[audit_pb2.Finding]:
    runtime_files = _tracked_runtime_files(repo)
    texts = [(path, _safe_text(path)) for path in runtime_files]
    runtime_texts = [
        (path, text) for path, text in texts if not path.name.startswith(".env")
    ]
    consumers = [
        (path, text)
        for path, text in runtime_texts
        if _is_direct_openrouter_consumer(path, text)
        and not _is_openrouter_policy_implementation(text)
        and not _is_subllm_routed_consumer(text)
    ]
    if not consumers:
        return []

    env_candidates = {
        path for path, _ in texts if path.name.startswith(".env")
    }
    env_candidates.update(
        path for path in repo.iterdir()
        if path.is_file() and path.name.startswith(".env")
    )
    name_declaration = any(
        re.search(r"(?m)^\s*(?:export\s+)?OPENROUTER_APP_NAME\s*=", _safe_text(path))
        for path in env_candidates
    )
    url_declaration = any(
        re.search(
            r"(?m)^\s*(?:export\s+)?(?:OPENROUTER_APP_URL|OPENROUTER_SITE_URL)\s*=",
            _safe_text(path),
        )
        for path in env_candidates
    )
    runtime_text = "\n".join(text for _, text in runtime_texts)
    if _is_subllm_provider_implementation(runtime_text):
        return []
    lowered_runtime = runtime_text.lower()
    headers_bound = (
        ("http-referer" in lowered_runtime or "httpreferer" in lowered_runtime)
        and any(
            marker in lowered_runtime
            for marker in ("x-openrouter-title", "x-title", "apptitle")
        )
    )
    runtime_binding = (
        _OPENROUTER_IDENTITY in runtime_text
        and (_OPENROUTER_APP_URL in runtime_text or _OPENROUTER_SITE_URL in runtime_text)
        and headers_bound
    )
    if name_declaration and url_declaration and runtime_binding:
        return []
    relative_consumers = sorted(str(path.relative_to(repo)) for path, _ in consumers)[:8]
    return [
        finding(
            "OPENROUTER_APP_IDENTITY_MISSING",
            evidence={
                "app_name_declared": str(name_declaration).lower(),
                "app_url_declared": str(url_declaration).lower(),
                "default_app_name": repo.name,
                "headers_bound": str(headers_bound).lower(),
                "runtime_binding": str(runtime_binding).lower(),
                "usage_files": ",".join(relative_consumers),
            },
        )
    ]


def _is_openrouter_policy_implementation(text: str) -> bool:
    return (
        "OPENROUTER_APP_IDENTITY_MISSING" in text
        and "_OPENROUTER_MARKERS" in text
    )


def _is_direct_openrouter_consumer(path: Path, text: str) -> bool:
    lowered = text.lower()
    has_transport = any(
        marker in lowered for marker in _OPENROUTER_TRANSPORT_MARKERS
    )
    if path.suffix.lower() in _DECLARATIVE_SUFFIXES:
        return False
    if _has_hardcoded_openrouter_transport(text):
        return True
    has_provider_route = any(marker in text for marker in _OPENROUTER_ROUTE_MARKERS)
    return "OPENROUTER_API_KEY" in text and has_provider_route and has_transport


def _has_hardcoded_openrouter_transport(text: str) -> bool:
    lowered = text.lower()
    inline_call = re.compile(
        r"(?:fetch(?:impl)?|urlopen|requests\.[a-z_]+|httpx\.[a-z_]+)"
        r"\s*\(\s*[\"']https://openrouter\.ai(?P<path>[^\"']*)[\"']"
    )
    for match in inline_call.finditer(lowered):
        if not any(path in match.group("path") for path in _OPENROUTER_MANAGEMENT_PATHS):
            return True
    for line in lowered.splitlines():
        if "curl " in line and "openrouter.ai" in line and not any(
            path in line for path in _OPENROUTER_MANAGEMENT_PATHS
        ):
            return True

    assignment = re.compile(
        r"(?:\b(?:const|let|var)\s+)?(?P<name>[a-z_$][\w$]*)\s*=\s*"
        r"[\"']https://openrouter\.ai(?P<path>[^\"']*)[\"']"
    )
    for match in assignment.finditer(lowered):
        if any(path in match.group("path") for path in _OPENROUTER_MANAGEMENT_PATHS):
            continue
        name = re.escape(match.group("name"))
        if re.search(
            rf"(?:fetch(?:impl)?|urlopen)\s*\(\s*{name}\b|"
            rf"(?:requests|httpx)\.[a-z_]+\s*\(\s*{name}\b",
            lowered[match.end():],
        ):
            return True
    return False


def _is_subllm_provider_implementation(text: str) -> bool:
    return (
        "provider_request_fields" in text
        and "HTTP-Referer" in text
        and "X-OpenRouter-Title" in text
        and ("application_url" in text or "app.url" in text)
    )


def _is_subllm_routed_consumer(text: str) -> bool:
    return "from subllm import" in text and any(
        binding in text
        for binding in (
            "litellm_attribution_kwargs",
            "litellm_kwargs",
            "provider_request_fields",
        )
    )


def inspect_repository(
    repo: Path, root: Path, *, check_registries: bool = False
) -> audit_pb2.RepositorySnapshot:
    """Create a local snapshot without mutating the repository or contacting remotes."""
    root = root.expanduser().resolve()
    repo = repo.absolute()
    repository_id = repository_identifier(repo, root)
    status_lines = _git(repo, "status", "--porcelain=v1", "--untracked-files=normal").splitlines()
    changed = sum(1 for line in status_lines if not line.startswith("??"))
    untracked = sum(1 for line in status_lines if line.startswith("??"))
    head = _git(repo, "rev-parse", "HEAD", allow_failure=True)
    branch = _git(repo, "symbolic-ref", "--short", "HEAD", allow_failure=True)
    if head and not branch:
        branch = "HEAD"
    upstream = _git(
        repo, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}", allow_failure=True
    )
    ahead = behind = 0
    if upstream:
        counts = _git(repo, "rev-list", "--left-right", "--count", f"HEAD...{upstream}", allow_failure=True)
        if counts:
            ahead, behind = (int(value) for value in counts.split())
    remote = _git(repo, "remote", "get-url", "origin", allow_failure=True)
    remote = _CREDENTIALS.sub(r"\g<scheme>***@", remote)
    last_commit = _git(repo, "log", "-1", "--format=%ct", allow_failure=True)
    workflow_dir = repo / ".github" / "workflows"
    workflow_count = (
        sum(1 for path in workflow_dir.glob("*.*ml") if path.is_file()) if workflow_dir.is_dir() else 0
    )
    snapshot = audit_pb2.RepositorySnapshot(
        repository_id=repository_id,
        path=str(repo),
        branch=branch,
        head_sha=head,
        upstream=upstream,
        remote_url=remote,
        dirty=bool(status_lines),
        changed_files=changed,
        untracked_files=untracked,
        ahead=ahead,
        behind=behind,
        last_commit_unix=int(last_commit or 0),
        traits=_traits(repo),
        workflow_count=workflow_count,
        has_local_verify=_has_local_verify(repo),
        has_readme=any((repo / name).is_file() for name in _README_NAMES),
        has_license=any((repo / name).is_file() for name in _LICENSE_NAMES),
    )
    snapshot.findings.extend(derive_findings(snapshot))
    snapshot.findings.extend(derive_release_findings(repo, head))
    if check_registries:
        snapshot.findings.extend(derive_registry_findings(repo))
    snapshot.findings.extend(_openrouter_findings(repo))
    # The worktree set belongs to the repository, not to any one checkout, so
    # only the primary reports it. A linked worktree would otherwise repeat
    # every finding its siblings already carry.
    if _is_primary_worktree(repo):
        snapshot.findings.extend(derive_worktree_findings(repo))
    return snapshot


def _is_primary_worktree(repo: Path) -> bool:
    return (repo / ".git").is_dir()
