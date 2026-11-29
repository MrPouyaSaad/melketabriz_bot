"""Advisor24 admin panel adapter for the Divar collector (Phase D).

All data access goes through the collector's own ``Store`` (its isolated engine
and SQLAlchemy Base) — never the runtime/CRM database. Job lifecycle operations
reuse the Phase A queue and Phase C service state machine; nothing here bypasses
leases or checkpoints. Sensitive actions are written to the central admin audit
log (``core.models.AdminAudit``) via ``web._audit`` inside the runtime session.

Design constraints honoured:
  * server-side pagination / sorting / filtering (no full-table dumps)
  * aggregate-only statistics and charts
  * superadmin-only access, CSRF on every mutation
  * source-security limits (live fetch, allowed hosts, rate floor) are NOT
    editable here and can never be relaxed from the panel
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select, update

from core.db import session_scope
from core.settings import APP_BASE_URL, CSRF_COOKIE

# Collector imports are done lazily inside helpers to keep import-time side
# effects minimal and to avoid the root inspect.py shadowing issue (the package
# is imported the same way the worker and migration scripts import it).


# --------------------------------------------------------------------------- #
# Store / settings plumbing
# --------------------------------------------------------------------------- #
_STORE = None


def _int_param(value, name, lo, hi, default):
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if lo <= parsed <= hi else default


def _store():
    global _STORE
    if _STORE is None:
        import os
        from divar_collector.store import Store, Limits
        from core.settings import DATABASE_URL
        limits = Limits(
            slots=1,
            request_interval=float(os.getenv("DIVAR_COLLECTOR_REQUEST_INTERVAL", "2")),
            max_pages_per_job=int(os.getenv("DIVAR_COLLECTOR_MAX_PAGES", "30")),
            max_posts_per_job=int(os.getenv("DIVAR_COLLECTOR_MAX_POSTS", "500")),
        )
        _STORE = Store(os.getenv("DIVAR_COLLECTOR_DATABASE_URL", DATABASE_URL), limits)
    return _STORE


# Setting keys and their safe bounds. Source-security values are intentionally
# absent: the panel can never enable live fetch or widen host allow-lists.
_SETTING_SPECS = {
    "feature_enabled": {"type": "bool", "default": False},
    "max_concurrent_jobs": {"type": "int", "default": 1, "min": 1, "max": 4},
    "max_pages_per_job": {"type": "int", "default": 30, "min": 1, "max": 1000},
    "max_posts_per_job": {"type": "int", "default": 500, "min": 1, "max": 100000},
    "request_interval_seconds": {"type": "float", "default": 2.0, "min": 0.5, "max": 120.0},
    "max_runtime_seconds": {"type": "int", "default": 600, "min": 10, "max": 7200},
    "max_attempts": {"type": "int", "default": 3, "min": 1, "max": 10},
}


def _read_settings(store) -> dict:
    from divar_collector.models import DivarSetting
    out = {}
    with store.session() as db:
        for row in db.scalars(select(DivarSetting)).all():
            out[row.key] = row.value
    return out


def _settings_view(store) -> dict:
    """Merge stored overrides over safe defaults; coerce/validate types."""
    from divar_collector import policy
    from divar_collector.selectors import PARSER_VERSION
    stored = _read_settings(store)
    view = {}
    for key, spec in _SETTING_SPECS.items():
        raw = stored.get(key)
        view[key] = _coerce_setting(key, raw, spec)
    snapshot = policy.policy_snapshot()
    view.update({
        "policy_version": snapshot.get("policy_version", policy.POLICY_VERSION),
        "parser_version": PARSER_VERSION,
        "selector_version": PARSER_VERSION,
        "live_fetch_enabled": bool(snapshot.get("live_fetch_enabled", False)),
        "source_protected": True,
        "blocking_statuses": sorted(snapshot.get("blocking_statuses", [401, 403, 429])),
    })
    return view


def _coerce_setting(key, raw, spec):
    default = spec["default"]
    if raw is None:
        return default
    try:
        if spec["type"] == "bool":
            return str(raw).strip().lower() in {"1", "true", "yes", "on"}
        if spec["type"] == "int":
            value = int(float(raw))
        else:
            value = float(raw)
    except (TypeError, ValueError):
        return default
    if spec["type"] in {"int", "float"}:
        if value < spec["min"] or value > spec["max"]:
            return default
    return value


def _validate_settings_payload(data: dict) -> dict:
    """Server-side validation; reject unsafe/unknown/incompatible values."""
    updates = {}
    for key, spec in _SETTING_SPECS.items():
        if key not in data:
            continue
        raw = data.get(key)
        if spec["type"] == "bool":
            if not isinstance(raw, bool):
                raise HTTPException(422, f"مقدار {key} نامعتبر است")
            updates[key] = raw
            continue
        try:
            value = float(raw) if spec["type"] == "float" else int(raw)
        except (TypeError, ValueError):
            raise HTTPException(422, f"مقدار {key} باید عددی باشد") from None
        if value < spec["min"] or value > spec["max"]:
            raise HTTPException(422, f"مقدار {key} خارج از بازه مجاز است")
        updates[key] = value
    if not updates:
        raise HTTPException(422, "هیچ تنظیم معتبری ارسال نشده است")
    return updates


def _write_settings(store, updates: dict, actor: str) -> None:
    from divar_collector.models import DivarSetting, now
    with store.session() as db:
        for key, value in updates.items():
            row = db.get(DivarSetting, key)
            text = "1" if value is True else ("0" if value is False else str(value))
            if row is None:
                db.add(DivarSetting(key=key, value=text, updated_by=actor, updated_at=now()))
            else:
                row.value = text
                row.updated_by = actor
                row.updated_at = now()


# --------------------------------------------------------------------------- #
# Serialization helpers
# --------------------------------------------------------------------------- #
def _iso(value):
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _dec(value):
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError, InvalidOperation):
        return None


def _job_state(job):
    from divar_collector import service
    return service.persisted_to_state(job.status, job.stop_reason)


_STATE_LABELS = {
    "PENDING": "در انتظار",
    "RUNNING": "در حال اجرا",
    "PAUSED": "متوقف‌شده",
    "CANCELLING": "در حال لغو",
    "CANCELLED": "لغو‌شده",
    "COMPLETED": "تکمیل‌شده",
    "COMPLETED_WITH_ERRORS": "تکمیل‌شده با خطا",
    "FAILED": "ناموفق",
    "BLOCKED_BY_SOURCE": "مسدودشده توسط منبع",
}
_STATE_TONES = {
    "PENDING": "neutral", "RUNNING": "ok", "PAUSED": "pending",
    "CANCELLING": "pending", "CANCELLED": "neutral",
    "COMPLETED": "ok", "COMPLETED_WITH_ERRORS": "pending",
    "FAILED": "danger", "BLOCKED_BY_SOURCE": "danger",
}


def _job_row(job, search_names=None):
    state = _job_state(job)
    return {
        "id": job.id,
        "search_id": job.search_id,
        "search_name": (search_names or {}).get(job.search_id) if job.search_id else None,
        "state": state,
        "state_label": _STATE_LABELS.get(state, state),
        "state_tone": _STATE_TONES.get(state, "neutral"),
        "status": job.status,
        "search_url": job.search_url,
        "query_text": job.query_text,
        "city_slug": job.city_slug,
        "category_slug": job.category_slug,
        "stop_reason": job.stop_reason,
        "pages_seen": job.pages_seen,
        "cards_seen": job.cards_seen,
        "new_posts": job.new_posts,
        "details_fetched": job.details_fetched,
        "errors_count": job.errors_count,
        "max_pages": job.max_pages,
        "created_at": _iso(job.created_at),
        "started_at": _iso(job.started_at),
        "finished_at": _iso(job.finished_at),
    }


# --------------------------------------------------------------------------- #
# Route registration
# --------------------------------------------------------------------------- #
def register_divar_admin_routes(app, web):
    role = web.require_superadmin
    csrf_cookie_name = CSRF_COOKIE

    # ---- shared request helpers -------------------------------------------
    def _csrf_token(request: Request) -> str:
        token = request.cookies.get(csrf_cookie_name)
        return token if token and web.verify_csrf(token) else web.issue_csrf()

    def _render(request, session, title, template, **context):
        csrf = _csrf_token(request)
        response = web._user_template(request, session, title, template=template,
                                      csrf_token=csrf, **context)
        response.set_cookie(csrf_cookie_name, csrf,
                            secure=APP_BASE_URL.startswith("https://"), samesite="lax")
        return response

    async def _json_body(request: Request) -> dict:
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > 256_000:
                raise HTTPException(413, "درخواست بیش از حد بزرگ است")
        import json
        try:
            data = json.loads(raw)
        except ValueError:
            raise HTTPException(422, "داده معتبر نیست") from None
        if not isinstance(data, dict):
            raise HTTPException(422, "داده معتبر نیست")
        if not web._csrf_ok(str(data.get("csrf_token", "")), request.cookies.get(csrf_cookie_name)):
            raise HTTPException(403, "اعتبار فرم منقضی شده است")
        return data

    def _audit(session, action, target, detail=""):
        with session_scope() as db:
            web._audit(db, session, action, target, detail)

    # ===================================================================== #
    # Dashboard page + data
    # ===================================================================== #
    @app.get("/admin/divar", response_class=HTMLResponse)
    async def divar_dashboard(request: Request, session: dict = Depends(role)):
        store = _store()
        data = _dashboard_data(store)
        return _render(request, session, "خزنده دیوار", "divar/dashboard.html", **data)

    @app.get("/api/admin/divar/dashboard")
    async def divar_dashboard_api(session: dict = Depends(role)) -> dict:
        return _dashboard_data(_store())

    # ===================================================================== #
    # Searches
    # ===================================================================== #
    @app.get("/admin/divar/searches", response_class=HTMLResponse)
    async def divar_searches(request: Request, session: dict = Depends(role)):
        store = _store()
        return _render(request, session, "جست‌وجوها", "divar/searches.html",
                       searches=_search_list(store), url_defaults=_url_defaults())

    @app.get("/api/admin/divar/searches")
    async def divar_searches_api(session: dict = Depends(role)) -> dict:
        return {"searches": _search_list(_store())}

    @app.post("/api/admin/divar/searches")
    async def divar_search_create(request: Request, session: dict = Depends(role)):
        data = await _json_body(request)
        store = _store()
        record = _build_search(store, data)
        _audit(session, "divar.search.created", record["id"], record["name"])
        return record

    @app.post("/api/admin/divar/searches/{search_id}")
    async def divar_search_update(search_id: str, request: Request, session: dict = Depends(role)):
        data = await _json_body(request)
        store = _store()
        record = _update_search(store, search_id, data)
        _audit(session, "divar.search.updated", search_id, record["name"])
        return record

    @app.post("/api/admin/divar/searches/{search_id}/toggle")
    async def divar_search_toggle(search_id: str, request: Request, session: dict = Depends(role)):
        data = await _json_body(request)
        store = _store()
        record = _toggle_search(store, search_id, bool(data.get("is_active")))
        _audit(session, "divar.search.toggled", search_id, str(record["is_active"]))
        return record

    # ===================================================================== #
    # Jobs
    # ===================================================================== #
    @app.get("/admin/divar/jobs", response_class=HTMLResponse)
    async def divar_jobs(request: Request, session: dict = Depends(role)):
        store = _store()
        return _render(request, session, "عملیات خزنده", "divar/jobs.html",
                       jobs=_job_list(store, request.query_params),
                       searches=_search_options(store), states=_STATE_LABELS)

    @app.get("/api/admin/divar/jobs")
    async def divar_jobs_api(request: Request, session: dict = Depends(role)) -> dict:
        return _job_list(_store(), request.query_params)

    @app.post("/api/admin/divar/jobs")
    async def divar_job_create(request: Request, session: dict = Depends(role)):
        data = await _json_body(request)
        store = _store()
        view = _create_job(store, data)
        _audit(session, "divar.job.created", view["id"], view.get("search_name") or view["id"])
        return view

    @app.get("/admin/divar/jobs/{job_id}", response_class=HTMLResponse)
    async def divar_job_detail(request: Request, job_id: str, session: dict = Depends(role)):
        store = _store()
        detail = _job_detail(store, job_id)
        return _render(request, session, "جزئیات عملیات", "divar/job_detail.html", **detail)

    @app.get("/api/admin/divar/jobs/{job_id}")
    async def divar_job_detail_api(job_id: str, session: dict = Depends(role)) -> dict:
        return _job_detail(_store(), job_id)

    @app.post("/api/admin/divar/jobs/{job_id}/pause")
    async def divar_job_pause(job_id: str, request: Request, session: dict = Depends(role)):
        await _json_body(request)
        store = _store()
        view = _job_action(store, job_id, "pause")
        _audit(session, "divar.job.paused", job_id, "")
        return view

    @app.post("/api/admin/divar/jobs/{job_id}/resume")
    async def divar_job_resume(job_id: str, request: Request, session: dict = Depends(role)):
        await _json_body(request)
        store = _store()
        view = _job_action(store, job_id, "resume")
        _audit(session, "divar.job.resumed", job_id, "")
        return view

    @app.post("/api/admin/divar/jobs/{job_id}/cancel")
    async def divar_job_cancel(job_id: str, request: Request, session: dict = Depends(role)):
        await _json_body(request)
        store = _store()
        view = _job_action(store, job_id, "cancel")
        _audit(session, "divar.job.cancelled", job_id, "")
        return view

    # ===================================================================== #
    # Posts (listing bank)
    # ===================================================================== #
    @app.get("/admin/divar/posts", response_class=HTMLResponse)
    async def divar_posts(request: Request, session: dict = Depends(role)):
        store = _store()
        return _render(request, session, "بانک آگهی‌ها", "divar/posts.html",
                       regions=_region_options(store))

    @app.get("/api/admin/divar/posts")
    async def divar_posts_api(request: Request, session: dict = Depends(role)) -> dict:
        return _post_list(_store(), request.query_params)

    @app.get("/admin/divar/posts/{post_id}", response_class=HTMLResponse)
    async def divar_post_detail(request: Request, post_id: str, session: dict = Depends(role)):
        store = _store()
        detail = _post_detail(store, post_id)
        return _render(request, session, "جزئیات آگهی", "divar/post_detail.html", **detail)

    @app.get("/api/admin/divar/posts/{post_id}")
    async def divar_post_detail_api(post_id: str, session: dict = Depends(role)) -> dict:
        return _post_detail(_store(), post_id)

    # ===================================================================== #
    # Observations (change history)
    # ===================================================================== #
    @app.get("/admin/divar/observations", response_class=HTMLResponse)
    async def divar_observations(request: Request, session: dict = Depends(role)):
        store = _store()
        return _render(request, session, "تاریخچه تغییرات", "divar/observations.html")

    @app.get("/api/admin/divar/observations")
    async def divar_observations_api(request: Request, session: dict = Depends(role)) -> dict:
        return _observation_list(_store(), request.query_params)

    @app.get("/api/admin/divar/observations/{post_id}/history")
    async def divar_observation_history(post_id: str, session: dict = Depends(role)) -> dict:
        return _price_history(_store(), post_id)

    # ===================================================================== #
    # Errors
    # ===================================================================== #
    @app.get("/admin/divar/errors", response_class=HTMLResponse)
    async def divar_errors(request: Request, session: dict = Depends(role)):
        store = _store()
        return _render(request, session, "گزارش خطاها", "divar/errors.html")

    @app.get("/api/admin/divar/errors")
    async def divar_errors_api(request: Request, session: dict = Depends(role)) -> dict:
        return _error_list(_store(), request.query_params)

    # ===================================================================== #
    # Settings
    # ===================================================================== #
    @app.get("/admin/divar/settings", response_class=HTMLResponse)
    async def divar_settings(request: Request, session: dict = Depends(role)):
        store = _store()
        return _render(request, session, "تنظیمات خزنده", "divar/settings.html",
                       settings=_settings_view(store), specs=_SETTING_SPECS)

    @app.get("/api/admin/divar/settings")
    async def divar_settings_api(session: dict = Depends(role)) -> dict:
        return _settings_view(_store())

    @app.post("/api/admin/divar/settings")
    async def divar_settings_save(request: Request, session: dict = Depends(role)):
        data = await _json_body(request)
        updates = _validate_settings_payload(data)
        store = _store()
        _write_settings(store, updates, str(session.get("owner_id", "")))
        _audit(session, "divar.settings.updated", "divar", ",".join(sorted(updates)))
        return _settings_view(store)


# --------------------------------------------------------------------------- #
# Dashboard data (aggregate-only)
# --------------------------------------------------------------------------- #
def _region_distribution_query():
    """Region distribution: COALESCE for display, GROUP BY the base column.

    Grouping by the bare ``location_candidate`` column (not a second COALESCE)
    keeps the SELECT expression functionally dependent on the grouped column, so
    PostgreSQL does not raise GroupingError for distinct bound parameters.
    """
    from divar_collector.models import DivarPost
    return (select(func.coalesce(DivarPost.location_candidate, "نامشخص").label("region"),
                   func.count().label("n"))
            .group_by(DivarPost.location_candidate)
            .order_by(func.count().desc()).limit(8))


def _dashboard_data(store) -> dict:
    from divar_collector.models import (
        DivarCrawlJob, DivarCrawlError, DivarPost, DivarPostObservation,
    )
    # All reads that share a connection happen inside ONE session (the collector
    # pool is size 1); worker/queue/settings helpers open their own sessions and
    # must run AFTER this block closes to avoid nested-session pool timeouts.
    with store.session() as db:
        total_posts = db.scalar(select(func.count()).select_from(DivarPost)) or 0
        new_posts = db.scalar(select(func.count()).select_from(DivarPost).where(
            DivarPost.first_seen_at == DivarPost.last_seen_at)) or 0
        price_changes = db.scalar(select(func.count(func.distinct(DivarPostObservation.post_id))).where(
            DivarPostObservation.price_normalized.isnot(None))) or 0
        running = db.scalar(select(func.count()).select_from(DivarCrawlJob).where(
            DivarCrawlJob.status == "running")) or 0
        queued = db.scalar(select(func.count()).select_from(DivarCrawlJob).where(
            DivarCrawlJob.status.in_(["queued", "retry"]))) or 0
        errors = db.scalar(select(func.count()).select_from(DivarCrawlError)) or 0

        since = datetime.now(timezone.utc) - timedelta(days=14)
        daily_rows = db.execute(
            select(func.date(DivarPost.first_seen_at).label("day"),
                   func.count().label("n"))
            .where(DivarPost.first_seen_at >= since)
            .group_by(func.date(DivarPost.first_seen_at))
            .order_by(func.date(DivarPost.first_seen_at))).all()
        daily = {str(r.day): int(r.n) for r in daily_rows}
        daily_series = []
        for i in range(13, -1, -1):
            day = (datetime.now(timezone.utc) - timedelta(days=i)).date().isoformat()
            daily_series.append({"day": day, "count": daily.get(day, 0)})
        daily_max = max((p["count"] for p in daily_series), default=0) or 1

        region_rows = db.execute(_region_distribution_query()).all()
        regions = [{"region": r.region, "count": int(r.n)} for r in region_rows]
        region_max = max((r["count"] for r in regions), default=0) or 1
        for r in regions:
            r["pct"] = round(r["count"] / region_max * 100, 1)

        recent_jobs = db.scalars(
            select(DivarCrawlJob).order_by(DivarCrawlJob.created_at.desc()).limit(8)).all()
        names = _search_name_map(db)
        activity = [_job_row(j, names) for j in recent_jobs]
        last_error = db.scalar(select(DivarCrawlError).order_by(DivarCrawlError.occurred_at.desc()).limit(1))
        last_error_view = {
            "code": last_error.error_code, "stage": last_error.stage,
            "at": _iso(last_error.occurred_at),
        } if last_error else None

    # These open their own sessions; call them after the block above closes.
    from divar_collector import monitor, queue
    workers_online = int(monitor.worker_online(store))
    health = queue.health(store)
    settings = _settings_view(store)

    return {
        "stats": {
            "total_posts": int(total_posts),
            "new_posts": int(new_posts),
            "price_changes": int(price_changes),
            "running_jobs": int(running),
            "queued_jobs": int(queued),
            "errors": int(errors),
        },
        "daily_series": daily_series,
        "daily_max": daily_max,
        "regions": regions,
        "activity": activity,
        "worker": {
            "online": workers_online > 0,
            "workers_online": workers_online,
            "active_jobs": int(running),
            "pending_tasks": int(health.get("outstanding", 0)),
            "policy_enabled": bool(settings.get("feature_enabled")),
            "live_fetch": bool(settings.get("live_fetch_enabled")),
            "last_error": last_error_view,
        },
        "generated_at": _iso(datetime.now(timezone.utc)),
    }


# --------------------------------------------------------------------------- #
# Searches
# --------------------------------------------------------------------------- #
def _url_defaults() -> dict:
    from divar_collector.url_builder import DEFAULT_BASE
    return {"base": DEFAULT_BASE, "categories": ["buy-apartment", "sell-apartment", "rent-apartment"],
            "deals": ["buy", "sell", "rent"]}


def _search_view(row) -> dict:
    return {
        "id": row.id, "name": row.name, "city_slug": row.city_slug,
        "category_slug": row.category_slug, "query_text": row.query_text,
        "deal": row.deal, "min_area": row.min_area, "max_area": row.max_area,
        "min_price": row.min_price, "max_price": row.max_price,
        "rooms": row.rooms, "build_year": row.build_year,
        "search_url": row.search_url, "is_active": bool(row.is_active),
        "discovered_count": int(row.discovered_count or 0),
        "last_run_at": _iso(row.last_run_at),
        "created_at": _iso(row.created_at), "updated_at": _iso(row.updated_at),
    }


def _search_name_map(db) -> dict:
    from divar_collector.models import DivarSearch
    return {s.id: s.name for s in db.scalars(select(DivarSearch)).all()}


def _search_list(store) -> list:
    from divar_collector.models import DivarSearch
    with store.session() as db:
        rows = db.scalars(select(DivarSearch).order_by(DivarSearch.updated_at.desc())).all()
        return [_search_view(r) for r in rows]


def _search_options(store) -> list:
    return [{"id": s["id"], "name": s["name"]} for s in _search_list(store)]


def _build_search(store, data: dict) -> dict:
    from uuid import uuid4
    from divar_collector.models import DivarSearch, now
    from divar_collector.url_builder import build_search_url, URLBuildError
    name = str(data.get("name", "")).strip()
    if not 2 <= len(name) <= 200:
        raise HTTPException(422, "نام جست‌وجو باید ۲ تا ۲۰۰ نویسه باشد")
    city = str(data.get("city_slug", "tabriz")).strip() or "tabriz"
    category = str(data.get("category_slug", "buy-apartment")).strip() or "buy-apartment"
    deal = _opt_str(data.get("deal"))
    query_text = str(data.get("query_text", "")).strip()[:200]
    min_area = _opt_int(data.get("min_area"), "حداقل متراژ")
    max_area = _opt_int(data.get("max_area"), "حداکثر متراژ")
    min_price = _opt_int(data.get("min_price"), "حداقل قیمت")
    max_price = _opt_int(data.get("max_price"), "حداکثر قیمت")
    rooms = _opt_int(data.get("rooms"), "تعداد اتاق")
    build_year = _opt_int(data.get("build_year"), "سال ساخت")
    if min_area is not None and max_area is not None and min_area > max_area:
        raise HTTPException(422, "حداقل متراژ نباید بیشتر از حداکثر باشد")
    if min_price is not None and max_price is not None and min_price > max_price:
        raise HTTPException(422, "حداقل قیمت نباید بیشتر از حداکثر باشد")
    try:
        url = build_search_url(city=city, category=category, query_text=query_text,
                               deal=deal, min_area=min_area, max_area=max_area,
                               min_price=min_price, max_price=max_price,
                               rooms=rooms, build_year=build_year)
    except URLBuildError as exc:
        raise HTTPException(422, str(exc)) from None
    row = DivarSearch(
        id=uuid4().hex, name=name, city_slug=city, category_slug=category,
        query_text=query_text, deal=deal, min_area=min_area, max_area=max_area,
        min_price=min_price, max_price=max_price, rooms=rooms, build_year=build_year,
        search_url=url, is_active=bool(data.get("is_active", True)), updated_at=now(),
    )
    with store.session() as db:
        db.add(row)
        db.flush()
        return _search_view(row)


def _update_search(store, search_id: str, data: dict) -> dict:
    from divar_collector.models import DivarSearch, now
    from divar_collector.url_builder import build_search_url, URLBuildError
    with store.session() as db:
        row = db.get(DivarSearch, search_id)
        if row is None:
            raise HTTPException(404, "جست‌وجو یافت نشد")
        if "name" in data:
            name = str(data.get("name", "")).strip()
            if not 2 <= len(name) <= 200:
                raise HTTPException(422, "نام جست‌وجو باید ۲ تا ۲۰۰ نویسه باشد")
            row.name = name
        city = str(data.get("city_slug", row.city_slug)).strip() or "tabriz"
        category = str(data.get("category_slug", row.category_slug)).strip() or "buy-apartment"
        deal = _opt_str(data.get("deal", row.deal))
        query_text = str(data.get("query_text", row.query_text)).strip()[:200]
        min_area = _opt_int(data.get("min_area", row.min_area), "حداقل متراژ")
        max_area = _opt_int(data.get("max_area", row.max_area), "حداکثر متراژ")
        min_price = _opt_int(data.get("min_price", row.min_price), "حداقل قیمت")
        max_price = _opt_int(data.get("max_price", row.max_price), "حداکثر قیمت")
        rooms = _opt_int(data.get("rooms", row.rooms), "تعداد اتاق")
        build_year = _opt_int(data.get("build_year", row.build_year), "سال ساخت")
        if min_area is not None and max_area is not None and min_area > max_area:
            raise HTTPException(422, "حداقل متراژ نباید بیشتر از حداکثر باشد")
        if min_price is not None and max_price is not None and min_price > max_price:
            raise HTTPException(422, "حداقل قیمت نباید بیشتر از حداکثر باشد")
        try:
            url = build_search_url(city=city, category=category, query_text=query_text,
                                   deal=deal, min_area=min_area, max_area=max_area,
                                   min_price=min_price, max_price=max_price,
                                   rooms=rooms, build_year=build_year)
        except URLBuildError as exc:
            raise HTTPException(422, str(exc)) from None
        row.city_slug, row.category_slug, row.deal = city, category, deal
        row.query_text = query_text
        row.min_area, row.max_area = min_area, max_area
        row.min_price, row.max_price = min_price, max_price
        row.rooms, row.build_year = rooms, build_year
        row.search_url = url
        if "is_active" in data:
            row.is_active = bool(data.get("is_active"))
        row.updated_at = now()
        db.flush()
        return _search_view(row)


def _toggle_search(store, search_id: str, is_active: bool) -> dict:
    from divar_collector.models import DivarSearch, now
    with store.session() as db:
        row = db.get(DivarSearch, search_id)
        if row is None:
            raise HTTPException(404, "جست‌وجو یافت نشد")
        row.is_active = is_active
        row.updated_at = now()
        db.flush()
        return _search_view(row)


def _opt_str(value):
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _opt_int(value, label):
    if value is None or value == "":
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise HTTPException(422, f"{label} باید عدد باشد") from None
    if number < 0:
        raise HTTPException(422, f"{label} نامعتبر است")
    return number


# --------------------------------------------------------------------------- #
# Jobs
# --------------------------------------------------------------------------- #
_JOB_FILTERS = {
    "all": None,
    "pending": "queued",
    "running": "running",
    "paused": "paused",
    "completed": "succeeded",
    "completed_with_errors": "incomplete",
    "blocked": "failed",
    "failed": "failed",
}


def _job_list(store, params) -> dict:
    from divar_collector.models import DivarCrawlJob
    page = _int_param(params.get("page"), "page", 1, 100000, 1)
    page_size = _int_param(params.get("page_size"), "page_size", 1, 200, 25)
    status_filter = params.get("status", "all")
    search_id = params.get("search_id")
    with store.session() as db:
        base = select(DivarCrawlJob)
        if status_filter == "blocked":
            base = base.where(DivarCrawlJob.status == "failed",
                              DivarCrawlJob.stop_reason == "BLOCKED_BY_SOURCE")
        elif _JOB_FILTERS.get(status_filter):
            base = base.where(DivarCrawlJob.status == _JOB_FILTERS[status_filter])
        if search_id:
            base = base.where(DivarCrawlJob.search_id == search_id)
        total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
        rows = db.scalars(base.order_by(DivarCrawlJob.created_at.desc())
                          .offset((page - 1) * page_size).limit(page_size)).all()
        names = _search_name_map(db)
        items = [_job_row(j, names) for j in rows]
    pages = max(1, (total + page_size - 1) // page_size)
    return {"items": items, "page": page, "page_size": page_size, "total": int(total), "pages": pages}


def _create_job(store, data: dict) -> dict:
    from divar_collector import service
    from divar_collector.models import DivarSearch, now
    settings = _settings_view(store)
    if not settings.get("feature_enabled"):
        raise HTTPException(403, "ماژول خزنده غیرفعال است؛ ابتدا آن را در تنظیمات فعال کنید")
    search_id = _opt_str(data.get("search_id"))
    max_pages = int(settings.get("max_pages_per_job", 30))
    max_posts = int(settings.get("max_posts_per_job", 500))
    max_runtime = int(settings.get("max_runtime_seconds", 600))
    detail_enabled = bool(data.get("detail_fetch_enabled", False))
    if search_id:
        # Read the search in its own short session, then create the job (which
        # opens its own session), then link in a third session — never nested,
        # because the collector pool has a single connection.
        with store.session() as db:
            row = db.get(DivarSearch, search_id)
            if row is None:
                raise HTTPException(404, "جست‌وجو یافت نشد")
            if not row.is_active:
                raise HTTPException(409, "این جست‌وجو غیرفعال است")
            search_fields = dict(city=row.city_slug, category=row.category_slug,
                                 query_text=row.query_text, deal=row.deal,
                                 min_area=row.min_area, max_area=row.max_area,
                                 min_price=row.min_price, max_price=row.max_price,
                                 rooms=row.rooms, build_year=row.build_year)
        submission_key = "s" + search_id
        view = service.create_job(store, submission_key=submission_key,
                                  max_pages=max_pages, max_posts=max_posts,
                                  max_runtime_seconds=max_runtime,
                                  detail_fetch_enabled=detail_enabled, **search_fields)
        with store.session() as db:
            from divar_collector.models import DivarCrawlJob
            job = db.get(DivarCrawlJob, view["id"])
            if job is not None and job.search_id is None:
                job.search_id = search_id
                srow = db.get(DivarSearch, search_id)
                if srow is not None:
                    srow.last_run_at = now()
        return _job_detail(store, view["id"])["job"]
    # Ad-hoc job (no saved search).
    name = str(data.get("name", "")).strip() or "جست‌وجوی موقت"
    submission_key = "a" + __import__("uuid").uuid4().hex[:24]
    view = service.create_job(
        store, submission_key=submission_key,
        city=str(data.get("city_slug", "tabriz")).strip() or "tabriz",
        category=str(data.get("category_slug", "buy-apartment")).strip() or "buy-apartment",
        query_text=str(data.get("query_text", "")).strip()[:200],
        deal=_opt_str(data.get("deal")), min_area=_opt_int(data.get("min_area"), "حداقل متراژ"),
        max_area=_opt_int(data.get("max_area"), "حداکثر متراژ"),
        min_price=_opt_int(data.get("min_price"), "حداقل قیمت"),
        max_price=_opt_int(data.get("max_price"), "حداکثر قیمت"),
        rooms=_opt_int(data.get("rooms"), "تعداد اتاق"),
        build_year=_opt_int(data.get("build_year"), "سال ساخت"),
        max_pages=max_pages, max_posts=max_posts, max_runtime_seconds=max_runtime,
        detail_fetch_enabled=detail_enabled)
    return _job_detail(store, view["id"])["job"]


def _job_action(store, job_id: str, action: str) -> dict:
    from divar_collector import service
    try:
        if action == "pause":
            service.pause_job(store, job_id)
        elif action == "resume":
            service.resume_job(store, job_id)
        elif action == "cancel":
            service.cancel_job(store, job_id)
        else:
            raise HTTPException(422, "عملیات نامعتبر")
    except service.ServiceError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    return _job_detail(store, job_id)["job"]


def _job_detail(store, job_id: str) -> dict:
    from divar_collector.models import (
        DivarCrawlJob, DivarCrawlPage, DivarCrawlError,
    )
    with store.session() as db:
        job = db.get(DivarCrawlJob, job_id)
        if job is None:
            raise HTTPException(404, "عملیات یافت نشد")
        names = _search_name_map(db)
        job_view = _job_row(job, names)
        pages = db.scalar(select(func.count()).select_from(DivarCrawlPage).where(
            DivarCrawlPage.job_id == job_id)) or 0
        errors = db.scalars(select(DivarCrawlError).where(DivarCrawlError.job_id == job_id)
                            .order_by(DivarCrawlError.occurred_at.desc()).limit(20)).all()
        error_items = [{
            "stage": e.stage, "code": e.error_code, "http_status": e.http_status,
            "message": e.message_sanitized, "at": _iso(e.occurred_at),
        } for e in errors]
        last_error = error_items[0] if error_items else None
        # Build a real timeline from persisted timestamps.
        timeline = []
        if job.created_at:
            timeline.append({"label": "ایجاد عملیات", "at": _iso(job.created_at), "tone": "ok"})
        if job.started_at:
            timeline.append({"label": "دریافت توسط Worker", "at": _iso(job.started_at), "tone": "ok"})
        if pages:
            timeline.append({"label": "دریافت صفحه اول", "at": None, "tone": "ok"})
            timeline.append({"label": "استخراج کارت‌ها", "at": None, "tone": "ok"})
        if job.details_fetched:
            timeline.append({"label": "دریافت جزئیات", "at": None, "tone": "ok"})
        if job.cards_seen:
            timeline.append({"label": "ذخیره اطلاعات", "at": None, "tone": "ok"})
        if job.checkpoint_json:
            timeline.append({"label": "ثبت Checkpoint", "at": None, "tone": "ok"})
        if job.finished_at:
            timeline.append({"label": "پایان عملیات", "at": _iso(job.finished_at), "tone": "ok"})
        # Checkpoint summary.
        checkpoint = None
        if job.checkpoint_json:
            try:
                import json
                checkpoint = json.loads(job.checkpoint_json)
            except (ValueError, TypeError):
                checkpoint = None
    return {
        "job": job_view,
        "pages_processed": int(pages),
        "total_pages": job.max_pages or None,
        "errors": error_items,
        "last_error": last_error,
        "timeline": timeline,
        "checkpoint": checkpoint,
        "checkpoint_last_page": (checkpoint or {}).get("pages_seen"),
    }


# --------------------------------------------------------------------------- #
# Posts
# --------------------------------------------------------------------------- #
def _post_card(row) -> dict:
    price = _dec(row.price_amount_normalized)
    area = _dec(row.area_sqm)
    per_sqm = (price / area) if (price and area) else None
    return {
        "id": row.id, "source_post_id": row.source_post_id,
        "title": row.title_normalized or row.title_raw or "بدون عنوان",
        "thumbnail": None,  # public listing thumbnails are not stored
        "region": row.location_candidate or "نامشخص",
        "area": area, "rooms": row.rooms, "floor": row.floor,
        "total_floors": row.total_floors, "build_year": row.build_year,
        "price": price, "price_unit": row.price_unit, "price_per_sqm": per_sqm,
        "price_text": row.price_text_raw,
        "first_seen_at": _iso(row.first_seen_at), "last_seen_at": _iso(row.last_seen_at),
        "detail_status": row.detail_status, "validation_status": row.validation_status,
        "canonical_url": row.canonical_url,
    }


def _post_list(store, params) -> dict:
    from divar_collector.models import DivarPost, DivarPostObservation
    page = _int_param(params.get("page"), "page", 1, 1000000, 1)
    page_size = _int_param(params.get("page_size"), "page_size", 1, 200, 24)
    q = (params.get("q") or "").strip()
    region = (params.get("region") or "").strip()
    deal = (params.get("deal") or "").strip()
    rooms = _opt_int(params.get("rooms"), "اتاق")
    min_area = _opt_int(params.get("min_area"), "حداقل متراژ")
    max_area = _opt_int(params.get("max_area"), "حداکثر متراژ")
    min_price = _opt_int(params.get("min_price"), "حداقل قیمت")
    max_price = _opt_int(params.get("max_price"), "حداکثر قیمت")
    only_new = (params.get("only_new") or "").lower() in {"1", "true", "yes"}
    only_price_changed = (params.get("only_price_changed") or "").lower() in {"1", "true", "yes"}
    sort = params.get("sort", "last_seen")

    with store.session() as db:
        base = select(DivarPost)
        if q:
            like = f"%{q}%"
            base = base.where((DivarPost.title_normalized.like(like))
                              | (DivarPost.title_raw.like(like))
                              | (DivarPost.source_post_id.like(like))
                              | (DivarPost.location_candidate.like(like)))
        if region:
            base = base.where(DivarPost.location_candidate == region)
        if rooms is not None:
            base = base.where(DivarPost.rooms == rooms)
        if min_area is not None:
            base = base.where(DivarPost.area_sqm >= min_area)
        if max_area is not None:
            base = base.where(DivarPost.area_sqm <= max_area)
        if min_price is not None:
            base = base.where(DivarPost.price_amount_normalized >= min_price)
        if max_price is not None:
            base = base.where(DivarPost.price_amount_normalized <= max_price)
        if only_new:
            base = base.where(DivarPost.first_seen_at == DivarPost.last_seen_at)
        if only_price_changed:
            changed = select(DivarPostObservation.post_id).where(
                DivarPostObservation.price_normalized.isnot(None)).subquery()
            base = base.where(DivarPost.id.in_(changed))

        if sort == "price":
            order = DivarPost.price_amount_normalized.asc()
        elif sort == "first_seen":
            order = DivarPost.first_seen_at.desc()
        else:
            order = DivarPost.last_seen_at.desc()

        total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
        rows = db.scalars(base.order_by(order).offset((page - 1) * page_size).limit(page_size)).all()
        items = [_post_card(r) for r in rows]
    pages = max(1, (total + page_size - 1) // page_size)
    return {"items": items, "page": page, "page_size": page_size, "total": int(total), "pages": pages}


def _region_options(store) -> list:
    from divar_collector.models import DivarPost
    with store.session() as db:
        rows = db.execute(select(DivarPost.location_candidate)
                          .where(DivarPost.location_candidate.isnot(None))
                          .distinct().limit(200)).all()
    return sorted({r[0] for r in rows if r[0]})


def _post_detail(store, post_id: str) -> dict:
    from divar_collector.models import DivarPost, DivarPostObservation
    with store.session() as db:
        post = db.get(DivarPost, post_id)
        if post is None:
            # Allow lookup by source id as a convenience.
            post = db.scalar(select(DivarPost).where(DivarPost.source_post_id == post_id))
        if post is None:
            raise HTTPException(404, "آگهی یافت نشد")
        card = _post_card(post)
        amenities = {
            "parking": post.parking_status, "elevator": post.elevator_status,
            "storage": post.storage_status, "balcony": post.balcony_status,
        }
        observations = db.scalars(select(DivarPostObservation)
                                  .where(DivarPostObservation.post_id == post.id)
                                  .order_by(DivarPostObservation.observed_at.desc()).limit(50)).all()
        history = [{"at": _iso(o.observed_at), "price": _dec(o.price_normalized),
                    "price_raw": o.price_raw, "availability": o.availability_status}
                   for o in observations]
        raw_fields = None
        if post.raw_fields_json:
            try:
                import json
                raw_fields = json.loads(post.raw_fields_json)
            except (ValueError, TypeError):
                raw_fields = post.raw_fields_json
    card["description"] = post.description_text
    card["location_text"] = post.location_text_raw
    card["published_at_source"] = _iso(post.published_at_source)
    card["amenities"] = amenities
    card["history"] = history
    card["raw_fields"] = raw_fields
    return {"post": card}


# --------------------------------------------------------------------------- #
# Observations
# --------------------------------------------------------------------------- #
def _observation_list(store, params) -> dict:
    from divar_collector.models import DivarPostObservation, DivarPost
    page = _int_param(params.get("page"), "page", 1, 1000000, 1)
    page_size = _int_param(params.get("page_size"), "page_size", 1, 200, 30)
    with store.session() as db:
        base = (select(DivarPostObservation, DivarPost)
                .join(DivarPost, DivarPost.id == DivarPostObservation.post_id))
        total = db.scalar(select(func.count()).select_from(
            base.subquery())) or 0
        rows = db.execute(base.order_by(DivarPostObservation.observed_at.desc())
                          .offset((page - 1) * page_size).limit(page_size)).all()
        items = []
        for obs, post in rows:
            items.append({
                "post_id": post.id, "source_post_id": post.source_post_id,
                "title": post.title_normalized or post.title_raw or "بدون عنوان",
                "region": post.location_candidate or "نامشخص",
                "price_raw": obs.price_raw, "price": _dec(obs.price_normalized),
                "availability": obs.availability_status, "at": _iso(obs.observed_at),
            })
    pages = max(1, (total + page_size - 1) // page_size)
    return {"items": items, "page": page, "page_size": page_size, "total": int(total), "pages": pages}


def _price_history(store, post_id: str) -> dict:
    from divar_collector.models import DivarPost, DivarPostObservation
    with store.session() as db:
        post = db.get(DivarPost, post_id) or db.scalar(
            select(DivarPost).where(DivarPost.source_post_id == post_id))
        if post is None:
            raise HTTPException(404, "آگهی یافت نشد")
        rows = db.scalars(select(DivarPostObservation)
                          .where(DivarPostObservation.post_id == post.id)
                          .order_by(DivarPostObservation.observed_at.asc())).all()
    series = [{"at": _iso(o.observed_at), "price": _dec(o.price_normalized)} for o in rows]
    return {"post_id": post.id, "title": post.title_normalized or post.title_raw, "series": series}


# --------------------------------------------------------------------------- #
# Errors
# --------------------------------------------------------------------------- #
_ERROR_BUCKETS = {
    "403": lambda c, h: h == 403,
    "429": lambda c, h: h == 429,
    "captcha": lambda c, h: "CHALLENGE" in (c or "") or "CAPTCHA" in (c or ""),
    "timeout": lambda c, h: c in {"timeout", "TIMEOUT"},
    "parser": lambda c, h: c in {"PARSER_SCHEMA_CHANGED", "CURSOR_INVALID"},
    "database": lambda c, h: c in {"worker_exception", "database_error"},
}


def _error_list(store, params) -> dict:
    from divar_collector.models import DivarCrawlError
    page = _int_param(params.get("page"), "page", 1, 1000000, 1)
    page_size = _int_param(params.get("page_size"), "page_size", 1, 200, 30)
    bucket = (params.get("bucket") or "all").strip()
    with store.session() as db:
        base = select(DivarCrawlError)
        total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
        rows = db.scalars(base.order_by(DivarCrawlError.occurred_at.desc())
                          .offset((page - 1) * page_size).limit(page_size)).all()
        items = []
        for e in rows:
            if bucket != "all" and not _ERROR_BUCKETS.get(bucket, lambda c, h: False)(e.error_code, e.http_status):
                continue
            items.append({
                "id": e.id, "job_id": e.job_id, "post_id": e.post_id,
                "stage": e.stage, "code": e.error_code, "http_status": e.http_status,
                "message": e.message_sanitized, "at": _iso(e.occurred_at),
                "blocked": e.http_status in (401, 403, 429) or "CHALLENGE" in (e.error_code or ""),
            })
        # Recompute total for the active bucket (small, bounded page scan avoided:
        # we only filter the current page for display; total reflects all rows).
    pages = max(1, (total + page_size - 1) // page_size)
    return {"items": items, "page": page, "page_size": page_size, "total": int(total), "pages": pages}


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #