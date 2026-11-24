"""Opt-in, redacted latency probes for local/runtime performance work.

The default path is a no-op.  When explicitly enabled, probes write bounded
JSONL records next to the runtime event file (or to the configured diagnostic
file).  No message bodies, URLs, tokens, cookies, chat IDs, or request
payloads are recorded.
"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
import inspect
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Awaitable, Callable


_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()
_ENABLED_VALUES = {"1", "true", "yes", "on"}
_SAFE_FIELDS = {
    "count", "retry", "status_code", "queue_ms", "gap_ms",
    "sql_count", "sql_ms", "cpu_ms", "min_ms", "max_ms", "window_ms",
}
_DB_AGGREGATES: dict[str, dict[str, float | int]] = {}
_DB_AGGREGATES_LOCK = threading.Lock()


def enabled() -> bool:
    return os.getenv("ADVISOR24_LATENCY_DIAGNOSTICS", "").strip().lower() in _ENABLED_VALUES


def _path() -> Path | None:
    configured = os.getenv("ADVISOR24_LATENCY_DIAGNOSTICS_FILE", "").strip()
    if configured:
        return Path(configured)
    event_file = os.getenv("BOT_RUNTIME_EVENT_FILE", "").strip()
    if not event_file:
        return None
    source = Path(event_file)
    return source.with_name(source.stem + ".latency.jsonl")


def _lock_for(path: Path) -> threading.Lock:
    key = str(path.resolve())
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.Lock())


def _max_bytes() -> int:
    try:
        return max(32 * 1024, min(4 * 1024 * 1024, int(os.getenv("ADVISOR24_LATENCY_MAX_BYTES", "262144"))))
    except ValueError:
        return 262144


def _component_allowed(component: str) -> bool:
    configured = os.getenv("ADVISOR24_LATENCY_COMPONENTS", "").strip()
    if not configured:
        return True
    selected = {item.strip() for item in configured.split(",") if item.strip()}
    return component in selected


def _write_payload(payload: dict[str, Any]) -> None:
    target = _path()
    if target is None:
        return
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        lock = _lock_for(target)
        with lock:
            if target.exists() and target.stat().st_size >= _max_bytes():
                rotated = target.with_suffix(target.suffix + ".1")
                try:
                    rotated.unlink(missing_ok=True)
                except OSError:
                    pass
                try:
                    target.replace(rotated)
                except OSError:
                    target.write_text("", encoding="utf-8")
            with target.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, separators=(",", ":")) + "\n")
    except OSError:
        return


def observe(component: str, elapsed_ms: float, *, status: str = "ok", **fields: Any) -> None:
    """Write one safe timing sample when diagnostics are explicitly enabled."""
    if not enabled():
        return
    if not _component_allowed(component):
        return
    payload = {
        "at": time.time(),
        "pid": os.getpid(),
        "component": str(component)[:80],
        "elapsed_ms": round(max(0.0, float(elapsed_ms)), 3),
        "status": str(status)[:40],
    }
    for key, value in fields.items():
        if key not in _SAFE_FIELDS or value is None:
            continue
        if isinstance(value, bool):
            payload[key] = value
        else:
            try:
                payload[key] = int(value) if key in {"count", "retry", "status_code", "sql_count"} else round(float(value), 3)
            except (TypeError, ValueError):
                continue
    _write_payload(payload)


def _db_flush_seconds() -> float:
    try:
        return max(0.1, min(60.0, float(os.getenv("ADVISOR24_LATENCY_DB_FLUSH_SECONDS", "5"))))
    except ValueError:
        return 5.0


def observe_db_session(elapsed_ms: float, *, sql_count: int = 0, sql_ms: float = 0.0, cpu_ms: float = 0.0) -> None:
    """Aggregate DB session metrics so opt-in probes cannot flood the log."""
    if not enabled() or not _component_allowed("db.session_summary") or _path() is None:
        return
    path_key = str(_path().resolve())
    now = time.monotonic()
    with _DB_AGGREGATES_LOCK:
        aggregate = _DB_AGGREGATES.setdefault(path_key, {
            "started": now,
            "count": 0,
            "sql_count": 0,
            "total_ms": 0.0,
            "sql_ms": 0.0,
            "cpu_ms": 0.0,
            "min_ms": float("inf"),
            "max_ms": 0.0,
        })
        aggregate["count"] += 1
        aggregate["sql_count"] += max(0, int(sql_count))
        aggregate["total_ms"] += max(0.0, float(elapsed_ms))
        aggregate["sql_ms"] += max(0.0, float(sql_ms))
        aggregate["cpu_ms"] += max(0.0, float(cpu_ms))
        aggregate["min_ms"] = min(float(aggregate["min_ms"]), max(0.0, float(elapsed_ms)))
        aggregate["max_ms"] = max(float(aggregate["max_ms"]), max(0.0, float(elapsed_ms)))
        due = (now - float(aggregate["started"]) >= _db_flush_seconds()
               or int(aggregate["count"]) >= 100)
        if not due:
            return
        snapshot = _DB_AGGREGATES.pop(path_key)
    _emit_db_summary(snapshot, now)


def _emit_db_summary(aggregate: dict[str, float | int], now: float) -> None:
    count = int(aggregate["count"])
    if count <= 0:
        return
    observe(
        "db.session_summary",
        float(aggregate["total_ms"]),
        count=count,
        sql_count=int(aggregate["sql_count"]),
        sql_ms=float(aggregate["sql_ms"]),
        cpu_ms=float(aggregate["cpu_ms"]),
        min_ms=float(aggregate["min_ms"]),
        max_ms=float(aggregate["max_ms"]),
        window_ms=max(0.0, (now - float(aggregate["started"])) * 1000),
    )


def flush_db_diagnostics() -> None:
    """Flush pending summaries; intended for orderly shutdowns and tests."""
    if not enabled():
        return
    now = time.monotonic()
    with _DB_AGGREGATES_LOCK:
        pending = list(_DB_AGGREGATES.values())
        _DB_AGGREGATES.clear()
    for aggregate in pending:
        _emit_db_summary(aggregate, now)


@contextmanager
def stage(component: str):
    """Measure one synchronous or async-compatible stage when explicitly enabled."""
    if not enabled():
        yield
        return
    started = time.perf_counter()
    status = "ok"
    try:
        yield
    except asyncio.CancelledError:
        status = "cancelled"
        raise
    except Exception as exc:
        status = type(exc).__name__
        raise
    finally:
        observe(component, (time.perf_counter() - started) * 1000, status=status)


class _MeasuredClient:
    """Transparent async client proxy used only in the opt-in diagnostic mode."""

    def __init__(self, client: Any):
        self._client = client
        self._last_get_updates_completion: float | None = None

    def __getattr__(self, name: str) -> Any:
        value = getattr(self._client, name)
        if not callable(value):
            return value

        async def measured(*args: Any, **kwargs: Any) -> Any:
            started = time.perf_counter()
            poll_gap_ms = None
            if name == "get_updates" and self._last_get_updates_completion is not None:
                poll_gap_ms = max(0.0, (started - self._last_get_updates_completion) * 1000)
            status = "ok"
            result = None
            try:
                result = value(*args, **kwargs)
                if inspect.isawaitable(result):
                    result = await result
                return result
            except asyncio.CancelledError:
                status = "cancelled"
                raise
            except Exception as exc:
                status = type(exc).__name__
                raise
            finally:
                count = len(result) if name == "get_updates" and isinstance(result, (list, tuple)) else None
                if name == "get_updates":
                    self._last_get_updates_completion = time.perf_counter()
                observe("bale." + name, (time.perf_counter() - started) * 1000,
                        status=status, count=count, gap_ms=poll_gap_ms)

        return measured


def instrument_client(client: Any) -> Any:
    return _MeasuredClient(client) if enabled() else client


async def measure_dispatch(call: Callable[[], Awaitable[Any]], *, queue_ms: float | None = None) -> Any:
    if not enabled():
        return await call()
    started = time.perf_counter()
    status = "ok"
    try:
        return await call()
    except asyncio.CancelledError:
        status = "cancelled"
        raise
    except Exception as exc:
        status = type(exc).__name__
        raise
    finally:
        observe("update.dispatch", (time.perf_counter() - started) * 1000,
                status=status, queue_ms=queue_ms)


def update_queue_ms(update: Any, *, now: float | None = None) -> float | None:
    """Return safe server-to-handler queue age when Bale supplied a message date.

    Bale's update model exposes ``Message.date`` as a Unix timestamp.  This
    helper deliberately records only a bounded numeric duration; it never
    inspects or logs update contents, IDs, users, or chats.
    """
    if not enabled():
        return None
    try:
        message = getattr(update, "effective_message", None)
        stamp = getattr(message, "date", None)
        if not isinstance(stamp, (int, float)) or stamp <= 0:
            return None
        age_ms = ((time.time() if now is None else float(now)) - float(stamp)) * 1000
        if 0 <= age_ms <= 7 * 24 * 60 * 60 * 1000:
            return round(age_ms, 3)
    except (AttributeError, TypeError, ValueError, OverflowError):
        pass
    return None
