"""Safe, database-coordinated refresh of the existing saved-link snapshots."""
from __future__ import annotations

import copy
import json
import os
import secrets
import shutil
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError

from .app_logging import record_log
from .db import session_scope
from .models import BotSearchLink, LinkCacheRefreshState, Tenant
from . import search_link_cache as link_cache


DEFAULT_TIME = "03:30"
DEFAULT_TIMEZONE = "Asia/Tehran"
# Each saved schedule runs twice a day: the configured time and 12 hours later.
SCHEDULE_SLOT_INTERVAL_HOURS = 12
LEASE_SECONDS = max(300, int(os.getenv("SEARCH_LINK_REFRESH_LEASE_SECONDS", "7200")))


@dataclass(frozen=True)
class RefreshResult:
    acquired: bool
    refreshed_count: int = 0
    failed_count: int = 0
    stale_count: int = 0
    error: str | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _valid_time(value: str) -> str:
    try:
        parsed = datetime.strptime(str(value), "%H:%M")
    except ValueError as exc:
        raise ValueError("schedule time must use HH:MM") from exc
    return parsed.strftime("%H:%M")


def _valid_timezone(value: str) -> str:
    try:
        ZoneInfo(str(value))
    except ZoneInfoNotFoundError as exc:
        raise ValueError("unknown timezone") from exc
    return str(value)


def schedule_slots(schedule_time: str) -> list[str]:
    """Return the two daily HH:MM slots for a configured first-run time."""
    first = datetime.strptime(_valid_time(schedule_time or DEFAULT_TIME), "%H:%M")
    second = first + timedelta(hours=SCHEDULE_SLOT_INTERVAL_HOURS)
    return sorted({first.strftime("%H:%M"), second.strftime("%H:%M")})


def ensure_refresh_state() -> None:
    """Create the singleton lazily; tolerate concurrent first callers."""
    try:
        with session_scope() as db:
            if db.get(LinkCacheRefreshState, 1) is None:
                db.add(LinkCacheRefreshState(id=1, enabled=True, schedule_time=DEFAULT_TIME, timezone_name=DEFAULT_TIMEZONE))
    except IntegrityError:
        pass


def refresh_status() -> dict:
    ensure_refresh_state()
    now = _now()
    with session_scope() as db:
        row = db.get(LinkCacheRefreshState, 1)
        lease_end = _aware(row.lease_expires_at) if row else None
        running = bool(row and row.lease_token and lease_end and lease_end > now)
        schedule_time = (row.schedule_time if row else None) or DEFAULT_TIME
        return {
            "enabled": bool(row.enabled),
            "schedule_time": schedule_time,
            "schedule_times": schedule_slots(schedule_time),
            "timezone": row.timezone_name or DEFAULT_TIMEZONE,
            "status": "running" if running else (row.status or "idle"),
            "last_started_at": row.last_started_at.isoformat() if row.last_started_at else None,
            "last_finished_at": row.last_finished_at.isoformat() if row.last_finished_at else None,
            "last_success_at": row.last_success_at.isoformat() if row.last_success_at else None,
            "refreshed_count": int(row.refreshed_count or 0),
            "failed_count": int(row.failed_count or 0),
            "stale_count": int(row.stale_count or 0),
            "duration_ms": int(row.duration_ms or 0),
            "last_error": row.last_error,
        }


def update_schedule(*, enabled: bool, schedule_time: str, timezone_name: str = DEFAULT_TIMEZONE) -> dict:
    schedule_time = _valid_time(schedule_time)
    timezone_name = _valid_timezone(timezone_name)
    ensure_refresh_state()
    with session_scope() as db:
        row = db.get(LinkCacheRefreshState, 1)
        row.enabled = bool(enabled)
        row.schedule_time = schedule_time
        row.timezone_name = timezone_name
    return refresh_status()


def _acquire_lease(token: str) -> bool:
    ensure_refresh_state()
    now = _now()
    with session_scope() as db:
        result = db.execute(
            update(LinkCacheRefreshState)
            .where(
                LinkCacheRefreshState.id == 1,
                or_(
                    LinkCacheRefreshState.lease_token.is_(None),
                    LinkCacheRefreshState.lease_expires_at.is_(None),
                    LinkCacheRefreshState.lease_expires_at <= now,
                ),
            )
            .values(
                lease_token=token,
                lease_expires_at=now + timedelta(seconds=LEASE_SECONDS),
                status="running",
                last_started_at=now,
                last_error=None,
            )
        )
        return result.rowcount == 1


