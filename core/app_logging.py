"""Structured, redacted operational logging backed by the shared AppLog table."""
from __future__ import annotations

import atexit
from contextlib import contextmanager
from contextvars import ContextVar
import logging
import os
import queue
import re
import threading
import time
import traceback
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator
from uuid import uuid4

from sqlalchemy import delete, func, or_, select

from .db import session_scope
from .models import AppLog
from .version import ADVISOR24_VERSION

_PHONE_RE = re.compile(r"(?<!\d)(?:\+?98|0098|0)?9\d{9}(?!\d)")
_SECRET_RE = re.compile(r"(?i)(bearer\s+|(?:access_)?token\s*[=:]\s*|authorization\s*[=:]\s*|api[_-]?key\s*[=:]\s*|secret\s*[=:]\s*)[^\s,;]+")
_PRIVATE_RE = re.compile(r"(?i)\b(?:launch|init_data|initData|cookie|set-cookie|csrf_token|password|encryption_key|authorization|user_id|bale_user_id|chat_id|username|first_name|last_name|name|text|content|message|id)\b\s*[:=]\s*[^\r\n,;&]+")
_HANDLER_MARK = "advisor24-db-log-handler"
def _bounded_env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        return max(minimum, min(int(os.getenv(name, str(default))), maximum))
    except ValueError:
        return default


_QUEUE_MAX = _bounded_env_int("APP_LOG_QUEUE_SIZE", 2048, 100, 20000)
_BATCH_SIZE = _bounded_env_int("APP_LOG_BATCH_SIZE", 100, 10, 500)
_QUEUE: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=_QUEUE_MAX)
_WORKER_LOCK = threading.Lock()
_WORKER: threading.Thread | None = None
_STOP = object()
_SERVICE = "unknown"
_CONTEXT: ContextVar[dict[str, Any]] = ContextVar("advisor24_log_context", default={})
_DROPPED = 0
_DROPPED_LOCK = threading.Lock()


def redact_log_value(value: Any, limit: int = 500) -> str:
    text = str(value or "")
    text = re.sub(r"https?://[^\s<>\"']+", "[URL]", text, flags=re.I)
    text = re.sub(r"\b\d{5,}:[A-Za-z0-9_-]{12,}", "[BOT_TOKEN]", text)
    text = _PRIVATE_RE.sub("[AUTH_REDACTED]", text)
    text = _SECRET_RE.sub(lambda match: f"{match.group(1)}[REDACTED]", text)
    text = _PHONE_RE.sub("[PHONE]", text)
    return text[:limit]


def _retention_days() -> int:
    try:
        return max(1, min(int(os.getenv("LOG_RETENTION_DAYS", "30")), 365))
    except ValueError:
        return 30


def new_correlation_id() -> str:
    return uuid4().hex


@contextmanager
def log_context(*, correlation_id: str | None = None, service: str | None = None) -> Iterator[str]:
    request_id = redact_log_value(correlation_id or new_correlation_id(), 64)
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", request_id):
        request_id = new_correlation_id()
    token = _CONTEXT.set({"correlation_id": request_id, "service": service or _SERVICE})
    try:
        yield request_id
    finally:
        _CONTEXT.reset(token)


def _event(*, level: str, category: str, bot_id: str | None, message: Any,
           technical_detail: Any, correlation_id: str | None, service: str | None,
           component: str | None, error_type: str | None, http_status: int | None,
           duration_ms: float | int | None) -> dict[str, Any]:
    normalized_level = str(level or "INFO").upper()
    if normalized_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        normalized_level = "INFO"
    try:
        status = int(http_status) if http_status is not None else None
        if status is not None and not 100 <= status <= 599:
            status = None
    except (ValueError, TypeError):
        status = None
    try:
        elapsed = max(0, min(int(duration_ms), 86_400_000)) if duration_ms is not None else None
    except (ValueError, TypeError):
        elapsed = None
    return {
        "level": normalized_level,
        "category": redact_log_value(category, 80) or "runtime",
        "service": redact_log_value(service or _CONTEXT.get().get("service") or _SERVICE or "unknown", 32),
        "component": redact_log_value(component or "application", 80),
        "bot_id": redact_log_value(bot_id, 80) or None,
        "message": redact_log_value(message, 500),
        "technical_detail": redact_log_value(technical_detail, 4000) or None,
        "correlation_id": redact_log_value(correlation_id or _CONTEXT.get().get("correlation_id"), 64) or None,
        "error_type": redact_log_value(error_type, 160) or None,
        "http_status": status,
        "release_version": redact_log_value(os.getenv("ADVISOR24_VERSION") or ADVISOR24_VERSION, 100),
        "duration_ms": elapsed,
    }


