"""Shared cache metrics and expiry cleanup."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import delete, select

from .db import session_scope
from .models import CacheMetric, PropertyCache


def record_cache_metric(
    bot_id: str,
    *,
    source_id: str = "",
    source_version: str = "",
    operation: str = "",
    hit: int = 0,
    miss: int = 0,
    source_call: int = 0,
    image_bytes: int = 0,
    error: str | None = None,
) -> None:
    """Record aggregate counters; failures in the metrics path never affect a bot."""
    if not bot_id:
        return
    try:
        with session_scope() as db:
            row = db.scalar(select(CacheMetric).where(CacheMetric.bot_id == bot_id))
            if row is None:
                row = CacheMetric(bot_id=bot_id)
                db.add(row)
                db.flush()
            row.source_id = source_id or row.source_id
            row.source_version = source_version or row.source_version
            if operation == "search":
                row.search_hits += hit
                row.search_misses += miss
            elif operation == "code":
                row.code_hits += hit
                row.code_misses += miss
            elif operation == "image":
                row.image_hits += hit
                row.image_misses += miss
            row.source_calls += source_call
            row.image_bytes += max(0, image_bytes)
            if error:
                row.last_error = error
                row.last_error_at = datetime.now(timezone.utc)
            row.updated_at = datetime.now(timezone.utc)
    except Exception:
        return


def clear_property_cache(bot_id: str) -> int:
    if not bot_id:
        return 0
    try:
        with session_scope() as db:
            result = db.execute(delete(PropertyCache).where(PropertyCache.bot_id == bot_id))
            return int(result.rowcount or 0)
    except Exception:
        return 0


def cleanup_expired_property_cache(bot_id: str | None = None) -> int:
    try:
        with session_scope() as db:
            query = delete(PropertyCache).where(PropertyCache.expires_at <= datetime.now(timezone.utc))
            if bot_id:
                query = query.where(PropertyCache.bot_id == bot_id)
            result = db.execute(query)
            return int(result.rowcount or 0)
    except Exception:
        return 0