def _heartbeat(token: str) -> bool:
    with session_scope() as db:
        result = db.execute(
            update(LinkCacheRefreshState)
            .where(LinkCacheRefreshState.id == 1, LinkCacheRefreshState.lease_token == token)
            .values(lease_expires_at=_now() + timedelta(seconds=LEASE_SECONDS))
        )
        return result.rowcount == 1


def _eligible_links(bot_id: str | None = None) -> list[tuple[str, str, dict, str]]:
    now = _now()
    with session_scope() as db:
        query = (
            select(BotSearchLink, Tenant)
            .join(Tenant, Tenant.bot_id == BotSearchLink.bot_id)
            .where(
                BotSearchLink.is_active.is_(True),
                Tenant.bot_type == "advisor",
                or_(BotSearchLink.expires_at.is_(None), BotSearchLink.expires_at > now),
            )
            .order_by(BotSearchLink.id)
        )
        if bot_id:
            query = query.where(BotSearchLink.bot_id == bot_id)
        result = []
        for link, tenant in db.execute(query).all():
            try:
                filters = json.loads(link.filters_json or "{}")
            except (TypeError, ValueError):
                filters = {}
            result.append((link.bot_id, link.short_id, filters, tenant.environment))
        return result


def _stage_pages(bot_id: str, filters: dict, environment: str, staging_id: str) -> list[dict]:
    mode = str(filters.get("mode") or "filters")
    pages: list[dict] = []
    # A private cache generation preserves the adapter's tenant/source scoping
    # while ensuring the nightly job actually checks upstream instead of
    # recycling a recently populated interactive cache entry.
    refresh_source = {**link_cache._source(bot_id), "cache_generation": staging_id}
    seen_ids: set[str] = set()
    seen_pages: set[tuple[str, ...]] = set()
    page = 1
    while True:
        status = link_cache.prepare_link_cache(
            bot_id, staging_id, filters, environment, page=page, source_override=refresh_source)
        payload = link_cache._read_json(link_cache._meta_path(bot_id, staging_id, page))
        if not payload or status.get("status") not in {"ready", "ready_empty"}:
            raise RuntimeError(str(status.get("error") or "incomplete source response"))
        if payload.get("temporary_failed_codes"):
            raise RuntimeError("one or more property-code lookups failed temporarily")
        rows = payload.get("rows")
        if not isinstance(rows, list) or any(not isinstance(item, dict) for item in rows):
            raise RuntimeError("invalid source response")
        if mode == "codes":
            pages.append(payload)
            return pages
        unique_rows = []
        identifiers = []
        for item in rows:
            identity = str(item.get("code") or item.get("id") or "").strip()
            if identity:
                if identity in seen_ids:
                    continue
                seen_ids.add(identity)
                identifiers.append(identity)
            unique_rows.append(item)
        fingerprint = tuple(identifiers)
        has_more = link_cache.source_page_has_more(
            payload, page_limit=int(payload.get("limit") or 24), row_count=len(rows))
        source_pagination = payload.get("source_pagination")
        if isinstance(source_pagination, dict):
            source_total_pages = source_pagination.get("total_pages")
            if source_total_pages is not None:
                try:
                    if has_more and page >= int(source_total_pages):
                        raise RuntimeError("pagination metadata contradicts has_more")
                except (TypeError, ValueError):
                    pass
        if has_more and fingerprint and fingerprint in seen_pages:
            raise RuntimeError(f"page {page} repeated an earlier result page")
        if fingerprint:
            seen_pages.add(fingerprint)
        if has_more and not unique_rows:
            raise RuntimeError(f"page {page} made no result progress")
        payload["rows"] = unique_rows
        payload["result_count"] = len(unique_rows)
        payload["has_more"] = has_more
        pages.append(payload)
        if not has_more:
            return pages
        page += 1


def _existing_pages(bot_id: str, short_id: str) -> set[int]:
    directory = link_cache._meta_path(bot_id, short_id, 1).parent
    result: set[int] = set()
    for path in directory.glob("snapshot*.json") if directory.exists() else []:
        if path.name == "snapshot.json":
            result.add(1)
        elif path.stem.startswith("snapshot-page-"):
            try:
                result.add(int(path.stem.rsplit("-", 1)[1]))
            except ValueError:
                pass
    return result


