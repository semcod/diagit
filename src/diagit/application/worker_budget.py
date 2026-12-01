"""Load-aware worker budgeting for fleet and worktree audit thread pools."""
from __future__ import annotations

import os
from collections.abc import Callable, Mapping

DEFAULT_LOAD_CEILING = 24.0
SATURATED_LOAD_MULTIPLIER = 1.5
THROTTLED_WORKERS_CAP = 2

_OFF_VALUES = frozenset({"0", "off", "false", "none"})
_AUTO_VALUES = frozenset({"auto", "default", "on", "true", "yes"})


def _parse_positive_int(raw: str | None) -> int | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        value = int(text)
    except ValueError:
        return None
    return value if value > 0 else None


def _resolve_load_ceiling(
    load_ceiling: float | None,
    env: Mapping[str, str],
) -> float | None:
    if load_ceiling is not None:
        value = float(load_ceiling)
        return value if value > 0 else None
    raw = env.get("DIAGIT_LOAD_CEILING")
    if raw is None:
        return None
    text = str(raw).strip().lower()
    if not text or text in _OFF_VALUES:
        return None
    if text in _AUTO_VALUES:
        return DEFAULT_LOAD_CEILING
    try:
        parsed = float(text)
    except ValueError:
        return None
    return parsed if parsed > 0 else None


def resolve_effective_workers(
    requested: int,
    *,
    load_ceiling: float | None = None,
    loadavg_fn: Callable[[], tuple[float, float, float]] | None = None,
    environ: Mapping[str, str] | None = None,
) -> int:
    """Resolve bounded worker count, throttling gracefully under opt-in load ceiling."""
    env = os.environ if environ is None else environ
    workers = max(1, int(requested))

    max_workers_cap = _parse_positive_int(env.get("DIAGIT_MAX_WORKERS"))
    if max_workers_cap is not None:
        workers = min(workers, max_workers_cap)
    if workers <= 1:
        return 1

    ceiling = _resolve_load_ceiling(load_ceiling, env)
    if ceiling is None or ceiling <= 0:
        return workers

    get_loadavg = os.getloadavg if loadavg_fn is None else loadavg_fn
    try:
        load_1m = float(get_loadavg()[0])
    except (OSError, AttributeError, IndexError, TypeError, ValueError):
        return workers

    if load_1m >= ceiling * SATURATED_LOAD_MULTIPLIER:
        return 1
    if load_1m >= ceiling:
        return min(workers, THROTTLED_WORKERS_CAP)
    return workers
