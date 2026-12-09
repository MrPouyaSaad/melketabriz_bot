"""Bale deep-links for saved advisor search filters.

The payload is only a short lookup key.  Filter values stay in the database,
are scoped to the runtime bot, and are never copied into the public URL.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from sqlalchemy import select

from core.db import ensure_db_ready, session_scope
from core.models import BotSearchLink, BotSearchLinkEvent, Tenant
from core.search_link_cache import (
    prepared_results,
    prepared_all_results,
    prepare_all_link_pages,
    prepare_link_cache,
)


def runtime_bot_id() -> str:
    return (os.getenv("BOT_RUNTIME_ID") or "tenant_001").strip()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def load_link(short_id: str, bot_id: str | None = None) -> tuple[str, dict | None]:
    """Return (status, link data) without revealing filter storage details."""
    ensure_db_ready()
    short_id = (short_id or "").strip()
    bot_id = (bot_id or runtime_bot_id()).strip()
    if not short_id or len(short_id) > 40:
        return "invalid", None
    with session_scope() as db:
        pair = db.execute(select(BotSearchLink, Tenant).join(
            Tenant, Tenant.bot_id == BotSearchLink.bot_id,
        ).where(
            BotSearchLink.bot_id == bot_id,
            BotSearchLink.short_id == short_id,
        )).first()
        if pair is None:
            return "invalid", None
        row, tenant = pair
        if not row.is_active:
            return "inactive", None
        expires_at = row.expires_at
        if expires_at and expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at and expires_at <= _now():
            return "expired", None
        try:
            filters = json.loads(row.filters_json or "{}")
        except (TypeError, ValueError):
            return "invalid", None
        return "active", {
            "id": row.id,
            "bot_id": row.bot_id,
            "environment": str(tenant.environment or os.getenv("BOT_ENVIRONMENT", "production")),
            "short_id": row.short_id,
            "title": row.title,
            "filters": filters,
        }


def record_link_event(link: dict, event_type: str, user_id: int | str,
                      update_key: str | int | None) -> bool:
    """Insert one event, returning False when this update was already counted."""
    if not link or event_type not in {"entry", "search_success", "visit"}:
        return False
    key = str(update_key or "").strip()
    if not key:
        return False
    ensure_db_ready()
    inserted = False
    with session_scope() as db:
        row = BotSearchLinkEvent(
            bot_id=str(link["bot_id"]),
            link_id=int(link["id"]),
            bale_user_id=str(user_id),
            event_type=event_type,
            update_key=key,
        )
        db.add(row)
        try:
            db.flush()
        except Exception:
            db.rollback()
            return False
        inserted = True
    if inserted and event_type == "entry":
        # Usage metadata is stored beside the immutable prepared snapshot and
        # is intentionally not part of the public URL or event payload.
        try:
            status, _, _ = prepared_results(
                str(link["bot_id"]), str(link["short_id"]),
                link.get("filters") or {}, str(link.get("environment") or os.getenv("BOT_ENVIRONMENT", "production")),
            )
            if status in {"ready", "ready_empty"}:
                return True
        except Exception:
            pass
    return inserted


def get_prepared_link_results(link: dict, page: int = 1) -> tuple[str, list[dict], dict]:
    """Return all prepared filter results on entry, or one explicit later page."""
    bot_id = str(link.get("bot_id") or runtime_bot_id())
    environment = str(link.get("environment") or os.getenv("BOT_ENVIRONMENT", "production"))
    filters = link.get("filters") or {}
    page_number = max(1, int(page or 1))

    if page_number == 1 and str(filters.get("mode") or "filters") != "codes":
        status, _, meta = prepared_results(
            bot_id, str(link.get("short_id") or ""), filters, environment,
            page=1,
        )
        if status in {"ready", "ready_empty"}:
            status, rows, aggregate_meta = prepared_all_results(
                bot_id, str(link.get("short_id") or ""), filters, environment,
            )
            if status in {"ready", "ready_empty"}:
                return status, rows, aggregate_meta

        prepared = prepare_all_link_pages(
            bot_id, str(link.get("short_id") or ""), filters, environment,
        )
        if prepared.get("status") not in {"ready", "ready_empty"}:
            return str(prepared.get("status") or "error"), [], prepared
        status, rows, aggregate_meta = prepared_all_results(
            bot_id, str(link.get("short_id") or ""), filters, environment,
        )
        if status in {"ready", "ready_empty"}:
            return status, rows, aggregate_meta
        return status, [], aggregate_meta or meta

    status, rows, meta = prepared_results(
        bot_id, str(link.get("short_id") or ""), filters, environment, page=page_number,
    )
    if status in {"ready", "ready_empty"}:
        return status, rows, meta
    if str(filters.get("mode") or "filters") == "codes":
        prepared = prepare_link_cache(
            bot_id, str(link.get("short_id") or ""), filters, environment, page=page_number,
        )
    else:
        prepared = prepare_all_link_pages(
            bot_id, str(link.get("short_id") or ""), filters, environment,
        )
    if prepared.get("status") not in {"ready", "ready_empty"}:
        return str(prepared.get("status") or "error"), [], prepared
    status, rows, meta = prepared_results(
        bot_id, str(link.get("short_id") or ""), filters, environment, page=page_number,
    )
    if status in {"ready", "ready_empty"}:
        return status, rows, meta
    return str(prepared.get("status") or status), rows, prepared


def link_error_text(status: str) -> str:
    return {
        "inactive": "این لینک غیرفعال شده. لطفاً از مشاور لینک تازه بگیر.",
        "expired": "اعتبار این لینک تمام شده. لطفاً از مشاور لینک تازه بگیر.",
        "invalid": "این لینک معتبر نیست یا برای این بات ساخته نشده.",
    }.get(status, "این لینک قابل استفاده نیست.")