def _publish_pages(bot_id: str, short_id: str, filters: dict, environment: str, staged: list[dict]) -> None:
    """Build a complete generation, then atomically select it with one manifest."""
    now = _now()
    previous_manifest = link_cache._read_json(link_cache._manifest_path(bot_id, short_id)) or {}
    previous_generation = str(previous_manifest.get("generation") or "")
    by_page = {int(item.get("page") or 1): item for item in staged}
    old_pages = _existing_pages(bot_id, short_id)
    terminal = max(by_page)
    total_count = sum(int(item.get("result_count") or 0) for item in staged)
    for page in sorted(old_pages - set(by_page)):
        if page <= terminal:
            continue
        empty = link_cache._state_payload(bot_id, short_id, filters, environment, page, 24)
        empty.update({
            "status": "ready_empty",
            "prepared_at": now.isoformat(),
            "expires_at": (now + timedelta(seconds=link_cache._ttl(link_cache._source(bot_id)))).isoformat(),
            "last_successful_update": now.isoformat(),
            "result_count": 0,
            "has_more": False,
            "pagination_complete": True,
            "total_count": total_count,
            "total_pages": terminal,
            "rows": [],
        })
        by_page[page] = empty
    generation = f"refresh-{int(now.timestamp())}-{secrets.token_hex(6)}"
    generation_dir = link_cache._link_dir(bot_id, short_id) / "generations" / generation
    for page in sorted(by_page):
        source_payload = by_page[page]
        target = link_cache._state_payload(bot_id, short_id, filters, environment, page, int(source_payload.get("limit") or 24))
        for key in (
            "status", "prepared_at", "expires_at", "last_successful_update", "result_count",
            "error", "rows", "mode", "requested_count", "processed_count", "missing_codes",
            "temporary_failed_codes", "has_more", "source_pagination",
        ):
            target[key] = copy.deepcopy(source_payload.get(key))
        target["total_count"] = total_count
        target["total_pages"] = terminal
        target["pagination_complete"] = True
        link_cache._write_json(generation_dir / link_cache._snapshot_filename(page), target)
    link_cache._write_json(link_cache._manifest_path(bot_id, short_id), {
        "generation": generation,
        "published_at": now.isoformat(),
        "page_count": len(by_page),
    })
    # Retain the immediately previous complete generation for recovery while
    # bounding nightly disk growth. Legacy snapshots are never removed here.
    keep = {generation, previous_generation}
    generations_root = link_cache._link_dir(bot_id, short_id) / "generations"
    for old in generations_root.iterdir() if generations_root.exists() else []:
        if old.is_dir() and old.name.startswith("refresh-") and old.name not in keep:
            shutil.rmtree(old, ignore_errors=True)


def _link_still_matches(bot_id: str, short_id: str, filters: dict, environment: str) -> bool:
    """Do not let an in-flight refresh overwrite an edit/deactivation."""
    now = _now()
    with session_scope() as db:
        pair = db.execute(
            select(BotSearchLink, Tenant)
            .join(Tenant, Tenant.bot_id == BotSearchLink.bot_id)
            .where(BotSearchLink.bot_id == bot_id, BotSearchLink.short_id == short_id)
        ).first()
        if not pair:
            return False
        link, tenant = pair
        expires = _aware(link.expires_at)
        try:
            current_filters = json.loads(link.filters_json or "{}")
        except (TypeError, ValueError):
            return False
        return bool(
            link.is_active
            and (expires is None or expires > now)
            and tenant.bot_type == "advisor"
            and tenant.environment == environment
            and current_filters == filters
        )


def _group_links(rows: list[tuple[str, str, dict, str]]) -> list[list[tuple[str, str, dict, str]]]:
    grouped: dict[tuple[str, str, str, str, str], list[tuple[str, str, dict, str]]] = {}
    for item in rows:
        bot_id, _short_id, filters, environment = item
        source = link_cache._source(bot_id)
        key = (
            bot_id,
            environment,
            str(source.get("source_id") or "default"),
            str(source.get("source_version") or "1"),
            link_cache.filter_version(filters),
        )
        grouped.setdefault(key, []).append(item)
    return list(grouped.values())