def _persist_batch(events: list[dict[str, Any]]) -> None:
    if not events:
        return
    try:
        with session_scope() as db:
            rows = [AppLog(**item) for item in events]
            db.add_all(rows)
            db.flush()
            latest_id = rows[-1].id
            if latest_id % 100 < len(rows):
                cutoff = datetime.now(timezone.utc) - timedelta(days=_retention_days())
                db.execute(delete(AppLog).where(AppLog.created_at < cutoff))
                old_ids = db.scalars(select(AppLog.id).order_by(AppLog.created_at.desc()).offset(20000)).all()
                if old_ids:
                    db.execute(delete(AppLog).where(AppLog.id.in_(old_ids)))
    except Exception:
        # Storage failure must never recurse into the logger or break runtime work.
        return


def _writer() -> None:
    while True:
        first = _QUEUE.get()
        if first is _STOP:
            _QUEUE.task_done()
            return
        batch = [first]
        deadline = time.monotonic() + 0.15
        while len(batch) < _BATCH_SIZE:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                batch.append(_QUEUE.get(timeout=remaining))
            except queue.Empty:
                break
        try:
            _persist_batch(batch)
        finally:
            for _item in batch:
                _QUEUE.task_done()


def _ensure_worker() -> None:
    global _WORKER
    with _WORKER_LOCK:
        if _WORKER is None or not _WORKER.is_alive():
            _WORKER = threading.Thread(target=_writer, name="advisor24-app-log-writer", daemon=True)
            _WORKER.start()


def flush_database_logs(timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + max(0.0, timeout)
    while _QUEUE.unfinished_tasks and time.monotonic() < deadline:
        time.sleep(0.01)
    return _QUEUE.unfinished_tasks == 0


def shutdown_database_logs(timeout: float = 2.0) -> bool:
    """Flush and stop the in-process writer for deterministic test teardown.

    Production keeps the writer available for the process lifetime.  Explicit
    callers, such as isolated smoke tests, can use this to ensure no writer
    still owns a database connection before disposing the test engine.
    """
    global _WORKER
    deadline = time.monotonic() + max(0.0, timeout)
    if not flush_database_logs(max(0.0, deadline - time.monotonic())):
        return False
    with _WORKER_LOCK:
        worker = _WORKER
        if worker is None or not worker.is_alive():
            _WORKER = None
            return True
        _QUEUE.put(_STOP)
    worker.join(max(0.0, deadline - time.monotonic()))
    stopped = not worker.is_alive()
    if stopped:
        with _WORKER_LOCK:
            if _WORKER is worker:
                _WORKER = None
    return stopped


def dropped_log_count() -> int:
    with _DROPPED_LOCK:
        return _DROPPED


def safe_traceback_summary(exc_info: Any) -> str:
    if not exc_info or len(exc_info) < 3 or exc_info[0] is None:
        return ""
    error_name = getattr(exc_info[0], "__name__", "Exception")
    frames = traceback.extract_tb(exc_info[2])[-12:]
    locations = " <- ".join(f"{frame.name}:{frame.lineno}" for frame in frames)
    return redact_log_value(f"{error_name}: {locations}", 1200)


def record_log(*, level: str = "INFO", category: str = "runtime", bot_id: str | None = None,
               message: Any = "", technical_detail: Any = "", correlation_id: str | None = None,
               service: str | None = None, component: str | None = None,
               error_type: str | None = None, http_status: int | None = None,
               duration_ms: float | int | None = None, queued: bool = False) -> None:
    event = _event(level=level, category=category, bot_id=bot_id, message=message,
                   technical_detail=technical_detail, correlation_id=correlation_id,
                   service=service, component=component, error_type=error_type,
                   http_status=http_status, duration_ms=duration_ms)
    if queued:
        global _DROPPED
        _ensure_worker()
        try:
            _QUEUE.put_nowait(event)
        except queue.Full:
            with _DROPPED_LOCK:
                _DROPPED += 1
        return
    _persist_batch([event])


class DatabaseLogHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            detail = safe_traceback_summary(record.exc_info)
            record_log(
                level=record.levelname,
                category=getattr(record, "category", record.name),
                bot_id=getattr(record, "bot_id", None) or os.getenv("BOT_RUNTIME_ID"),
                message=f"{record.levelname} event from {record.name}",
                technical_detail=detail,
                correlation_id=getattr(record, "correlation_id", None),
                component=record.name,
                error_type=type(record.exc_info[1]).__name__ if record.exc_info and record.exc_info[1] else None,
                queued=True,
            )
        except Exception:
            return


def install_database_logging(service: str | None = None) -> None:
    global _SERVICE
    _SERVICE = redact_log_value(service or os.getenv("ADVISOR24_SERVICE") or "unknown", 32)
    _ensure_worker()
    root = logging.getLogger()
    if any(getattr(handler, "_advisor24_marker", "") == _HANDLER_MARK for handler in root.handlers):
        return
    handler = DatabaseLogHandler()
    handler._advisor24_marker = _HANDLER_MARK
    handler.setLevel(logging.WARNING)
    root.addHandler(handler)


def list_logs(db, *, bot_id: str | None = None, level: str | None = None,
              category: str | None = None, query: str | None = None,
              start: datetime | None = None, end: datetime | None = None,
              page: int = 1, page_size: int = 50, service: str | None = None,
              component: str | None = None, correlation_id: str | None = None,
              http_status: int | None = None, error_type: str | None = None) -> tuple[list[AppLog], int]:
    conditions = []
    if bot_id is not None:
        conditions.append(AppLog.bot_id == bot_id)
    if level in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        conditions.append(AppLog.level == level)
    if category:
        conditions.append(AppLog.category == category)
    if service:
        conditions.append(AppLog.service == service)
    if component:
        conditions.append(AppLog.component.ilike(f"%{component[:80]}%"))
    if correlation_id:
        conditions.append(AppLog.correlation_id == correlation_id[:64])
    if http_status:
        conditions.append(AppLog.http_status == http_status)
    if error_type:
        conditions.append(AppLog.error_type.ilike(f"%{error_type[:160]}%"))
    if query:
        pattern = f"%{query.strip()[:120]}%"
        conditions.append(or_(AppLog.message.ilike(pattern), AppLog.technical_detail.ilike(pattern)))
    if start:
        conditions.append(AppLog.created_at >= start)
    if end:
        conditions.append(AppLog.created_at < end)
    page = max(1, page)
    page_size = min(100, max(10, page_size))
    total = db.scalar(select(func.count()).select_from(AppLog).where(*conditions)) or 0
    rows = db.scalars(select(AppLog).where(*conditions).order_by(AppLog.created_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return rows, total


def log_view(row: AppLog) -> dict[str, Any]:
    return {
        "id": row.id,
        "timestamp": row.created_at.isoformat() if row.created_at else "",
        "level": row.level,
        "category": row.category,
        "service": row.service,
        "component": row.component,
        "bot_id": row.bot_id or "—",
        "message": redact_log_value(row.message),
        "technical_detail": redact_log_value(row.technical_detail, 4000),
        "correlation_id": row.correlation_id or "—",
        "error_type": row.error_type or "",
        "http_status": row.http_status,
        "release_version": row.release_version,
        "duration_ms": row.duration_ms,
    }


atexit.register(flush_database_logs, 2.0)
