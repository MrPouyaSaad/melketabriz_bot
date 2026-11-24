"""Safe operational logging for the private superadmin log viewer."""
from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, func, select

from .db import session_scope
from .models import AppLog

_PHONE_RE = re.compile(r"(?<!\d)(?:\+?98|0098|0)?9\d{9}(?!\d)")
_SECRET_RE = re.compile(r"(?i)(bearer\s+|(?:access_)?token\s*[=:]\s*|authorization\s*[=:]\s*|api[_-]?key\s*[=:]\s*|secret\s*[=:]\s*)[^\s,;]+")
_HANDLER_MARK = "advisor24-db-log-handler"


def redact_log_value(value: Any, limit: int = 500) -> str:
    text = str(value or "")
    # Never persist authenticated URLs, raw initData or session cookies in
    # operational logs (including exception strings from HTTP clients).
    text = re.sub(r"https?://[^\s<>\"']+", "[URL]", text, flags=re.I)
    text = re.sub(r"\b\d{5,}:[A-Za-z0-9_-]{12,}", "[BOT_TOKEN]", text)
    text = re.sub(r"(?i)\b(?:launch|init_data|initData|cookie|set-cookie|csrf_token)\b\s*[:=]\s*[^\r\n]+", "[AUTH_REDACTED]", text)
    text = _SECRET_RE.sub(lambda match: f"{match.group(1)}[REDACTED]", text)
    text = _PHONE_RE.sub("[PHONE]", text)
    return text[:limit]


def _retention_days() -> int:
    try:
        return max(1, min(int(os.getenv("LOG_RETENTION_DAYS", "30")), 365))
    except ValueError:
        return 30


def record_log(*, level: str = "INFO", category: str = "runtime", bot_id: str | None = None,
               message: Any = "", technical_detail: Any = "", correlation_id: str | None = None) -> None:
    """Persist one redacted record; logging must never break bot operation."""
    try:
        level = str(level or "INFO").upper()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            level = "INFO"
        with session_scope() as db:
            row = AppLog(
                level=level,
                category=redact_log_value(category, 80),
                bot_id=redact_log_value(bot_id, 80) or None,
                message=redact_log_value(message),
                technical_detail=redact_log_value(technical_detail, 4000) or None,
                correlation_id=redact_log_value(correlation_id, 120) or None,
            )
            db.add(row)
            db.flush()
            # Keep the table bounded without doing a full cleanup on every log.
            if row.id % 100 == 0:
                cutoff = datetime.now(timezone.utc) - timedelta(days=_retention_days())
                db.execute(delete(AppLog).where(AppLog.created_at < cutoff))
                ids = db.scalars(select(AppLog.id).order_by(AppLog.created_at.desc()).offset(20000)).all()
                if ids:
                    db.execute(delete(AppLog).where(AppLog.id.in_(ids)))
    except Exception:
        return


class DatabaseLogHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            record_log(
                level=record.levelname,
                category=getattr(record, "category", record.name),
                bot_id=getattr(record, "bot_id", None) or os.getenv("BOT_RUNTIME_ID"),
                message=record.getMessage(),
                technical_detail=logging.Formatter().formatException(record.exc_info) if record.exc_info else "",
                correlation_id=getattr(record, "correlation_id", None),
            )
        except Exception:
            return


def install_database_logging() -> None:
    root = logging.getLogger()
    if any(getattr(handler, "_advisor24_marker", "") == _HANDLER_MARK for handler in root.handlers):
        return
    handler = DatabaseLogHandler()
    handler._advisor24_marker = _HANDLER_MARK
    handler.setLevel(logging.INFO)
    root.addHandler(handler)


def list_logs(db, *, bot_id: str | None = None, level: str | None = None,
              category: str | None = None, query: str | None = None,
              start: datetime | None = None, end: datetime | None = None,
              page: int = 1, page_size: int = 50) -> tuple[list[AppLog], int]:
    conditions = []
    if bot_id is not None:
        conditions.append(AppLog.bot_id == bot_id)
    if level in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        conditions.append(AppLog.level == level)
    if category:
        conditions.append(AppLog.category == category)
    if query:
        pattern = f"%{query.strip()}%"
        conditions.append(AppLog.message.ilike(pattern) | AppLog.technical_detail.ilike(pattern))
    if start:
        conditions.append(AppLog.created_at >= start)
    if end:
        conditions.append(AppLog.created_at < end)
    total = db.scalar(select(func.count()).select_from(AppLog).where(*conditions)) or 0
    rows = db.scalars(select(AppLog).where(*conditions).order_by(AppLog.created_at.desc()).offset((max(1, page) - 1) * page_size).limit(page_size)).all()
    return rows, total


def log_view(row: AppLog) -> dict[str, Any]:
    return {
        "id": row.id,
        "timestamp": row.created_at.isoformat() if row.created_at else "",
        "level": row.level,
        "category": row.category,
        "bot_id": row.bot_id or "—",
        "message": redact_log_value(row.message),
        "technical_detail": redact_log_value(row.technical_detail, 4000),
        "correlation_id": row.correlation_id or "—",
    }
