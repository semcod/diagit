"""Load-aware worker budgeting for fleet and worktree audit thread pools."""
from __future__ import annotations

import math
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


def parse_load_ceiling_option(raw: str | float | None) -> float | None:
    """Parse explicit CLI or API `--load-ceiling` value (`'auto'`, `'off'`, or positive float)."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = float(raw)
        if not math.isfinite(val) or val < 0:
            raise ValueError("load_ceiling must be a positive number, 'auto', or 'off'")
        return None if val == 0 else val
    text = str(raw).strip().lower()
    if not text:
        raise ValueError("load_ceiling must be a positive number, 'auto', or 'off'")
    if text in _OFF_VALUES:
        return None
    if text in _AUTO_VALUES:
        return DEFAULT_LOAD_CEILING
    try:
        parsed = float(text)
    except ValueError as exc:
        raise ValueError("load_ceiling must be a positive number, 'auto', or 'off'") from exc
    if not math.isfinite(parsed) or parsed < 0:
        raise ValueError("load_ceiling must be a positive number, 'auto', or 'off'")
    return None if parsed == 0 else parsed


def _resolve_load_ceiling(
    load_ceiling: float | None,
    env: Mapping[str, str],
) -> float | None:
    if load_ceiling is not None:
        value = float(load_ceiling)
        return value if math.isfinite(value) and value > 0 else None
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
    return parsed if math.isfinite(parsed) and parsed > 0 else None


def _apply_worker_budget(
    requested: int,
    *,
    max_workers_cap: int | None,
    ceiling: float | None,
    loadavg_fn: Callable[[], tuple[float, float, float]] | None = None,
) -> int:
    workers = max(1, int(requested))
    if max_workers_cap is not None:
        workers = min(workers, max_workers_cap)
    if workers <= 1 or ceiling is None or ceiling <= 0:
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


def resolve_effective_workers(
    requested: int,
    *,
    load_ceiling: float | None = None,
    loadavg_fn: Callable[[], tuple[float, float, float]] | None = None,
    environ: Mapping[str, str] | None = None,
) -> int:
    """Resolve bounded worker count, throttling gracefully under opt-in load ceiling."""
    env = os.environ if environ is None else environ
    return _apply_worker_budget(
        requested,
        max_workers_cap=_parse_positive_int(env.get("DIAGIT_MAX_WORKERS")),
        ceiling=_resolve_load_ceiling(load_ceiling, env),
        loadavg_fn=loadavg_fn,
    )


def resolve_cli_workers(
    requested: int,
    *,
    load_ceiling: str | float | None = None,
    loadavg_fn: Callable[[], tuple[float, float, float]] | None = None,
    environ: Mapping[str, str] | None = None,
) -> int:
    """Resolve worker count for CLI commands, defaulting to `DEFAULT_LOAD_CEILING` unless disabled."""
    env = os.environ if environ is None else environ
    max_workers_cap = _parse_positive_int(env.get("DIAGIT_MAX_WORKERS"))
    if load_ceiling is not None:
        ceiling = parse_load_ceiling_option(load_ceiling)
    elif str(env.get("DIAGIT_LOAD_CEILING", "")).strip():
        ceiling = _resolve_load_ceiling(None, env)
    elif max(1, int(requested)) <= THROTTLED_WORKERS_CAP:
        # Preserve small explicit pools (<=2 workers) used by cancellation/progress tests on busy hosts.
        ceiling = None
    else:
        ceiling = DEFAULT_LOAD_CEILING
    return _apply_worker_budget(
        requested,
        max_workers_cap=max_workers_cap,
        ceiling=ceiling,
        loadavg_fn=loadavg_fn,
    )
