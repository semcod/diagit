"""Git repository fleet auditing."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _pkg_version
from pathlib import Path as _Path


def _resolve_version() -> str:
    version_file = _Path(__file__).resolve().parents[2] / "VERSION"
    if version_file.is_file():
        try:
            declared = version_file.read_text(encoding="utf-8").strip()
            if declared:
                return declared
        except OSError:
            pass
    try:
        return _pkg_version("diagit")
    except PackageNotFoundError:
        return "0.12.4"


__version__ = _resolve_version()