def run_refresh(*, bot_id: str | None = None, scheduled_date: str | None = None) -> RefreshResult:
    token = secrets.token_hex(24)
    if not _acquire_lease(token):
        return RefreshResult(acquired=False, error="refresh already running")
    started = time.monotonic()
    refreshed = failed = 0
    errors: list[str] = []
    try:
        groups = _group_links(_eligible_links(bot_id))
        for group in groups:
            if not _heartbeat(token):
                raise RuntimeError("refresh lease was lost")
            first_bot, _first_short, filters, environment = group[0]
            staging_id = f"_staging_{token[:12]}_{len(groups)}_{refreshed + failed}"
            try:
                staged = _stage_pages(first_bot, filters, environment, staging_id)
                for target_bot, short_id, target_filters, target_environment in group:
                    try:
                        if not _link_still_matches(target_bot, short_id, target_filters, target_environment):
                            raise RuntimeError("saved link changed while its refresh was in progress")
                        _publish_pages(target_bot, short_id, target_filters, target_environment, staged)
                        refreshed += 1
                    except Exception as exc:
                        failed += 1
                        errors.append(str(exc)[:240])
                        record_log(level="ERROR", category="search_link_cache.nightly", bot_id=target_bot,
                                   message="saved-link publish failed; previous snapshot retained", technical_detail=exc)
            except Exception as exc:
                failed += len(group)
                errors.append(str(exc)[:240])
                record_log(level="ERROR", category="search_link_cache.nightly", bot_id=first_bot,
                           message="saved-link refresh failed; previous snapshot retained", technical_detail=exc)
            finally:
                staging_dir = link_cache._link_dir(first_bot, staging_id)
                if staging_dir.name.startswith("_staging_") and staging_dir.exists():
                    shutil.rmtree(staging_dir, ignore_errors=True)
        stale = 0
        for current_bot, short_id, filters, environment in _eligible_links(bot_id):
            if link_cache.link_status(current_bot, short_id, filters, environment).get("status") not in {"ready", "ready_empty"}:
                stale += 1
        # Active AI Chat CRM campaigns use the same Link Builder cache and the
        # same nightly run/lease; campaigns refresh after saved links.
        try:
            from ai_chat.core.ai_chat_crm_campaigns import refresh_due_campaigns
            campaign_refreshed, campaign_failed, campaign_errors = refresh_due_campaigns(
                heartbeat=lambda: _heartbeat(token))
            refreshed += int(campaign_refreshed or 0)
            failed += int(campaign_failed or 0)
            for item in campaign_errors or []:
                errors.append(str(item)[:240])
        except Exception as exc:
            record_log(level="WARNING", category="search_link_cache.nightly", bot_id=bot_id or "tenant_001",
                       message="campaign nightly refresh skipped", technical_detail=exc)
            errors.append("campaign refresh: " + str(exc)[:200])
        error_text = "; ".join(dict.fromkeys(errors))[:1000] or None
        finished = _now()
        with session_scope() as db:
            db.execute(
                update(LinkCacheRefreshState)
                .where(LinkCacheRefreshState.id == 1, LinkCacheRefreshState.lease_token == token)
                .values(
                    status="failed" if failed else "idle",
                    lease_token=None,
                    lease_expires_at=None,
                    last_finished_at=finished,
                    last_success_at=finished if not failed else LinkCacheRefreshState.last_success_at,
                    last_scheduled_date=scheduled_date if scheduled_date else LinkCacheRefreshState.last_scheduled_date,
                    refreshed_count=refreshed,
                    failed_count=failed,
                    stale_count=stale,
                    duration_ms=int((time.monotonic() - started) * 1000),
                    last_error=error_text,
                )
            )
        return RefreshResult(True, refreshed, failed, stale, error_text)
    except BaseException as exc:
        with session_scope() as db:
            db.execute(
                update(LinkCacheRefreshState)
                .where(LinkCacheRefreshState.id == 1, LinkCacheRefreshState.lease_token == token)
                .values(status="failed", lease_token=None, lease_expires_at=None, last_finished_at=_now(),
                        last_scheduled_date=scheduled_date if scheduled_date else LinkCacheRefreshState.last_scheduled_date,
                        refreshed_count=refreshed, failed_count=max(1, failed),
                        duration_ms=int((time.monotonic() - started) * 1000), last_error=str(exc)[:1000])
            )
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return RefreshResult(True, refreshed, max(1, failed), 0, str(exc)[:1000])


def run_scheduled_if_due(now: datetime | None = None) -> RefreshResult | None:
    ensure_refresh_state()
    with session_scope() as db:
        state = db.get(LinkCacheRefreshState, 1)
        if not state.enabled:
            return None
        zone = ZoneInfo(_valid_timezone(state.timezone_name or DEFAULT_TIMEZONE))
        local_now = (now or _now()).astimezone(zone)
        slots = schedule_slots(state.schedule_time or DEFAULT_TIME)
        local_date = local_now.date().isoformat()
        now_hm = local_now.strftime("%H:%M")
        due_slot = None
        for slot in slots:
            if now_hm >= slot:
                due_slot = slot
        if due_slot is None:
            return None
        if state.last_scheduled_date == local_date:
            # Same calendar day: only a later slot (e.g. 15:30 after 03:30)
            # is still due. last_started_at tells us whether that slot ran.
            started = _aware(state.last_started_at)
            if started is None:
                return None
            started_hm = started.astimezone(zone).strftime("%H:%M")
            if started_hm >= due_slot:
                return None
    return run_refresh(scheduled_date=local_date)
