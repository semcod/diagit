"""Interactive operator service with cwd-based fleet scope detection."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TextIO

try:
    import termios
    import tty
except ImportError:  # pragma: no cover
    termios = None  # type: ignore[assignment]
    tty = None  # type: ignore[assignment]

from diagit.application.control_service import ControlService
from diagit.application.service import AuditService
from diagit.control_dsl import AUTHORITY_SCHEMA, load_plan
from diagit.messages import AuditFleet
from diagit.v1 import audit_pb2


@dataclass(frozen=True)
class OperatorScope:
    root: Path
    organizations: tuple[str, ...]


def _organization_names(root: Path) -> tuple[str, ...]:
    if not root.is_dir():
        return ()
    return tuple(
        sorted(
            owner.name
            for owner in root.iterdir()
            if owner.is_dir()
            and not owner.is_symlink()
            and not owner.name.startswith(".")
            and any(
                child.is_dir() and not child.is_symlink() and (child / ".git").exists()
                for child in owner.iterdir()
            )
        )
    )


def detect_scope(cwd: Path, github_root: Path | None = None) -> OperatorScope:
    cwd = cwd.expanduser().resolve()
    root = (github_root or (Path.home() / "github")).expanduser().resolve()
    try:
        relative = cwd.relative_to(root)
    except ValueError:
        return OperatorScope(cwd, ())
    if not relative.parts:
        return OperatorScope(root, _organization_names(root))
    organization = relative.parts[0]
    organization_path = root / organization
    if organization_path.is_dir():
        return OperatorScope(root, (organization,))
    return OperatorScope(cwd, ())


def _read_key(stream: TextIO) -> str:
    if not stream.isatty() or termios is None or tty is None:
        return stream.readline()[:1]
    descriptor = stream.fileno()
    previous = termios.tcgetattr(descriptor)
    try:
        tty.setcbreak(descriptor)
        return stream.read(1)
    finally:
        termios.tcsetattr(descriptor, termios.TCSADRAIN, previous)


def _write_private_json(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    descriptor = os.open(path, flags, 0o600)
    if hasattr(os, "fchmod"):
        try:
            os.fchmod(descriptor, 0o600)
        except OSError:
            pass
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")


class OperatorService:
    def __init__(
        self,
        scope: OperatorScope,
        state_dir: Path,
        audit: AuditService,
        control: ControlService,
        *,
        workers: int,
        input_stream: TextIO = sys.stdin,
        output_stream: TextIO = sys.stdout,
    ) -> None:
        self.scope = scope
        self.state_dir = state_dir.expanduser().resolve()
        self.audit = audit
        self.control = control
        self.workers = workers
        self.input = input_stream
        self.output = output_stream
        self.selected = 0 if len(scope.organizations) == 1 else -1
        self.prepared: list[Path] = []

    def _print(self, message: str = "") -> None:
        print(message, file=self.output, flush=True)

    def _selected_organizations(self) -> tuple[str, ...]:
        if self.selected < 0:
            return self.scope.organizations
        return (self.scope.organizations[self.selected],)

    def audit_local(self) -> dict[str, object]:
        organizations = self._selected_organizations()

        def progress(done: int, total: int, repository: str) -> None:
            self._print(f"[audit] {done}/{total} {repository}")

        result = self.audit.execute(
            AuditFleet(self.scope.root, workers=self.workers, organizations=organizations),
            progress=progress,
        )
        self._print(
            f"[audit] complete repositories={result['repository_count']} findings={result['finding_count']}"
        )
        return result

    def prepare_repairs(self) -> None:
        organizations = self._selected_organizations()
        if not organizations:
            self._print("[repair] no GitHub organization detected in this scope")
            return
        self.prepared = []
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        for index, organization in enumerate(organizations, start=1):
            self._print(f"[remote] {index}/{len(organizations)} auditing {organization}")
            try:
                self.control.audit_organization(organization)
                output_dir = self.state_dir / "operator" / stamp / organization
                generated = self.control.generate_repair_plans_from_findings(
                    organization, output_dir
                )
                manifest = json.loads((output_dir / "manifest.json").read_text(encoding="utf-8"))
                self.prepared.extend(output_dir / row["path"] for row in manifest["plans"])
                self._print(
                    f"[repair] {organization}: plans={generated['plan_count']} findings={generated['finding_count']}"
                )
            except (OSError, RuntimeError, ValueError) as exc:
                self._print(f"[repair] {organization}: failed: {exc}")

    def delegate_repairs(self) -> None:
        if not self.prepared:
            self._print("[delegate] no prepared plans; press r first")
            return
        self._print(f"Delegate {len(self.prepared)} plans to OneDev? [y/N]")
        if _read_key(self.input).lower() != "y":
            self._print("[delegate] cancelled")
            return
        for index, plan_path in enumerate(self.prepared, start=1):
            plan = load_plan(plan_path)
            grant_path = plan_path.with_suffix(".authority.json")
            _write_private_json(
                grant_path,
                {
                    "schema": AUTHORITY_SCHEMA,
                    "grant_id": f"interactive-{plan.plan_id}",
                    "approved_by": "human:interactive-operator",
                    "organization": plan.organization,
                    "plan_digest": plan.digest,
                    "expires_at": (datetime.now(UTC) + timedelta(minutes=10)).isoformat(),
                    "actions": [
                        audit_pb2.ControlActionKind.Name(
                            audit_pb2.CONTROL_ACTION_SUBMIT_REPAIR
                        )
                    ],
                },
            )
            try:
                result = self.control.apply_plan(plan_path, grant_path)
                self._print(
                    f"[delegate] {index}/{len(self.prepared)} {plan.organization}: {result['status']}"
                )
            except (OSError, RuntimeError, ValueError) as exc:
                self._print(f"[delegate] {index}/{len(self.prepared)} failed: {exc}")

    def select_scope(self) -> None:
        if not self.scope.organizations:
            self._print("[scope] no organizations available")
            return
        self._print("[scope] 0=all " + " ".join(
            f"{index}={name}" for index, name in enumerate(self.scope.organizations, start=1)
        ))
        self._print("Selection: ")
        value = self.input.readline().strip()
        if value.isdigit() and 0 <= int(value) <= len(self.scope.organizations):
            self.selected = int(value) - 1
        label = ",".join(self._selected_organizations()) or "local-only"
        self._print(f"[scope] selected {label}")

    def run(self) -> int:
        label = ",".join(self._selected_organizations()) or str(self.scope.root)
        self._print(f"diagit operator scope={label}")
        self.audit_local()
        if not self.input.isatty():
            return 0
        self._print("[a] audit  [r] prepare repairs  [d] delegate  [s] select  [q] quit")
        while True:
            key = _read_key(self.input).lower()
            self._print()
            if key == "q":
                self._print("diagit operator stopped")
                return 0
            if key == "a":
                self.audit_local()
            elif key == "r":
                self.prepare_repairs()
            elif key == "d":
                self.delegate_repairs()
            elif key == "s":
                self.select_scope()
            else:
                self._print("[a] audit  [r] prepare repairs  [d] delegate  [s] select  [q] quit")
