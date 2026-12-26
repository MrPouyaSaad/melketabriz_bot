from __future__ import annotations

import html
import hashlib
import json
import os
import re
import secrets
import shutil
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated
from urllib.parse import quote, urlsplit

from fastapi import Cookie, Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware
import requests
from sqlalchemy import and_, func, select
from sqlalchemy.exc import IntegrityError

from core.db import init_db, session_scope
from core.app_logging import install_database_logging, list_logs, log_context, log_view, new_correlation_id, record_log, redact_log_value, safe_traceback_summary
from core.web_observability import PERMISSIONS_POLICY, error_response, log_ai_chat_request
from core.version import ADVISOR24_VERSION
from core.user_directory import backfill_users, contact_coverage_summary, interaction_count, list_users, list_unmatched_contacts, normalize_digits, owner_candidates, user_detail, user_events
from core.area_source import AreaSourceError, area_options_for_bot, validate_source_area_ids
from core.bale import BotVerification, default_client_factory, verify_token
from core.models import AdminAudit, AppLog, BaleBotIdentity, BaleOwnerIdentity, AIChatAdvisor, AIChatReporterAdmin, AIChatReporterChallenge, BotSearchLink, BotSearchLinkEvent, BotUser, ButtonClick, CacheMetric, CentralUser, DiscountCode, Event, Lead, Owner, PropertyCache, Receipt, ReporterBot, ReporterDeliveryLog, ReporterRecipient, ReporterRecipientDelivery, RegionGroup, SalesActivationInvite, SalesMenuButton, SalesMenuRevision, SalesMessage, SalesMessageRevision, SalesSetting, SubscriptionHistory, SupportTicket, Tenant, RuntimeCommand, Order, Subscription, Plan
from core.feature_flags import FEATURES, FEATURE_BY_KEY, feature_states, set_feature
from core.cache import clear_property_cache
from core.property_sources import default_source_config, normalize_source_config, read_source_config, source_config_path, write_source_config
from core.search_link_cache import link_status, mark_link_preparing
from core.search_link_refresh import refresh_status, run_refresh, update_schedule
from core import management
from core.runtime import create_command
from core.reporter import deliver_report, reporter_view
from core import reporter_control as rc
from core.reporter_admin import backup_reporter_database, known_reporter_fixture_ids, lock_central_reporter, reset_central_reporter
from core.security import decrypt_ai_chat_reporter_token, decrypt_token, encrypt_ai_chat_reporter_token, encrypt_token, hash_password, issue_csrf, issue_session, read_session, revoke_session, verify_csrf, verify_password
from ai_chat.core.ai_chat_advisors import approve_advisor
from core.settings import ADMIN_LOGIN_PATH, APP_BASE_URL, AUTO_SCHEMA, CSRF_COOKIE, LOCAL_MINIAPP_MOCKS, MINIAPP_BASE_URL, SESSION_COOKIE, SESSION_TTL_SECONDS, REMEMBER_SESSION_TTL_SECONDS
from core.tenant_dimensions import normalize_tenant_dimensions
from bot.areas import AREAS_GROUPS
from ai_chat.web.ai_chat_routes import router as ai_chat_router

app = FastAPI(title="Advisor24 platform")
app.include_router(ai_chat_router)
_panel_host = urlsplit(APP_BASE_URL).hostname or "127.0.0.1"
_trusted_hosts = [host.strip() for host in os.getenv("PANEL_TRUSTED_HOSTS", _panel_host).split(",") if host.strip()]
_miniapp_host = urlsplit(MINIAPP_BASE_URL).hostname
if _miniapp_host and _miniapp_host not in _trusted_hosts:
    _trusted_hosts.append(_miniapp_host)
if not APP_BASE_URL.startswith("https://"):
    _trusted_hosts += ["127.0.0.1", "localhost", "testserver"]
app.add_middleware(TrustedHostMiddleware, allowed_hosts=_trusted_hosts, www_redirect=False)
TEMPLATES = Jinja2Templates(directory=str(Path(__file__).resolve().parent / "templates"))
_AI_CHAT_TEMPLATES_ROOT = Path(__file__).resolve().parents[2] / "ai_chat" / "web" / "templates"
if str(_AI_CHAT_TEMPLATES_ROOT) not in [str(p) for p in TEMPLATES.env.loader.searchpath]:
    TEMPLATES.env.loader.searchpath.append(str(_AI_CHAT_TEMPLATES_ROOT))
_STATIC_ROOT = Path(__file__).resolve().parent / "static"
_AI_CHAT_STATIC_ROOT = Path(__file__).resolve().parents[2] / "ai_chat" / "web" / "static"


def _ai_chat_asset_route(rel: str, media_type: str):
    def _serve_ai_chat_asset() -> FileResponse:
        return FileResponse(_AI_CHAT_STATIC_ROOT / rel, media_type=media_type)
    return _serve_ai_chat_asset


for _asset_rel, _media_type in (
    ("css/ai-chat.css", "text/css"),
    ("css/campaign-public.css", "text/css"),
    ("js/ai-chat.js", "text/javascript"),
    ("js/campaign-public.js", "text/javascript"),
    ("js/html2canvas.min.js", "text/javascript"),
):
    app.add_api_route(f"/static/{_asset_rel}", _ai_chat_asset_route(_asset_rel, _media_type),
                      methods=["GET"], include_in_schema=False)
_WEB_IMAGES_ROOT = Path(__file__).resolve().parents[2] / "assets" / "images" / "web"
if (_WEB_IMAGES_ROOT / "media").is_dir():
    app.mount("/static/media", StaticFiles(directory=str(_WEB_IMAGES_ROOT / "media")), name="static-media")
if (_WEB_IMAGES_ROOT / "pwa").is_dir():
    app.mount("/static/pwa", StaticFiles(directory=str(_WEB_IMAGES_ROOT / "pwa")), name="static-pwa")
app.mount("/static", StaticFiles(directory=str(_STATIC_ROOT)), name="static")


@app.exception_handler(RequestValidationError)
async def safe_login_validation(request: Request, exc: RequestValidationError):
    if request.url.path in {ADMIN_LOGIN_PATH, "/api/login"}:
        # Pydantic's default error includes input values, including passwords.
        return JSONResponse({"detail": "نام کاربری یا رمز عبور معتبر نیست"}, status_code=422)
    return await request_validation_exception_handler(request, exc)


@app.get("/sw.js", include_in_schema=False)
async def service_worker() -> Response:
    source = """const CACHE='advisor24-static-v4';
self.addEventListener('install', event => { event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(['/static/manifest.webmanifest','/static/css/app.css','/static/css/design.css','/static/css/brand.css?v=20261207-1','/static/css/public.css?v=20261207','/static/css/landing.css?v=20261207','/static/fonts/Vazirmatn.woff2','/static/media/logo.jpg','/static/pwa/icon-192.png','/static/pwa/icon-512.png']))); self.skipWaiting(); });
self.addEventListener('activate', event => { event.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(key => key !== CACHE).map(key => caches.delete(key))))); self.clients.claim(); });
self.addEventListener('fetch', event => {
  const request = event.request;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith('/api/') || url.pathname.startsWith('/admin') || url.pathname === '/sw.js') return;
  if (url.pathname.startsWith('/static/') || url.pathname === '/manifest.webmanifest') {
    event.respondWith(caches.match(request).then(cached => {
      if (cached) return cached;
      return fetch(request).then(response => {
        if (response && response.ok && response.type === 'basic') {
          const copy = response.clone();
          event.waitUntil(caches.open(CACHE).then(cache => cache.put(request, copy)).catch(() => {}));
        }
        return response;
      });
    }).catch(() => caches.match('/static/media/logo.jpg')));
  }
});"""
    return Response(content=source, media_type="application/javascript", headers={"Cache-Control": "no-cache"})


PRIVATE_MEDIA_DIR = Path(__file__).resolve().parent / "private_media"
RECEIPT_STORAGE_ROOT = Path(os.getenv("RECEIPT_STORAGE_ROOT", str(Path(__file__).resolve().parents[2] / "runtime_data")))
if not RECEIPT_STORAGE_ROOT.is_absolute():
    RECEIPT_STORAGE_ROOT = Path(__file__).resolve().parents[2] / RECEIPT_STORAGE_ROOT


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=160)
    password: str = Field(min_length=1, max_length=300)
    remember_me: bool = False


class TenantRequest(BaseModel):
    bot_id: str = Field(min_length=3, max_length=80, pattern=r"^[a-zA-Z0-9_-]+$")
    display_name: str = Field(min_length=1, max_length=200)
    token: str = Field(min_length=1, max_length=500)
    owner_id: int | None = None
    csrf_token: str = Field(default="", max_length=256)


SUPPORTED_DEED_TYPES = {"sixdong": "شش‌دانگ"}


class SearchLinkRequest(BaseModel):
    csrf_token: str = Field(min_length=1)
    title: str = Field(min_length=1, max_length=200)
    version: int | None = Field(default=None, ge=1)
    mode: str = Field(default="filters", max_length=20)
    codes: list[str] = Field(default_factory=list, max_length=5000)
    trade: str | None = None
    ptype: str | None = None
    area_ids: list[str] = Field(default_factory=list)
    # Kept only so links created by the previous Clean build remain readable.
    area_group_ids: list[int] = Field(default_factory=list)
    # True means area_ids is the final resolved snapshot. This prevents a
    # later group edit from changing an already saved link.
    area_ids_explicit: bool = False
    area_all_selected: bool = False
    price_min: int | None = Field(default=None, ge=0)
    price_max: int | None = Field(default=None, ge=0)
    space_min: int | None = Field(default=None, ge=0)
    space_max: int | None = Field(default=None, ge=0)
    floor_min: int | None = Field(default=None, ge=0)
    floor_max: int | None = Field(default=None, ge=0)
    rooms_min: int | None = Field(default=None, ge=0)
    rooms_max: int | None = Field(default=None, ge=0)
    total_floors_min: int | None = Field(default=None, ge=0)
    total_floors_max: int | None = Field(default=None, ge=0)
    units_min: int | None = Field(default=None, ge=0)
    units_max: int | None = Field(default=None, ge=0)
    construct_types: list[str] = Field(default_factory=list)
    deed_types: list[str] = Field(default_factory=list)
    elevator: bool | None = None
    parking: bool | None = None
    warehouse: bool | None = None
    installation: bool | None = None
    luxury: bool | None = None
    ocasion: bool | None = None
    urgent: bool | None = None
    expires_at: datetime | None = None


class ReporterRecipientRequest(BaseModel):
    csrf_token: str = Field(min_length=1)
    destination_type: str = Field(pattern=r"^(private_user|group|channel)$")
    display_name: str = Field(default="", max_length=240)
    chat_id: str = Field(min_length=1, max_length=100)
    bale_user_id: str | None = Field(default=None, max_length=100)
    consultation_enabled: bool = True
    visit_enabled: bool = True


BUILTIN_BOTS = {
    "tenant_001": ("بات مشاور ملک تبریز", "advisor", "production", "external"),
    "sales_bot": ("بات فروش مشاور ۲۴", "sales", "production", "central"),
    "test_bot": ("بات تست مشاور", "advisor", "test", "central"),
    "test_sales_bot": ("بات تست فروش مشاور ۲۴", "sales", "test", "central"),
}

SALES_MESSAGE_DEFAULTS = {
    "welcome": ("خوش‌آمد", "🏡 مشاور ۲۴؛ دستیار اختصاصی املاک تو در بله\n\nبا یک اشتراک، برای مشتری‌هات یک دستیار هوشمند با نام و شمارهٔ خودت راه می‌اندازی؛ لینکش را برایشان می‌فرستی تا هر زمان خواستند:\n🔎 ملک مناسب را جست‌وجو کنند،\n🔢 کد آگهی را استعلام بگیرند،\n📋 جزئیات فایل را ببینند،\n📅 درخواست بازدید ثبت کنند،\n📞 و مستقیم با خودت تماس بگیرند.\n\nاینجا فقط یک منوی ساده تحویل نمی‌گیری؛ یک مسیر آماده برای تبدیل جست‌وجوی مشتری به گفت‌وگوی واقعی با مشاور داری. از خرید اشتراک تا راه‌اندازی بات اختصاصی، مرحله‌به‌مرحله همراهت هستیم.\n\nبرای شروع، «🛒 خرید اشتراک» را بزن یا اول «✨ معرفی سرویس» را ببین.", ["user_name", "bot_username"]),
    "intro": ("معرفی سرویس", "🏡 مشتری‌هات، دستیار اختصاصی تو رو در بله دارن\n\nبا مشاور ۲۴، یک دستیار املاک با نام و شمارهٔ خودت راه می‌اندازی. لینک اختصاصی‌ات رو برای مشتری بفرست تا هر وقت خواست، ملک مناسبش رو جست‌وجو کنه، با کد آگهی مشخصات فایل رو ببینه یا درخواست بازدید ثبت کنه.\n\n📲 وقتی مشتری ملکی رو می‌پسنده، راه تماس با تو رو همون‌جا می‌بینه. تو هم می‌تونی گفت‌وگو رو از جایی ادامه بدی که مشتری ملک موردنظرش رو پیدا کرده.\n\nبرای شروع، روی «🛒 خرید اشتراک» بزن و مدت دلخواهت رو انتخاب کن.", []),
    "demo": ("دمو", "دموی آزمایشی: مشتری از بات شما جستجو می‌کند، کد آگهی را استعلام می‌گیرد و درخواست بازدید ثبت می‌کند.", []),
    "faq": ("پرسش‌های متداول", "پرسش‌های متداول را از پشتیبانی بپرسید.", []),
    "support": ("پشتیبانی", "پیام خود را برای پشتیبانی بفرستید؛ تیم ما پاسخ می‌دهد.", ["user_name", "order_id"]),
    "order_summary": ("صورت‌حساب", "🧾 صورت‌حساب مشاور ۲۴\n━━━━━━━━━━━━━━\n📦 پلن: {plan_name}\n🗓 مدت: {duration_days}\n💰 مبلغ اشتراک: {base_amount} تومان\n🏷 تخفیف: {discount_amount} تومان\n💳 مبلغ قابل پرداخت: {final_amount} تومان\n🔖 شماره سفارش: {order_id}", ["order_id", "plan_name", "final_amount", "base_amount", "discount_amount", "duration_days"]),
    "receipt_received": ("رسید دریافت شد", "🧾 رسید دریافت شد و در انتظار بررسیه", []),
    "payment_approved": ("پرداخت تأیید شد", "✅ پرداختت تأیید شد. حالا دستیار اختصاصی‌ات رو راه می‌اندازیم", ["order_id"]),
    "payment_rejected": ("پرداخت رد شد", "رسید سفارش {order_id} رد شد. دلیل: {reason}", ["order_id", "reason"]),
    "token_pending": ("راهنمای ثبت توکن", "✅ پرداختت تأیید شد.\n\nبرای ساخت بات اختصاصی:\n۱) بات سازندهٔ بله را باز کن.\n۲) ساخت بات جدید را بزن.\n۳) نام و نام کاربری بات را انتخاب کن.\n۴) توکن را کپی کن و فقط در لینک امن زیر وارد کن.\n\n🔐 ما توکن خام تو را در پنل یا چت نمی‌بینیم و قابل برداشتن نیست؛ سرور فقط برای بررسی هویت از آن استفاده می‌کند و بعد آن را رمزنگاری می‌کند.\n\nتوکن را در چت بله یا برای هیچ‌کس ارسال نکن.", []),
    "ready": ("بات آماده شد", "✅ بات اختصاصی‌ات فعال شد.\n\n🔗 لینک بات: {bot_link}\n\nروی لینک بزن و /start را بفرست.\n\nاگر خواستی نام، عکس یا توضیحات بات را عوض کنی، بات سازندهٔ بله را باز کن و گزینهٔ تغییر نام، تغییر تصویر یا توضیحات بات را بزن.\n\nℹ️ متن خوش‌آمدی که مشتری بعد از /start می‌بیند از سرویس مشاور ۲۴ می‌آید؛ برای تغییر آن از پشتیبانی پیام بده.", ["bot_link"]),
    "error": ("خطا", "در پردازش درخواست خطایی رخ داد. دوباره تلاش کنید یا با پشتیبانی تماس بگیرید.", []),
}

SALES_MENU_DEFAULTS = [
    ("buy", "🛒 خرید اشتراک", "buy", "buy", 1, 1),
    ("renew", "🔄 تمدید اشتراک", "renew", "renew", 2, 1),
    ("status", "📦 پیگیری سفارش", "status", "status", 2, 2),
    ("intro", "✨ معرفی سرویس", "intro", "text", 3, 1),
    ("support", "💬 پشتیبانی", "support", "support", 3, 2),
]


def _ensure_sales_content(db, environment: str) -> None:
    for key, (title, text, variables) in SALES_MESSAGE_DEFAULTS.items():
        row = db.scalar(select(SalesMessage).where(SalesMessage.environment == environment, SalesMessage.message_key == key))
        if row is None:
            db.add(SalesMessage(environment=environment, message_key=key, title=title, draft_text=text, published_text=text, allowed_variables_json=json.dumps(variables), published_at=datetime.now(timezone.utc)))
        elif row.published_text and row.published_at is None:
            row.published_at = datetime.now(timezone.utc)
        elif key == "order_summary":
            # Migrate the original built-in receipt text once; an admin-edited
            # copy is left untouched while its variable allow-list is kept
            # compatible with the current invoice.
            old_prefix = "سفارش {order_id}"
            if row.published_text.startswith(old_prefix) and "تصویر رسید" in row.published_text:
                row.draft_text = text
                row.published_text = text
            row.allowed_variables_json = json.dumps(variables)
        elif key == "welcome" and row.published_text in {"سلام! به بات فروش مشاور ۲۴ خوش آمدید.", "سلام! به بات فروش مشاور ۲۴ خوش آمدید. از منوی زیر معرفی، دمو، پلن، خرید یا پشتیبانی را انتخاب کنید."}:
            row.draft_text = text
            row.published_text = text
            row.allowed_variables_json = json.dumps(variables)
        elif key == "receipt_received" and (row.published_text.startswith("رسید سفارش {order_id} دریافت شد") or row.published_text.startswith("🧾 رسید سفارش {order_id} دریافت شد")):
            row.draft_text = text
            row.published_text = text
            row.allowed_variables_json = json.dumps(variables)
        elif key == "intro" and row.published_text.startswith("با مشاور ۲۴ می‌توانید"):
            row.draft_text = text
            row.published_text = text
        elif key == "payment_approved" and row.published_text.startswith("پرداخت سفارش {order_id}"):
            row.draft_text = text
            row.published_text = text
            row.allowed_variables_json = json.dumps(variables)
        elif key == "token_pending" and (
            row.published_text.strip().startswith("اشتراک فعال شد") or
            "توکن بات اختصاصی را از مسیر امن" in row.published_text
        ):
            row.draft_text = text
            row.published_text = text
            row.allowed_variables_json = json.dumps(variables)
        elif key == "ready" and row.published_text.strip() == "بات اختصاصی شما آماده شد: {bot_link}":
            row.draft_text = text
            row.published_text = text
            row.allowed_variables_json = json.dumps(variables)
    existing = {row.button_key: row for row in db.scalars(select(SalesMenuButton).where(SalesMenuButton.environment == environment, SalesMenuButton.deleted_at.is_(None))).all()}
    for obsolete in (existing.get("demo"), existing.get("plans")):
        if obsolete:
            obsolete.is_active = False
            obsolete.is_published = False
    for key, title, target_value, target, row_number, position in SALES_MENU_DEFAULTS:
        row = existing.get(key)
        if row is None:
            db.add(SalesMenuButton(environment=environment, button_key=key, title=title, target=target, target_value=target_value, row=row_number, position=position, is_published=True))
        elif row.title in {"معرفی سرویس", "خرید اشتراک", "تمدید اشتراک", "پیگیری سفارش", "پشتیبانی"} or row.title == title:
            row.title, row.target, row.target_value = title, target, target_value
            row.row, row.position = row_number, position
            row.is_active = True
            row.is_published = True
    db.flush()


def _sales_text(db, environment: str, key: str, values: dict | None = None) -> str:
    _ensure_sales_content(db, environment)
    row = db.scalar(select(SalesMessage).where(SalesMessage.environment == environment, SalesMessage.message_key == key))
    text = row.published_text if row and row.published_text else SALES_MESSAGE_DEFAULTS.get(key, ("", "", []))[1]
    values = values or {}
    allowed = set(json.loads(row.allowed_variables_json or "[]")) if row else set()
    safe_values = {name: str(value) for name, value in values.items() if name in allowed}
    for name in allowed:
        safe_values.setdefault(name, "—")
    try:
        return text.format_map(safe_values)
    except (KeyError, ValueError):
        return text


def _sales_bot_return_url(db, environment: str) -> str:
    """Return the public Bale link for the sales bot in the invite's environment."""
    bot_id = "sales_bot" if environment == "production" else "test_sales_bot"
    tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
    identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id)) if tenant else None
    config = _tenant_config(tenant) if tenant else {}
    username = str(config.get("bale_username") or (identity.username if identity else "")).strip().lstrip("@")
    return f"https://ble.ir/{username}" if username else "/"


@app.on_event("startup")
async def startup() -> None:
    init_db()
    install_database_logging("web")
    if AUTO_SCHEMA:
        normalize_tenant_dimensions()
        with session_scope() as db:
            backfill_users(db)
            _ensure_sales_content(db, "test")
            _ensure_sales_content(db, "production")


def current_session(session_cookie: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None) -> dict:
    data = read_session(session_cookie)
    if not data:
        raise HTTPException(status_code=401, detail="login required")
    try:
        owner_id = int(data["owner_id"])
    except (ValueError, KeyError, TypeError):
        raise HTTPException(status_code=401, detail="invalid session")
    with session_scope() as db:
        owner = db.get(Owner, owner_id)
        if owner is None or not owner.is_active or owner.role in {"dot_ceo", "dot_filing", "dot_member"}:
            raise HTTPException(status_code=401, detail="account unavailable")
        data["role"] = owner.role
    return data


@app.exception_handler(HTTPException)
async def ai_chat_http_error_envelope(request: Request, exc: HTTPException):
    """Preserve ``detail`` on /ai-chat* errors and add ``error{code,request_id}``."""
    if request.url.path.startswith("/ai-chat"):
        return error_response(request, exc)
    from fastapi.exception_handlers import http_exception_handler
    return await http_exception_handler(request, exc)


@app.middleware("http")
async def operational_observability(request: Request, call_next):
    supplied_id = request.headers.get("x-request-id", "")
    correlation_id = supplied_id if re.fullmatch(r"[A-Za-z0-9._-]{1,64}", supplied_id) else new_correlation_id()
    request.state.request_id = correlation_id
    started = time.perf_counter()
    with log_context(correlation_id=correlation_id, service="web"):
        try:
            response = await call_next(request)
        except Exception as exc:
            route = request.scope.get("route")
            route_path = getattr(route, "path", "[unmatched]")
            record_log(level="ERROR", category="http.exception", component="fastapi", error_type=type(exc).__name__,
                       message=f"درخواست وب با استثنای مدیریت‌نشده پایان یافت · {request.method} {route_path}", technical_detail=safe_traceback_summary((type(exc), exc, exc.__traceback__)),
                       http_status=500, duration_ms=(time.perf_counter() - started) * 1000,
                       correlation_id=correlation_id, queued=True)
            raise
        status = response.status_code
        duration_ms = (time.perf_counter() - started) * 1000
        response.headers["X-Request-ID"] = correlation_id
        log_ai_chat_request(request, correlation_id, status, duration_ms)
        if status >= 500 or status in {403, 429}:
            route = request.scope.get("route")
            route_path = getattr(route, "path", "[unmatched]")
            category = "http.exception" if status >= 500 else "http.security"
            message = "خطای داخلی در پاسخ سرویس" if status >= 500 else "درخواست به‌دلیل کنترل دسترسی یا نرخ محدودیت رد شد"
            record_log(level="ERROR" if status >= 500 else "WARNING", category=category,
                       component="fastapi", http_status=status,
                       message=f"{message} · {request.method} {route_path}",
                       duration_ms=(time.perf_counter() - started) * 1000,
                       correlation_id=correlation_id, queued=True)
        return response


@app.middleware("http")
async def private_data_headers(request: Request, call_next):
    auth_body = request.url.path in {ADMIN_LOGIN_PATH, "/api/login"} and request.method == "POST"
    if auth_body or "/search-links" in request.url.path and request.method in {"POST", "PUT"}:
        maximum = 16384 if auth_body else 262144
        size, chunks = 0, []
        async for chunk in request.stream():
            size += len(chunk)
            if size > maximum:
                return JSONResponse({"detail": "حجم درخواست بیش از حد مجاز است"}, status_code=413)
            chunks.append(chunk)
        request._body = b"".join(chunks)
    if APP_BASE_URL.startswith("https://") and request.url.scheme != "https":
        suffix = ("?" + request.url.query) if request.url.query else ""
        return RedirectResponse(APP_BASE_URL + request.url.path + suffix, status_code=307)
    response = await call_next(request)
    if response.status_code >= 400 and request.url.path.startswith(("/miniapp/", "/api/miniapp/")):
        record_log(level="WARNING", category="miniapp.request_rejected",
                   message=f"Mini App request rejected: HTTP {response.status_code}",
                   http_status=response.status_code, component="miniapp", queued=True)
    if APP_BASE_URL.startswith("https://"):
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Permissions-Policy"] = PERMISSIONS_POLICY
    if request.url.path.startswith("/miniapp/"):
        # Bale embeds Mini Apps in its web client.  The route's CSP
        # frame-ancestors directive is the allow-list; X-Frame-Options DENY
        # would make the official Bale iframe unusable.
        if "X-Frame-Options" in response.headers:
            del response.headers["X-Frame-Options"]
    else:
        response.headers["X-Frame-Options"] = (
            "SAMEORIGIN" if request.url.path.startswith("/api/tenants/")
            and "/catalogs/" in request.url.path and request.url.path.endswith("/pdf") else "DENY")
    if request.url.path.startswith(("/activate/", "/private/", "/private/media", "/miniapp/", "/api/miniapp/")):
        response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path == ADMIN_LOGIN_PATH or request.url.path.startswith(("/admin", "/api/admin", "/api/management", "/api/publishing", "/api/panel", "/api/tenants", "/dashboard", "/panel", "/api/me", "/api/login", "/api/logout", "/login", "/activate/", "/private/", "/private/media", "/miniapp/", "/api/miniapp/")):
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Vary"] = "Cookie"
        response.headers["Referrer-Policy"] = "no-referrer" if request.url.path.startswith(("/activate/", "/miniapp/", "/api/miniapp/")) else "same-origin"
    return response


def require_superadmin(session: dict = Depends(current_session)) -> dict:
    if session.get("role") != "superadmin":
        raise HTTPException(status_code=403, detail="superadmin role required")
    return session


def require_owner_or_superadmin(session: dict = Depends(current_session)) -> dict:
    if session.get("role") not in {"owner", "superadmin"}:
        raise HTTPException(status_code=403, detail="authorized account required")
    return session


def _user_context(session: dict) -> dict:
    with session_scope() as db:
        owner = db.get(Owner, int(session["owner_id"]))
        return {"id": owner.id, "display_name": owner.display_name or owner.username, "username": owner.username, "role": owner.role} if owner else {"id": session["owner_id"], "display_name": "کاربر", "username": "", "role": session.get("role", "owner")}


def _bot_view(tenant: Tenant, identity: BaleBotIdentity | None = None) -> dict:
    config = _tenant_config(tenant)
    bot_type = tenant.bot_type if tenant.bot_type in {"advisor", "sales"} else ("sales" if config.get("bot_type") == "sales" else "advisor")
    environment = tenant.environment if tenant.environment in {"production", "test"} else "production"
    execution = tenant.execution_mode if tenant.execution_mode in {"central", "external"} else "central"
    connection = config.get("connection_status", "pending")
    connection_labels = {"verified": "اتصال تأیید شده", "pending": "بررسی نشده", "invalid_token": "توکن نامعتبر", "network_error": "خطای شبکه", "bale_unavailable": "بله در دسترس نیست", "duplicate_bot": "هویت تکراری"}
    runtime = "external" if execution == "external" else config.get("runtime_status", "stopped")
    runtime_version = config.get("runtime_version") or "ثبت نشده"
    runtime_labels = {"starting": "در حال راه‌اندازی", "running": "بات در حال اجراست", "stopped": "متوقف", "error": "خطا", "external": "اجرای بیرونی"}
    owner = config.get("bale_owner_id") or (str(tenant.owner_id) if tenant.owner_id else "—")
    contact_name = str(config.get("advisor_name") or "").strip()
    contact_phone = str(config.get("advisor_phone") or "").strip()
    detail_title = f"دستیار هوشمند {contact_name}" if bot_type == "advisor" and contact_name else tenant.display_name
    result = {"bot_id": tenant.bot_id, "display_name": tenant.display_name, "detail_title": detail_title, "type": bot_type, "type_label": "مشاور" if bot_type == "advisor" else "فروش", "environment": environment, "environment_label": "عملیاتی" if environment == "production" else "تست", "execution_mode": execution, "execution_label": "اجرای بیرونی" if execution == "external" else "اجرای مرکزی", "external_health_label": "سلامت اجرا نامشخص" if execution == "external" and config.get("external_health", "unknown") == "unknown" else config.get("external_health", "unknown"), "has_token": bool(tenant.token_ciphertext), "bale_id": (identity.bale_bot_id if identity else config.get("bale_bot_id", "—")), "username": ("@" + identity.username.lstrip("@") if identity and identity.username else ("@" + str(config.get("bale_username", "—")).lstrip("@"))), "owner": owner, "connection": connection, "connection_label": connection_labels.get(connection, "بررسی ناموفق"), "connection_tone": "ok" if connection == "verified" else ("danger" if connection not in {"pending", ""} else "pending"), "runtime": runtime, "runtime_label": runtime_labels.get(runtime, runtime), "runtime_tone": "success" if runtime == "running" else ("danger" if runtime == "error" else "neutral"), "last_successful": config.get("last_successful_connection_at") or "—", "last_error": tenant.last_error or config.get("last_runtime_error") or "—", "contact_name": contact_name, "contact_phone": contact_phone, "contact_configured": bool(contact_name and contact_phone), "contact_apply_label": "اعمال روی سرور تأیید نشده" if execution == "external" else "در شروع بعدی worker اعمال می‌شود", "can_manage": execution == "central"}
    result["runtime_version"] = runtime_version
    return result


def _page_url(path: str, page: int, page_size: int, **params: str) -> str:
    values = {k: v for k, v in params.items() if v not in (None, "")}
    values.update({"page": str(page), "page_size": str(page_size)})
    return path + "?" + "&".join(f"{k}={quote(str(v), safe='')}" for k, v in values.items())


def _user_template(request: Request, session: dict, title: str, **context):
    environment = context.get("bot", {}).get("environment") or _environment(request)
    response = TEMPLATES.TemplateResponse(request=request, name=context.pop("template"), context={"title": title, "current_path": request.url.path, "user": _user_context(session), "selected_environment": environment, "csrf_cookie_name": CSRF_COOKIE, **context})
    response.set_cookie("advisor24_environment", environment, samesite="lax", max_age=SESSION_TTL_SECONDS)
    return response


def _environment(request: Request) -> str:
    value = request.query_params.get("environment", request.cookies.get("advisor24_environment", "production"))
    return value if value in {"production", "test"} else "production"


@app.get("/health")
async def health() -> dict:
    return {"ok": True, "service": "web", "database": "configured"}


@app.get("/", response_class=HTMLResponse)
async def landing(request: Request) -> HTMLResponse:
    """Public product page backed by operational sales settings and plans."""
    with session_scope() as db:
        plans = db.scalars(select(Plan).where(Plan.environment == "production", Plan.is_active.is_(True)).order_by(Plan.price)).all()
        sales_tenant = db.scalar(select(Tenant).where(Tenant.bot_id == "sales_bot"))
        sales_setting = db.get(SalesSetting, "production")
        identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == sales_tenant.id)) if sales_tenant else None
        config = _tenant_config(sales_tenant) if sales_tenant else {}
    username = str(config.get("bale_username") or (identity.username if identity else "")).strip().lstrip("@")
    purchase_url = str(config.get("purchase_url") or (f"https://ble.ir/{username}" if username else "#plans"))
    sales_ready = bool(sales_tenant and config.get("connection_status") == "verified" and config.get("runtime_status") == "running")
    purchase_note = "با زدن این دکمه، بات فروش عملیاتی در بله باز می‌شود؛ پلن را انتخاب و خرید را شروع کنید." if sales_ready else "بات فروش عملیاتی هنوز برای خرید آماده نیست؛ وضعیت راه‌اندازی از همین صفحه اعلام می‌شود."
    plan_views = []
    for plan in plans:
        try:
            features = json.loads(plan.features_json or "[]")
        except json.JSONDecodeError:
            features = []
        public_features = [item for item in features if not any(word in str(item) for word in ("پنل", "داشبورد", "گزارش"))]
        plan_views.append({
            "name": plan.name,
            "description": plan.description,
            "price": plan.price,
            "duration_days": plan.duration_days,
            "duration_value": getattr(plan, "duration_value", None) or plan.duration_days,
            "duration_unit": getattr(plan, "duration_unit", "day") or "day",
            "features": public_features,
        })
    return TEMPLATES.TemplateResponse(request=request, name="landing.html", context={
        "title": "مشاور ۲۴",
        "plans": plan_views,
        "purchase_url": purchase_url,
        "sales_ready": sales_ready,
        "purchase_note": purchase_note,
        "sales_username": f"@{username}" if username else "بات فروش مشاور ۲۴",
        "support_text": sales_setting.support_text if sales_setting and sales_setting.support_text else "برای راه‌اندازی و پشتیبانی، از داخل بات فروش پیام بفرستید.",
        "faq_text": sales_setting.faq_text if sales_setting and sales_setting.faq_text else "پاسخ پرسش‌های متداول را از داخل بات فروش دریافت کنید.",
    })


@app.get(ADMIN_LOGIN_PATH, response_class=HTMLResponse)
async def login_page(request: Request) -> HTMLResponse:
    csrf = issue_csrf()
    result = TEMPLATES.TemplateResponse(request=request, name="login.html", context={"error": "", "login_path": ADMIN_LOGIN_PATH, "csrf_token": csrf, "remember_days": (REMEMBER_SESSION_TTL_SECONDS+86399)//86400})
    result.set_cookie(CSRF_COOKIE, csrf, secure=APP_BASE_URL.startswith("https://"), samesite="lax")
    return result


def _same_origin_auth(request: Request) -> None:
    origin = request.headers.get("origin")
    if (request.headers.get("sec-fetch-site") == "cross-site" or
            origin and origin.rstrip("/") != str(request.base_url).rstrip("/")):
        raise HTTPException(403, "درخواست ورود یا خروج از مبدأ نامعتبر است")


def _login_cookies(response, token, remember):
    secure = APP_BASE_URL.startswith("https://")
    response.set_cookie(SESSION_COOKIE, token, httponly=True, secure=secure, samesite="lax",
                        max_age=REMEMBER_SESSION_TTL_SECONDS if remember else None, path="/")
    response.set_cookie(CSRF_COOKIE, issue_csrf(), secure=secure, samesite="lax",
                        max_age=REMEMBER_SESSION_TTL_SECONDS if remember else None, path="/")


@app.post("/api/login")
async def login(payload: LoginRequest, response: Response, request: Request) -> dict:
    _same_origin_auth(request)
    with session_scope() as db:
        owner = db.scalar(select(Owner).where(Owner.username == payload.username, Owner.is_active.is_(True)))
        if not owner or owner.role in {"dot_ceo", "dot_filing", "dot_member"} or not verify_password(payload.password, owner.password_hash):
            raise HTTPException(status_code=401, detail="invalid credentials")
        token = issue_session(owner.id, owner.role, REMEMBER_SESSION_TTL_SECONDS if payload.remember_me else SESSION_TTL_SECONDS, persistent=payload.remember_me)
    revoke_session(request.cookies.get(SESSION_COOKIE))
    _login_cookies(response, token, payload.remember_me)
    return {"ok": True, "role": owner.role}


@app.post(ADMIN_LOGIN_PATH, response_model=None)
async def login_form(
    request: Request,
    username: Annotated[str, Form(min_length=1, max_length=160)],
    password: Annotated[str, Form(min_length=1, max_length=300)],
    remember_me: Annotated[bool, Form()] = False,
    csrf_token: Annotated[str, Form()] = "",
) -> Response:
    _same_origin_auth(request)
    if not _csrf_ok(csrf_token, request.cookies.get(CSRF_COOKIE)):
        raise HTTPException(403, "invalid csrf token")
    with session_scope() as db:
        owner = db.scalar(select(Owner).where(Owner.username == username, Owner.is_active.is_(True)))
        if not owner or owner.role in {"dot_ceo", "dot_filing", "dot_member"} or not verify_password(password, owner.password_hash):
            return TEMPLATES.TemplateResponse(request=request, name="login.html", context={"error": "نام کاربری یا رمز عبور نادرست است.", "username": username, "login_path": ADMIN_LOGIN_PATH, "csrf_token": csrf_token, "remember_days": (REMEMBER_SESSION_TTL_SECONDS+86399)//86400}, status_code=401)
        token = issue_session(owner.id, owner.role, REMEMBER_SESSION_TTL_SECONDS if remember_me else SESSION_TTL_SECONDS, persistent=remember_me)
    revoke_session(request.cookies.get(SESSION_COOKIE))
    destination = "/dashboard" if owner.role == "superadmin" else "/panel"
    result = RedirectResponse(destination, status_code=303)
    _login_cookies(result, token, remember_me)
    return result


@app.post("/api/logout")
async def logout(response: Response, request: Request) -> dict:
    _same_origin_auth(request)
    if request.cookies.get(SESSION_COOKIE) and not _csrf_ok(request.headers.get("x-csrf-token", ""), request.cookies.get(CSRF_COOKIE)):
        raise HTTPException(403, "invalid csrf token")
    revoke_session(request.cookies.get(SESSION_COOKIE))
    response.delete_cookie(SESSION_COOKIE, httponly=True, secure=APP_BASE_URL.startswith("https://"), samesite="lax")
    response.delete_cookie(CSRF_COOKIE, secure=APP_BASE_URL.startswith("https://"), samesite="lax")
    return {"ok": True}


@app.get("/api/me")
async def me(session: dict = Depends(current_session)) -> dict:
    with session_scope() as db:
        owner = db.get(Owner, int(session["owner_id"]))
        if not owner or not owner.is_active:
            raise HTTPException(status_code=401, detail="inactive account")
        return {"id": owner.id, "username": owner.username, "display_name": owner.display_name, "role": owner.role}


@app.get("/panel", response_class=HTMLResponse)
async def owner_panel(request: Request, session: dict = Depends(require_owner_or_superadmin)) -> HTMLResponse:
    from core.org_core import ORG_ID, Organization

    csrf_cookie = request.cookies.get(CSRF_COOKIE)
    csrf_token = csrf_cookie if csrf_cookie and verify_csrf(csrf_cookie) else issue_csrf()
    show_visit_inbox = False
    if os.getenv("ADVISOR24_ORG_CORE_ENABLED") == "1":
        with session_scope() as db:
            organization = db.get(Organization, ORG_ID)
            show_visit_inbox = bool(organization and organization.owner_id == int(session["owner_id"]))
    response = _user_template(request, session, "پنل صاحب بات", template="owner_panel.html",
                              csrf_token=csrf_token, show_visit_inbox=show_visit_inbox)
    if not csrf_cookie or not verify_csrf(csrf_cookie):
        response.set_cookie(CSRF_COOKIE, csrf_token, httponly=False, samesite="lax", secure=APP_BASE_URL.startswith("https://"), max_age=SESSION_TTL_SECONDS)
    return response


def _feature_groups(states: dict[str, bool]) -> list[dict]:
    groups: dict[str, list[dict]] = {}
    for feature in FEATURES:
        groups.setdefault(feature.group, []).append({
            "key": feature.key, "title": feature.title, "description": feature.description,
            "enabled": states[feature.key], "available": feature.available,
        })
    return [{"title": title, "features": items} for title, items in groups.items()]


@app.get("/admin/bot-features", response_class=HTMLResponse)
async def admin_bot_features(request: Request, q: str = "", type: str = "", category: str = "",
                             page: int = 1, page_size: int = 20,
                             session: dict = Depends(require_superadmin)) -> HTMLResponse:
    category = category if category in {"advisor", "sales", "reporter"} else (type if type in {"advisor", "sales"} else "advisor")
    if category == "reporter":
        return await admin_reporter_page(request=request, session=session)
    environment = _environment(request)
    page, page_size = max(page, 1), min(max(page_size, 5), 100)
    with session_scope() as db:
        query, fixture_ids = _bot_inventory_query(db, category, environment, q)
        total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
        tenants = db.scalars(query.offset((page - 1) * page_size).limit(page_size)).all()
        identities = {row.tenant_id: row for row in db.scalars(select(BaleBotIdentity).where(
            BaleBotIdentity.tenant_id.in_([tenant.id for tenant in tenants]))).all()}
        rows = []
        for tenant in tenants:
            view = _bot_view(tenant, identities.get(tenant.id))
            view.update(enabled=sum(feature_states(db, tenant).values()), status=tenant.status)
            rows.append(view)
    pages = max((total + page_size - 1) // page_size, 1)
    params = {"q": q, "category": category, "environment": environment}
    return _user_template(request, session, "مدیریت امکانات بات", template="bot_features_list.html",
                          bots=rows, hidden_fixtures=len(fixture_ids), total=total,
                          filters={**params, "page_size": page_size}, pagination={
                              "page": page, "pages": pages,
                              "prev": _page_url("/admin/bot-features", page - 1, page_size, **params) if page > 1 else "",
                              "next": _page_url("/admin/bot-features", page + 1, page_size, **params) if page < pages else ""})


@app.get("/admin/bots/{bot_id}/features", response_class=HTMLResponse)
async def admin_bot_features_detail(request: Request, bot_id: str,
                                    session: dict = Depends(require_superadmin)) -> HTMLResponse:
    csrf_cookie = request.cookies.get(CSRF_COOKIE)
    csrf_token = csrf_cookie if csrf_cookie and verify_csrf(csrf_cookie) else issue_csrf()
    with session_scope() as db:
        tenant = _tenant_for(db, bot_id, session)
        groups = _feature_groups(feature_states(db, tenant))
        name = tenant.display_name
        from core.management import code_link_policy
        code_links_enabled, code_links_max_codes = code_link_policy(tenant)
    response = _user_template(request, session, "مدیریت امکانات بات", template="bot_features.html",
                              bot_id=bot_id, bot_name=name, groups=groups, read_only=False,
                              code_links_enabled=code_links_enabled, code_links_max_codes=code_links_max_codes,
                              saved=request.query_params.get("saved") == "1", csrf_token=csrf_token)
    if not csrf_cookie or not verify_csrf(csrf_cookie):
        response.set_cookie(CSRF_COOKIE, csrf_token, httponly=False, samesite="lax",
                            secure=APP_BASE_URL.startswith("https://"), max_age=SESSION_TTL_SECONDS)
    return response


@app.post("/admin/bots/{bot_id}/features")
async def save_bot_features(request: Request, bot_id: str,
                            session: dict = Depends(require_superadmin)) -> RedirectResponse:
    form = await request.form()
    if not _csrf_ok(str(form.get("csrf_token", "")), request.cookies.get(CSRF_COOKIE)):
        raise HTTPException(status_code=403, detail="اعتبار فرم منقضی شده است.")
    if form.get("confirm_changes") != "yes":
        raise HTTPException(status_code=400, detail="تأیید تغییرات لازم است.")
    allowed_settings = {"code_links_enabled", "code_links_max_codes", "code_links_settings_present"}
    if set(form.keys()) - set(FEATURE_BY_KEY) - allowed_settings - {"csrf_token", "confirm_changes"}:
        raise HTTPException(status_code=400, detail="شناسهٔ امکان نامعتبر است.")
    with session_scope() as db:
        tenant = _tenant_for(db, bot_id, session)
        db.execute(select(Tenant.id).where(Tenant.id == tenant.id).with_for_update())
        old_states = feature_states(db, tenant)
        for feature in FEATURES:
            enabled = form.get(feature.key) == "on"
            old = old_states[feature.key]
            if set_feature(db, tenant, feature.key, enabled, int(session["owner_id"])):
                _audit(db, session, "bot.feature.changed", bot_id,
                       json.dumps({"feature": feature.key, "old": old, "enabled": enabled}))
        if form.get("code_links_settings_present") == "yes":
            from core.property_selection import MAX_CODES
            config = _tenant_config(tenant)
            enabled = form.get("code_links_enabled") == "on"
            try:
                max_codes = int(str(form.get("code_links_max_codes", MAX_CODES)).strip())
            except (TypeError, ValueError):
                raise HTTPException(status_code=422, detail="سقف کدها باید عددی معتبر باشد.") from None
            if not 1 <= max_codes <= MAX_CODES:
                raise HTTPException(status_code=422, detail=f"سقف کدها باید بین ۱ و {MAX_CODES} باشد.")
            old_enabled = config.get("code_links_enabled", True)
            if isinstance(old_enabled, str):
                old_enabled = old_enabled.strip().lower() not in {"0", "false", "no", "off"}
            try:
                old_max = int(config.get("code_links_max_codes", MAX_CODES) or MAX_CODES)
            except (TypeError, ValueError):
                old_max = MAX_CODES
            if bool(old_enabled) != enabled or old_max != max_codes:
                config["code_links_enabled"] = enabled
                config["code_links_max_codes"] = max_codes
                _save_tenant_config(tenant, config)
                _audit(db, session, "bot.code_links.settings.changed", bot_id,
                       json.dumps({"enabled": enabled, "max_codes": max_codes}, ensure_ascii=False))
    return RedirectResponse(f"/admin/bots/{quote(bot_id, safe='')}/features?saved=1", status_code=303)


@app.get("/panel/features", response_class=HTMLResponse)
async def owner_bot_features(request: Request,
                             session: dict = Depends(require_owner_or_superadmin)) -> HTMLResponse:
    with session_scope() as db:
        query = select(Tenant).where(Tenant.status != "archived").order_by(Tenant.display_name)
        if session.get("role") != "superadmin":
            query = query.where(Tenant.owner_id == int(session["owner_id"]))
        rows = db.scalars(query).all()
        bots = [{"bot_id": tenant.bot_id, "name": tenant.display_name,
                 "groups": _feature_groups(feature_states(db, tenant))} for tenant in rows]
    return _user_template(request, session, "امکانات بات‌های من", template="bot_features_owner.html", bots=bots)


@app.get("/api/tenants/{bot_id}/features")
async def tenant_features(bot_id: str, session: dict = Depends(require_owner_or_superadmin)) -> dict:
    with session_scope() as db:
        tenant = _tenant_for(db, bot_id, session)
        return {"bot_id": bot_id, "features": feature_states(db, tenant)}


@app.get("/admin", response_class=HTMLResponse)
async def admin_panel(_: dict = Depends(require_superadmin)) -> str:
    return RedirectResponse("/dashboard", status_code=302)


def _ensure_builtin_bots(db) -> None:
    for bot_id, (name, bot_type, environment, execution_mode) in BUILTIN_BOTS.items():
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
        if tenant is None:
            db.add(Tenant(bot_id=bot_id, display_name=name, bot_type=bot_type, environment=environment, execution_mode=execution_mode, status="pending_token", config_json=json.dumps({"bot_type": bot_type, "environment": environment, "execution_mode": execution_mode}, ensure_ascii=False)))


def _bot_inventory_query(db, category: str, environment: str, q: str = ""):
    """Shared, read-only inventory. No owner/feature joins or ID-name heuristics."""
    fixture_ids = known_reporter_fixture_ids(db)
    query = select(Tenant).where(Tenant.bot_type == category, Tenant.status != "archived")
    if fixture_ids:
        query = query.where(Tenant.id.not_in(fixture_ids))
    if q.strip():
        term = f"%{q.strip()}%"
        query = query.where(Tenant.display_name.ilike(term) | Tenant.bot_id.ilike(term)
                            | Tenant.config_json.ilike(term) | Tenant.id.in_(
                                select(BaleBotIdentity.tenant_id).where(
                                    BaleBotIdentity.username.ilike(term)
                                    | BaleBotIdentity.bale_bot_id.ilike(term))))
    if environment in {"production", "test"}:
        query = query.where(Tenant.environment == environment)
    return query.order_by(Tenant.created_at, Tenant.id), fixture_ids


@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request, range: str = "30", environment: str = "production", session: dict = Depends(require_superadmin)) -> HTMLResponse:
    environment = _environment(request)
    with session_scope() as db:
        _ensure_builtin_bots(db)
        hidden_fixture_ids = known_reporter_fixture_ids(db)
        tenants = db.scalars(select(Tenant).where(Tenant.environment == environment, Tenant.status != "archived", Tenant.id.not_in(hidden_fixture_ids)).order_by(Tenant.created_at)).all()
        ids = [x.bot_id for x in tenants]
        range = range if range in {"7", "30", "all"} else "30"
        since = datetime.now(timezone.utc) - timedelta(days=int(range)) if range != "all" else None
        event_filter = [Event.bot_id.in_(ids)] if ids else [Event.id < 0]
        user_filter = [BotUser.bot_id.in_(ids)] if ids else [BotUser.id < 0]
        order_filter = [Order.bot_id.in_(ids)] if ids else [Order.id < 0]
        sub_filter = [Subscription.bot_id.in_(ids)] if ids else [Subscription.id < 0]
        if since:
            event_filter.append(Event.occurred_at >= since)
            order_filter.append(Order.created_at >= since)
        chart_rows = db.execute(select(func.date(Event.occurred_at), func.count()).where(*event_filter).group_by(func.date(Event.occurred_at)).order_by(func.date(Event.occurred_at))).all()
        events = db.scalars(select(Event).where(*event_filter).order_by(Event.occurred_at.desc()).limit(12)).all()
        user_filter += [BotUser.bale_user_id.is_not(None), func.trim(BotUser.bale_user_id) != ""]
        event_filter += [Event.bale_user_id.is_not(None), func.trim(Event.bale_user_id) != ""]
        unique_users = db.scalar(select(func.count(func.distinct(BotUser.bale_user_id))).where(*user_filter)) or 0
        active_users = db.scalar(select(func.count(func.distinct(Event.bale_user_id))).where(*event_filter)) or 0
        interactions = db.scalar(select(func.count()).select_from(Event).where(*event_filter)) or 0
        pending_receipts = db.scalar(select(func.count()).select_from(Receipt).join(Order, Receipt.order_id == Order.id).where(Receipt.status == "pending", *order_filter)) or 0
        active_subscriptions = db.scalar(select(func.count()).select_from(Subscription).where(Subscription.status == "active", *sub_filter)) or 0
        expiring = db.scalar(select(func.count()).select_from(Subscription).where(Subscription.status == "active", Subscription.ends_at <= datetime.now(timezone.utc) + timedelta(days=7), *sub_filter)) or 0
        paid_amount = db.scalar(select(func.coalesce(func.sum(Order.final_amount), 0)).where(Order.status.in_(("paid", "active", "completed")), *order_filter)) or 0
        paid_orders = db.scalar(select(func.count()).select_from(Order).where(Order.status.in_(("paid", "active", "completed")), *order_filter)) or 0
        last_seen = db.scalar(select(func.max(Tenant.last_seen_at)).where(Tenant.environment == environment))
        error_count = sum(1 for x in tenants if x.last_error)
        identities = {x.tenant_id: x for x in db.scalars(select(BaleBotIdentity)).all()}
        bot_views = [_bot_view(x, identities.get(x.id)) for x in tenants]
        request_types = ("consultation.request", "visit.request")
        registered_requests = db.scalar(select(func.count()).select_from(Event).where(*event_filter, Event.event_type.in_(request_types))) or 0
        category_rows = db.execute(select(Event.event_type, func.count()).where(*event_filter).group_by(Event.event_type).order_by(func.count().desc())).all()
        category_labels = {
            "consultation.request": "مشاوره",
            "visit.request": "بازدید",
            "property.search": "جستجوی ملک",
            "property.code_lookup": "جستجوی کد",
            "property.sale_lead": "سرنخ فروش",
            "customer.message": "پیام مشتری",
            "callback.received": "دکمه‌ها",
            "user.new": "کاربر جدید",
        }
        request_categories = [
            {"label": category_labels.get(str(event_type), str(event_type).replace(".", " ").replace("_", " ")), "count": int(count)}
            for event_type, count in category_rows
            if int(count) > 0
        ][:6]
    activities = [{"title": x.event_type, "subtitle": f"بات {x.bot_id} · {x.outcome}", "time": x.occurred_at.strftime("%Y-%m-%d %H:%M"), "tone": "green" if x.outcome == "ok" else "amber"} for x in events]
    status_groups = {}
    status_labels = {
        "running": "در حال اجرا",
        "stopped": "متوقف",
        "error": "خطا",
        "starting": "در حال راه‌اندازی",
        "external": "اجرای بیرونی",
    }
    for bot in bot_views:
        key = str(bot["runtime"])
        label = status_labels.get(key, "نامشخص")
        status_groups[label] = status_groups.get(label, 0) + 1
    bot_status = [
        {"label": label, "count": count}
        for label, count in status_groups.items()
        if count > 0
    ]
    breakdown = []
    for label, kind in (("بات‌های مشاور", "advisor"), ("بات‌های فروش", "sales")):
        subset = [x for x in bot_views if x["type"] == kind]
        breakdown.append({"label": label, "count": len(subset), "running": sum(1 for x in subset if x["runtime"] == "running"), "environment": "عملیاتی" if environment == "production" else "تست", "tone": "green" if subset else "neutral"})
    return _user_template(request, session, "داشبورد", template="dashboard_full.html", filters={"range": range, "environment": environment}, stats={"bots_total": len(tenants), "active_bots": sum(1 for x in bot_views if x["runtime"] == "running"), "advisors": sum(1 for x in bot_views if x["type"] == "advisor"), "sales": sum(1 for x in bot_views if x["type"] == "sales"), "pending_receipts": pending_receipts, "active_subscriptions": active_subscriptions, "expiring_subscriptions": expiring, "confirmed_amount": paid_amount, "paid_orders": paid_orders, "unique_users": unique_users, "active_users": active_users, "interactions": interactions, "registered_requests": registered_requests, "runtime_errors": error_count, "last_seen": last_seen.strftime("%Y-%m-%d %H:%M") if last_seen else "—"}, activities=activities, bot_breakdown=breakdown, bots=bot_views, chart=[{"date": str(day), "count": count} for day, count in chart_rows], request_categories=request_categories, bot_status=bot_status)

@app.get("/admin/bots", response_class=HTMLResponse)
async def admin_bots_page(request: Request, q: str = "", type: str = "", category: str = "", environment: str = "", page: int = 1, page_size: int = 20, session: dict = Depends(require_superadmin), csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None) -> HTMLResponse:
    category = category if category in {"advisor", "sales", "reporter"} else (type if type in {"advisor", "sales"} else "advisor")
    if category == "reporter":
        return await admin_reporter_page(request=request, session=session)
    environment = _environment(request)
    page = max(page, 1)
    page_size = min(max(page_size, 5), 100)
    csrf_valid = bool(csrf_cookie) and verify_csrf(csrf_cookie)
    csrf_token = csrf_cookie if csrf_valid else issue_csrf()
    with session_scope() as db:
        _ensure_builtin_bots(db)
        db.flush()
        query, fixture_ids = _bot_inventory_query(db, category, environment, q)
        total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
        rows = db.scalars(query.offset((page - 1) * page_size).limit(page_size)).all()
        identities = {x.tenant_id: x for x in db.scalars(select(BaleBotIdentity)).all()}
        bot_ids = [tenant.bot_id for tenant in rows]
        members = db.execute(select(BotUser.bot_id, BotUser.bale_user_id).where(BotUser.bot_id.in_(bot_ids))).all()
        user_ids = {bot_id: set() for bot_id in bot_ids}
        for bot_id, user_id in members:
            if str(user_id or "").isdigit() and int(user_id) > 0:
                user_ids[bot_id].add(user_id)
        interaction_totals = dict(db.execute(select(Event.bot_id, func.count()).where(Event.bot_id.in_(bot_ids), Event.event_type.in_(("message.received", "callback.received"))).group_by(Event.bot_id)).all())
        owner_identities = {row.tenant_id: row for row in db.scalars(select(BaleOwnerIdentity).where(BaleOwnerIdentity.tenant_id.in_([x.id for x in rows]))).all()}
        central = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
        for tenant in rows:
            tenant._management_users = len(user_ids[tenant.bot_id])
            tenant._management_interactions = interaction_totals.get(tenant.bot_id, 0)
            owner_identity = owner_identities.get(tenant.id)
            tenant._reporter_connected = bool(
                owner_identity and owner_identity.status == "verified"
                and owner_identity.verification_method in {"superadmin_mapping", "admin_mapping"}
                and owner_identity.verified_by is not None
                and owner_identity.owner_id == tenant.owner_id
                and owner_identity.reporter_enabled
                and owner_identity.reporter_chat_id
                and central and owner_identity.reporter_bot_id == str(central.bale_bot_id or "")
            )
    pages = max((total + page_size - 1) // page_size, 1)
    params = {"q": q, "category": category, "environment": environment}
    bots = [_bot_view(x, identities.get(x.id)) for x in rows]
    for view, tenant in zip(bots, rows):
        view.update(unique_users=tenant._management_users, interactions=tenant._management_interactions, reporter_connected=tenant._reporter_connected)
    response = _user_template(request, session, "مدیریت بات‌ها", template="bots.html", category=category, hidden_fixtures=len(fixture_ids), csrf_token=csrf_token, bots=bots, filters={"q": q, "type": category, "environment": environment}, pagination={"page": page, "pages": pages, "prev": _page_url("/admin/bots", page - 1, page_size, **params) if page > 1 else "", "next": _page_url("/admin/bots", page + 1, page_size, **params) if page < pages else ""})


    if not csrf_valid:
        response.set_cookie(CSRF_COOKIE, csrf_token, httponly=False, samesite="lax", secure=APP_BASE_URL.startswith("https://"), max_age=SESSION_TTL_SECONDS)
    return response


def _parse_region_ids(value: str) -> list[str]:
    digit_map = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    result: list[str] = []
    seen: set[str] = set()
    for token in re.split(r"[\s,،]+", (value or "").translate(digit_map)):
        token = token.strip()
        if token and token not in seen:
            seen.add(token)
            result.append(token)
    return result


def _region_group_view(row: RegionGroup, area_by_id: dict[str, str]) -> dict:
    try:
        ids = json.loads(row.region_ids_json or "[]")
    except (TypeError, ValueError):
        ids = []
    ids = [str(value) for value in ids] if isinstance(ids, list) else []
    return {"id": row.id, "name": row.name, "region_ids": ids, "regions": [area_by_id.get(value, value) for value in ids], "updated_at": row.updated_at.strftime("%Y-%m-%d %H:%M") if row.updated_at else "—"}


@app.get("/admin/region-groups", response_class=HTMLResponse)
async def admin_region_groups_page(request: Request, bot_id: str = "", error: str = "", saved: str = "", session: dict = Depends(require_superadmin), csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None) -> HTMLResponse:
    csrf_token = csrf_cookie if csrf_cookie and verify_csrf(csrf_cookie) else issue_csrf()
    with session_scope() as db:
        _ensure_builtin_bots(db)
        bots = db.scalars(select(Tenant).where(Tenant.bot_type == "advisor").order_by(Tenant.display_name)).all()
        selected = next((row for row in bots if row.bot_id == bot_id), bots[0] if bots else None)
        groups = db.scalars(select(RegionGroup).order_by(RegionGroup.name)).all()
        views = []
    area_data = await run_in_threadpool(area_options_for_bot, selected.bot_id) if selected else {"areas": [], "error": "بات مشاوری برای دریافت مناطق ثبت نشده است."}
    area_by_id = {str(item.get("id")): item.get("name", "") for item in area_data.get("areas", [])}
    views = [_region_group_view(row, area_by_id) for row in groups]
    response = _user_template(request, session, "مدیریت گروه‌های مناطق", template="region_groups.html", csrf_token=csrf_token, bots=[{"bot_id": row.bot_id, "display_name": row.display_name} for row in bots], selected_bot_id=selected.bot_id if selected else "", areas=area_data.get("areas", []), area_error=area_data.get("error"), groups=views, error=error, saved=saved)
    if not csrf_cookie or not verify_csrf(csrf_cookie):
        response.set_cookie(CSRF_COOKIE, csrf_token, httponly=False, samesite="lax", secure=APP_BASE_URL.startswith("https://"), max_age=SESSION_TTL_SECONDS)
    return response


@app.post("/api/admin/region-groups")
async def create_region_group(name: Annotated[str, Form(min_length=1, max_length=160)], bot_id: Annotated[str, Form(min_length=1)], region_ids: Annotated[str, Form()] = "", csrf_token: Annotated[str, Form(min_length=1)] = "", csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None, session: dict = Depends(require_superadmin)) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    ids = _parse_region_ids(region_ids)
    try:
        ids = await run_in_threadpool(validate_source_area_ids, bot_id, ids)
    except AreaSourceError as exc:
        return RedirectResponse(f"/admin/region-groups?bot_id={quote(bot_id)}&error={quote(exc.public_message)}", status_code=303)
    with session_scope() as db:
        if db.scalar(select(RegionGroup).where(func.lower(RegionGroup.name) == name.strip().lower())):
            return RedirectResponse(f"/admin/region-groups?bot_id={quote(bot_id)}&error=نام گروه تکراری است", status_code=303)
        db.add(RegionGroup(name=name.strip(), region_ids_json=json.dumps(ids, ensure_ascii=False), created_by=int(session["owner_id"])))
        db.add(AdminAudit(owner_id=int(session["owner_id"]), action="region_group.created", target=bot_id, detail=f"regions={len(ids)}"))
    return RedirectResponse(f"/admin/region-groups?bot_id={quote(bot_id)}&saved=created", status_code=303)


@app.post("/api/admin/region-groups/{group_id}")
async def update_region_group(group_id: int, name: Annotated[str, Form(min_length=1, max_length=160)], bot_id: Annotated[str, Form(min_length=1)], region_ids: Annotated[str, Form()] = "", csrf_token: Annotated[str, Form(min_length=1)] = "", csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None, session: dict = Depends(require_superadmin)) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    ids = _parse_region_ids(region_ids)
    try:
        ids = await run_in_threadpool(validate_source_area_ids, bot_id, ids)
    except AreaSourceError as exc:
        return RedirectResponse(f"/admin/region-groups?bot_id={quote(bot_id)}&error={quote(exc.public_message)}", status_code=303)
    with session_scope() as db:
        row = db.get(RegionGroup, group_id)
        if row is None:
            raise HTTPException(status_code=404, detail="region group not found")
        duplicate = db.scalar(select(RegionGroup).where(func.lower(RegionGroup.name) == name.strip().lower(), RegionGroup.id != group_id))
        if duplicate:
            return RedirectResponse(f"/admin/region-groups?bot_id={quote(bot_id)}&error=نام گروه تکراری است", status_code=303)
        row.name = name.strip()
        row.region_ids_json = json.dumps(ids, ensure_ascii=False)
        db.add(AdminAudit(owner_id=int(session["owner_id"]), action="region_group.updated", target=str(group_id), detail=f"regions={len(ids)}"))
    return RedirectResponse(f"/admin/region-groups?bot_id={quote(bot_id)}&saved=updated", status_code=303)


@app.post("/api/admin/region-groups/{group_id}/delete")
async def delete_region_group(group_id: int, bot_id: Annotated[str, Form(min_length=1)], csrf_token: Annotated[str, Form(min_length=1)] = "", csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None, session: dict = Depends(require_superadmin)) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        row = db.get(RegionGroup, group_id)
        if row:
            db.delete(row)
            db.add(AdminAudit(owner_id=int(session["owner_id"]), action="region_group.deleted", target=str(group_id), detail="saved links retain resolved region ids"))
    return RedirectResponse(f"/admin/region-groups?bot_id={quote(bot_id)}&saved=deleted", status_code=303)


async def _reporter_backup() -> str:
    try:
        return (await run_in_threadpool(backup_reporter_database)).name
    except Exception:
        raise HTTPException(status_code=503, detail="تهیه پشتیبان ناموفق بود؛ هیچ تنظیمی تغییر نکرد.") from None


def _ensure_reporter(db) -> ReporterBot:
    reporter = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
    if reporter is None:
        reporter = ReporterBot(singleton_key="central")
        db.add(reporter)
        db.flush()
    return reporter


@app.get("/admin/reporter", response_class=HTMLResponse)
async def admin_reporter_page(request: Request, session: dict = Depends(require_superadmin), error: str = "", saved: str = "") -> HTMLResponse:
    csrf = _admin_csrf(request)
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        rc.ensure_reporter_admins(db)
        db.flush()
        rows = {key: rc.get_reporter(db, key) for key in rc.BOT_KEYS}
        bots = {key: rc.bot_status_view(db, rows[key], key, now) for key in rc.BOT_KEYS}
        admins = {key: rc.admin_views(db, rows[key], now) for key in rc.BOT_KEYS}
        pending_approvals = []
        for key in rc.BOT_KEYS:
            for item in admins[key]:
                if item["pending_approval"]:
                    pending_approvals.append({**item, "bot_key": key, "bot_label": rc.BOT_LABELS[key]})
        report_settings = {key: rc.report_settings_view(db, rows[key]) for key in rc.BOT_KEYS}
        histories = {}
        failed_logs = {}
        for key in rc.BOT_KEYS:
            row = rows[key]
            if row is None:
                histories[key], failed_logs[key] = [], []
                continue
            logs = db.scalars(select(ReporterDeliveryLog).where(
                ReporterDeliveryLog.reporter_id == row.id
            ).order_by(ReporterDeliveryLog.created_at.desc()).limit(40)).all()
            histories[key] = [rc.delivery_log_view(item) for item in logs]
            failed_logs[key] = [rc.delivery_log_view(item) for item in logs if item.status == "failed"]
        _audit(db, session, "reporter.configuration.viewed", "central", "reporter control center viewed")
    response = _user_template(
        request, session, "مرکز کنترل بات‌های گزارشگر", template="admin_reporter.html",
        category="reporter", bots=bots, admins=admins, pending_approvals=pending_approvals,
        report_settings=report_settings, histories=histories, failed_logs=failed_logs,
        csrf_token=csrf, error=error, saved=saved,
    )
    if not request.cookies.get(CSRF_COOKIE) or not verify_csrf(request.cookies.get(CSRF_COOKIE)):
        response.set_cookie(CSRF_COOKIE, csrf, httponly=False, samesite="lax", secure=APP_BASE_URL.startswith("https://"), max_age=SESSION_TTL_SECONDS)
    return response


def _reporter_key_checked(bot_key: str) -> str:
    if not rc.valid_bot_key(bot_key):
        raise HTTPException(status_code=404, detail="reporter not found")
    return bot_key


@app.post("/api/admin/reporter/{bot_key}/token")
async def reporter_control_token(
    bot_key: str, token: Annotated[str, Form()] = "",
    csrf_token: Annotated[str, Form()] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    _reporter_key_checked(bot_key)
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    token = token.strip()
    if not re.fullmatch(r"[A-Za-z0-9:_-]{16,500}", token):
        return RedirectResponse(f"/admin/reporter?error=invalid_token#bot-{bot_key}", status_code=303)
    verification = await verify_token(token, require_bot=True)
    if not verification.ok:
        return RedirectResponse(f"/admin/reporter?error={quote(verification.code, safe='')}#bot-{bot_key}", status_code=303)
    try:
        encrypted = encrypt_ai_chat_reporter_token(token) if bot_key == "ai_chat" else encrypt_token(token)
    except RuntimeError:
        return RedirectResponse(f"/admin/reporter?error=encryption_unavailable#bot-{bot_key}", status_code=303)
    backup = await _reporter_backup() if bot_key == "central" else ""
    with session_scope() as db:
        reporter = rc.get_reporter(db, bot_key)
        if reporter is None:
            reporter = ReporterBot(singleton_key=bot_key, status="inactive")
            db.add(reporter)
            db.flush()
        duplicate = db.scalar(select(ReporterBot.id).where(
            ReporterBot.bale_bot_id == verification.bale_bot_id,
            ReporterBot.id != reporter.id,
        ))
        tenant_identity = db.scalar(select(BaleBotIdentity.id).where(
            BaleBotIdentity.bale_bot_id == verification.bale_bot_id))
        if duplicate or tenant_identity:
            return RedirectResponse(f"/admin/reporter?error=identity_in_use#bot-{bot_key}", status_code=303)
        now = datetime.now(timezone.utc)
        reporter.token_ciphertext = encrypted
        reporter.bale_bot_id = verification.bale_bot_id
        reporter.username = verification.username
        reporter.display_name = verification.display_name
        reporter.connection_status = "verified"
        reporter.verified_at = now
        reporter.last_contact_at = now
        reporter.last_error = ""
        if reporter.status != "active":
            reporter.status = "inactive"
        _audit(db, session, f"reporter.{bot_key}.token_saved", bot_key,
               json.dumps({"backup": backup, "bale_bot_id": verification.bale_bot_id}, ensure_ascii=False))
    return RedirectResponse(f"/admin/reporter?saved=token_saved#bot-{bot_key}", status_code=303)


@app.post("/api/admin/reporter/{bot_key}/verify")
async def reporter_control_verify(
    bot_key: str, csrf_token: Annotated[str, Form()] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    _reporter_key_checked(bot_key)
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    result = await rc.check_connection(bot_key)
    with session_scope() as db:
        _audit(db, session, f"reporter.{bot_key}.connection_checked", bot_key, result.get("code", ""))
    if result.get("ok"):
        return RedirectResponse(f"/admin/reporter?saved=connection_verified#bot-{bot_key}", status_code=303)
    return RedirectResponse(f"/admin/reporter?error={quote(result.get('code', 'unknown'), safe='')}#bot-{bot_key}", status_code=303)


@app.post("/api/admin/reporter/{bot_key}/test")
async def reporter_control_test(
    bot_key: str, csrf_token: Annotated[str, Form()] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    _reporter_key_checked(bot_key)
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    result = await rc.send_test_message(bot_key)
    with session_scope() as db:
        _audit(db, session, f"reporter.{bot_key}.test", bot_key,
               "sent=" + str(result.get("sent", 0)))
    if result.get("ok"):
        return RedirectResponse(f"/admin/reporter?saved=test_sent#bot-{bot_key}", status_code=303)
    return RedirectResponse(f"/admin/reporter?error={quote(result.get('code', 'test_failed'), safe='')}#bot-{bot_key}", status_code=303)


@app.post("/api/admin/reporter/{bot_key}/toggle")
async def reporter_control_toggle(
    bot_key: str, csrf_token: Annotated[str, Form()] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    _reporter_key_checked(bot_key)
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    saved, error = "", ""
    with session_scope() as db:
        reporter = rc.get_reporter(db, bot_key)
        if reporter is None or not reporter.token_ciphertext:
            error = "not_configured"
        elif reporter.status == "active":
            reporter.status = "inactive"
            _audit(db, session, f"reporter.{bot_key}.disabled", bot_key, "report sending disabled")
            saved = "deactivated"
        else:
            if reporter.connection_status != "verified":
                error = "connection_not_verified"
            elif reporter_view(reporter)["known_test_fixture"] and bot_key == "central":
                error = "test_fixture"
            else:
                reporter.status = "active"
                _audit(db, session, f"reporter.{bot_key}.enabled", bot_key, "report sending enabled")
                saved = "enabled"
    if error:
        return RedirectResponse(f"/admin/reporter?error={quote(error, safe='')}#bot-{bot_key}", status_code=303)
    return RedirectResponse(f"/admin/reporter?saved={saved}#bot-{bot_key}", status_code=303)


@app.post("/api/admin/reporter/{bot_key}/admins")
async def reporter_control_admin_add(
    bot_key: str, display_name: Annotated[str, Form()] = "",
    csrf_token: Annotated[str, Form()] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    _reporter_key_checked(bot_key)
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    name = " ".join(display_name.split()).strip()
    if not name or len(name) > 200:
        return RedirectResponse(f"/admin/reporter?error=admin_name_required#bot-{bot_key}", status_code=303)
    with session_scope() as db:
        reporter = rc.get_reporter(db, bot_key)
        if reporter is None or not reporter.bale_bot_id or not reporter.token_ciphertext or not reporter.username:
            return RedirectResponse(f"/admin/reporter?error=bot_not_configured#bot-{bot_key}", status_code=303)
        row = rc.create_invite(db, reporter, name, int(session["owner_id"]))
        _audit(db, session, f"reporter.{bot_key}.admin_invited", bot_key,
               json.dumps({"admin_id": row.id, "name": row.display_name}, ensure_ascii=False))
    return RedirectResponse(f"/admin/reporter?saved=invite_created#bot-{bot_key}", status_code=303)


@app.post("/api/admin/reporter/{bot_key}/admins/{admin_id}/approve")
async def reporter_control_admin_approve(
    bot_key: str, admin_id: int, csrf_token: Annotated[str, Form()] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    _reporter_key_checked(bot_key)
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        reporter = rc.get_reporter(db, bot_key)
        row = db.get(rc.ReporterAdmin, admin_id)
        if reporter is None or row is None or row.reporter_id != reporter.id:
            raise HTTPException(status_code=404, detail="admin not found")
        if row.status not in {"pending_approval", "approved"}:
            return RedirectResponse(f"/admin/reporter?error=admin_not_pending#bot-{bot_key}", status_code=303)
        rc.approve_admin(db, reporter, row, int(session["owner_id"]))
        _audit(db, session, f"reporter.{bot_key}.admin_approved", bot_key,
               json.dumps({"admin_id": row.id, "name": row.display_name}, ensure_ascii=False))
    notified = await rc.notify_admin_approved(bot_key, admin_id)
    suffix = "" if notified else "&warning=approval_notice_failed"
    return RedirectResponse(f"/admin/reporter?saved=approved{suffix}#bot-{bot_key}", status_code=303)


@app.post("/api/admin/reporter/{bot_key}/admins/{admin_id}/reject")
async def reporter_control_admin_reject(
    bot_key: str, admin_id: int, csrf_token: Annotated[str, Form()] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    _reporter_key_checked(bot_key)
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        reporter = rc.get_reporter(db, bot_key)
        row = db.get(rc.ReporterAdmin, admin_id)
        if reporter is None or row is None or row.reporter_id != reporter.id:
            raise HTTPException(status_code=404, detail="admin not found")
        rc.reject_admin(db, reporter, row)
        _audit(db, session, f"reporter.{bot_key}.admin_rejected", bot_key,
               json.dumps({"admin_id": row.id, "name": row.display_name}, ensure_ascii=False))
    return RedirectResponse(f"/admin/reporter?saved=rejected#bot-{bot_key}", status_code=303)


@app.post("/api/admin/reporter/{bot_key}/admins/{admin_id}/toggle-receive")
async def reporter_control_admin_toggle_receive(
    bot_key: str, admin_id: int, csrf_token: Annotated[str, Form()] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    _reporter_key_checked(bot_key)
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        reporter = rc.get_reporter(db, bot_key)
        row = db.get(rc.ReporterAdmin, admin_id)
        if reporter is None or row is None or row.reporter_id != reporter.id:
            raise HTTPException(status_code=404, detail="admin not found")
        if row.status != "approved":
            return RedirectResponse(f"/admin/reporter?error=admin_not_approved#bot-{bot_key}", status_code=303)
        rc.toggle_receive(db, reporter, row)
        _audit(db, session, f"reporter.{bot_key}.admin_receive_toggled", bot_key,
               json.dumps({"admin_id": row.id, "receive_enabled": bool(row.receive_enabled)}))
    return RedirectResponse(f"/admin/reporter?saved=receive_updated#bot-{bot_key}", status_code=303)


@app.post("/api/admin/reporter/{bot_key}/admins/{admin_id}/regenerate-link")
async def reporter_control_admin_regenerate(
    bot_key: str, admin_id: int, csrf_token: Annotated[str, Form()] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    _reporter_key_checked(bot_key)
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        reporter = rc.get_reporter(db, bot_key)
        row = db.get(rc.ReporterAdmin, admin_id)
        if reporter is None or row is None or row.reporter_id != reporter.id:
            raise HTTPException(status_code=404, detail="admin not found")
        if not reporter.username or not reporter.bale_bot_id:
            return RedirectResponse(f"/admin/reporter?error=bot_not_configured#bot-{bot_key}", status_code=303)
        rc.regenerate_invite(db, reporter, row)
        _audit(db, session, f"reporter.{bot_key}.admin_link_regenerated", bot_key,
               json.dumps({"admin_id": row.id}))
    return RedirectResponse(f"/admin/reporter?saved=link_regenerated#bot-{bot_key}", status_code=303)


@app.post("/api/admin/reporter/{bot_key}/admins/{admin_id}/revoke")
async def reporter_control_admin_revoke(
    bot_key: str, admin_id: int, csrf_token: Annotated[str, Form()] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    _reporter_key_checked(bot_key)
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        reporter = rc.get_reporter(db, bot_key)
        row = db.get(rc.ReporterAdmin, admin_id)
        if reporter is None or row is None or row.reporter_id != reporter.id:
            raise HTTPException(status_code=404, detail="admin not found")
        rc.revoke_admin(db, reporter, row)
        _audit(db, session, f"reporter.{bot_key}.admin_revoked", bot_key,
               json.dumps({"admin_id": row.id, "name": row.display_name}, ensure_ascii=False))
    return RedirectResponse(f"/admin/reporter?saved=revoked#bot-{bot_key}", status_code=303)


@app.post("/api/admin/reporter/{bot_key}/admins/{admin_id}/delete")
async def reporter_control_admin_delete(
    bot_key: str, admin_id: int, csrf_token: Annotated[str, Form()] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    _reporter_key_checked(bot_key)
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        reporter = rc.get_reporter(db, bot_key)
        row = db.get(rc.ReporterAdmin, admin_id)
        if reporter is None or row is None or row.reporter_id != reporter.id:
            raise HTTPException(status_code=404, detail="admin not found")
        name = row.display_name
        rc.delete_admin(db, reporter, row)
        _audit(db, session, f"reporter.{bot_key}.admin_deleted", bot_key,
               json.dumps({"admin_id": admin_id, "name": name}, ensure_ascii=False))
    return RedirectResponse(f"/admin/reporter?saved=admin_deleted#bot-{bot_key}", status_code=303)


@app.post("/api/admin/reporter/{bot_key}/admins/{admin_id}/test")
async def reporter_control_admin_test(
    bot_key: str, admin_id: int, csrf_token: Annotated[str, Form()] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    _reporter_key_checked(bot_key)
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        reporter = rc.get_reporter(db, bot_key)
        row = db.get(rc.ReporterAdmin, admin_id)
        if reporter is None or row is None or row.reporter_id != reporter.id:
            raise HTTPException(status_code=404, detail="admin not found")
        if not row.bale_chat_id:
            return RedirectResponse(f"/admin/reporter?error=admin_no_chat#bot-{bot_key}", status_code=303)
    result = await rc.send_test_message(bot_key, admin_id)
    with session_scope() as db:
        _audit(db, session, f"reporter.{bot_key}.admin_test", bot_key, json.dumps({"admin_id": admin_id}))
    if result.get("ok"):
        return RedirectResponse(f"/admin/reporter?saved=test_sent#bot-{bot_key}", status_code=303)
    return RedirectResponse(f"/admin/reporter?error=test_failed#bot-{bot_key}", status_code=303)


@app.post("/api/admin/reporter/{bot_key}/settings")
async def reporter_control_settings(
    bot_key: str, request: Request, session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    _reporter_key_checked(bot_key)
    form = await request.form()
    if not _csrf_ok(str(form.get("csrf_token", "")), request.cookies.get(CSRF_COOKIE)):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    schedule_time = str(form.get("schedule_time", "08:00")).strip()
    if not re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", schedule_time):
        schedule_time = "08:00"
    with session_scope() as db:
        reporter = rc.get_reporter(db, bot_key)
        if reporter is None:
            return RedirectResponse(f"/admin/reporter?error=not_configured#bot-{bot_key}", status_code=303)
        for event_key, _label in rc.REPORT_TYPES.get(bot_key, []):
            enabled = str(form.get("enabled_" + event_key, "")) in {"1", "on", "true"}
            rc.set_setting(db, reporter.id, "enabled:" + event_key, "1" if enabled else "0")
            ids = []
            for key, value in form.multi_items():
                if key == "recipient_" + event_key and str(value).isdigit():
                    ids.append(int(value))
            rc.set_setting(db, reporter.id, "recipients:" + event_key, json.dumps(sorted(set(ids))))
        rc.set_setting(db, reporter.id, "schedule_enabled",
                       "1" if str(form.get("schedule_enabled", "")) in {"1", "on", "true"} else "0")
        rc.set_setting(db, reporter.id, "schedule_time", schedule_time)
        _audit(db, session, f"reporter.{bot_key}.settings_updated", bot_key,
               json.dumps({"schedule_time": schedule_time}))
    return RedirectResponse(f"/admin/reporter?saved=settings_saved#bot-{bot_key}", status_code=303)


@app.post("/api/admin/reporter/{bot_key}/send-report")
async def reporter_control_send_report(
    bot_key: str, request: Request, session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    _reporter_key_checked(bot_key)
    form = await request.form()
    if not _csrf_ok(str(form.get("csrf_token", "")), request.cookies.get(CSRF_COOKIE)):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    event_type = str(form.get("event_type", "")).strip()
    valid_types = {key for key, _label in rc.REPORT_TYPES.get(bot_key, [])}
    if event_type not in valid_types:
        return RedirectResponse(f"/admin/reporter?error=invalid_report_type#bot-{bot_key}", status_code=303)
    text = str(form.get("text", ""))[:3500]
    admin_ids = [int(value) for key, value in form.multi_items()
                 if key == "admin_id" and str(value).isdigit()]
    result = await rc.send_manual_report(bot_key, event_type, admin_ids or None, text)
    with session_scope() as db:
        _audit(db, session, f"reporter.{bot_key}.manual_report", bot_key,
               json.dumps({"event_type": event_type, "sent": result.get("sent", 0)}))
    if result.get("ok"):
        return RedirectResponse(f"/admin/reporter?saved=report_sent#bot-{bot_key}", status_code=303)
    code = result.get("code", "report_failed")
    return RedirectResponse(f"/admin/reporter?error={quote(code, safe='')}#bot-{bot_key}", status_code=303)


@app.post("/api/admin/reporter/{bot_key}/deliveries/{log_id}/retry")
async def reporter_control_retry_delivery(
    bot_key: str, log_id: int, csrf_token: Annotated[str, Form()] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    _reporter_key_checked(bot_key)
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    ok = await rc.retry_delivery(bot_key, log_id)
    with session_scope() as db:
        _audit(db, session, f"reporter.{bot_key}.delivery_retry", bot_key,
               json.dumps({"log_id": log_id, "ok": bool(ok)}))
    if ok:
        return RedirectResponse(f"/admin/reporter?saved=retried#bot-{bot_key}", status_code=303)
    return RedirectResponse(f"/admin/reporter?error=retry_failed#bot-{bot_key}", status_code=303)


def _ensure_ai_chat_reporter(db) -> ReporterBot:
    row = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "ai_chat"))
    if row is None:
        row = ReporterBot(singleton_key="ai_chat", status="inactive")
        db.add(row)
        db.flush()
    return row


def _ai_chat_reporter_view(row: ReporterBot | None) -> dict:
    if row is None:
        return {"configured": False, "status": "inactive", "connection_status": "not_configured",
                "bale_bot_id": "", "username": "", "display_name": ""}
    return {"configured": bool(row.token_ciphertext), "status": row.status,
            "connection_status": row.connection_status, "bale_bot_id": row.bale_bot_id or "",
            "username": row.username or "", "display_name": row.display_name or "",
            "verified_at": row.verified_at.isoformat() if row.verified_at else None}


@app.get("/api/admin/ai-chat/reporter")
async def ai_chat_reporter_status(session: dict = Depends(require_superadmin)) -> dict:
    with session_scope() as db:
        reporter = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "ai_chat"))
        admins = db.scalars(select(AIChatReporterAdmin).where(
            AIChatReporterAdmin.owner_id == int(session["owner_id"])).order_by(AIChatReporterAdmin.id)).all()
        _audit(db, session, "ai_chat.reporter.viewed", "ai_chat", "dedicated reporter status viewed")
        return {"reporter": _ai_chat_reporter_view(reporter), "admins": [
            {"id": row.id, "bale_user_id": row.bale_user_id, "bale_chat_id": row.bale_chat_id,
             "status": row.status, "organization_id": row.organization_id} for row in admins]}


@app.post("/api/admin/ai-chat/reporter/token")
async def ai_chat_reporter_token(
    token: Annotated[str, Form()], csrf_token: Annotated[str, Form(min_length=1)],
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    token = token.strip()
    if not re.fullmatch(r"[A-Za-z0-9:_-]{16,500}", token):
        return RedirectResponse("/admin/reporter?error=invalid_ai_chat_token", status_code=303)
    verification = await verify_token(token, require_bot=True)
    if not verification.ok:
        return RedirectResponse(f"/admin/reporter?error={quote(verification.code, safe='')}", status_code=303)
    with session_scope() as db:
        central = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
        if central and central.bale_bot_id == verification.bale_bot_id:
            raise HTTPException(status_code=409, detail="AI Chat reporter must be a different bot")
        try:
            encrypted = encrypt_ai_chat_reporter_token(token)
        except RuntimeError:
            raise HTTPException(status_code=503, detail="AI Chat reporter encryption key unavailable") from None
        row = _ensure_ai_chat_reporter(db)
        row.token_ciphertext = encrypted
        row.bale_bot_id = verification.bale_bot_id
        row.username, row.display_name = verification.username, verification.display_name
        # The poller may run for private /start and test-receipt updates, but
        # delivery remains fail-closed until at least one admin is verified.
        row.connection_status, row.status = "verified", "active"
        row.verified_at, row.last_error = datetime.now(timezone.utc), ""
        _audit(db, session, "ai_chat.reporter.configured", "ai_chat", "dedicated reporter configured; token withheld")
    return RedirectResponse("/admin/reporter?saved=ai_chat_configured", status_code=303)


@app.post("/api/admin/ai-chat/reporter/deactivate")
async def ai_chat_reporter_deactivate(
    csrf_token: Annotated[str, Form(min_length=1)],
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        row = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "ai_chat"))
        if row:
            row.status = "inactive"
        _audit(db, session, "ai_chat.reporter.deactivated", "ai_chat", "dedicated reporter disabled")
    return RedirectResponse("/admin/reporter?saved=ai_chat_deactivated", status_code=303)


@app.post("/api/admin/ai-chat/reporter/enable")
async def ai_chat_reporter_enable(
    csrf_token: Annotated[str, Form(min_length=1)],
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        row = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "ai_chat"))
        admin_count = db.scalar(select(func.count()).select_from(AIChatReporterAdmin).where(
            AIChatReporterAdmin.reporter_id == (row.id if row else -1),
            AIChatReporterAdmin.status == "verified", AIChatReporterAdmin.bale_chat_id.is_not(None)))
        if not row or not row.token_ciphertext or row.connection_status != "verified" or not admin_count:
            raise HTTPException(status_code=409, detail="AI Chat reporter requires a verified private destination")
        row.status = "active"
        _audit(db, session, "ai_chat.reporter.enabled", "ai_chat", "dedicated reporter enabled")
    return RedirectResponse("/admin/reporter?saved=ai_chat_enabled", status_code=303)


@app.post("/api/admin/ai-chat/admins")
async def ai_chat_admin_add(
    bale_user_id: Annotated[str, Form(min_length=1, max_length=100)],
    bale_chat_id: Annotated[str, Form(min_length=1, max_length=100)],
    csrf_token: Annotated[str, Form(min_length=1)],
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        reporter = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "ai_chat"))
        if not reporter or not reporter.bale_bot_id:
            return RedirectResponse("/admin/reporter?error=ai_chat_not_configured", status_code=303)
        existing = db.scalar(select(AIChatReporterAdmin).where(
            AIChatReporterAdmin.reporter_id == reporter.id,
            AIChatReporterAdmin.owner_id == int(session["owner_id"]),
            AIChatReporterAdmin.bale_user_id == bale_user_id.strip(),
        ))
        if existing:
            return RedirectResponse("/admin/reporter?error=ai_chat_duplicate_admin", status_code=303)
        row = AIChatReporterAdmin(reporter_id=reporter.id, owner_id=int(session["owner_id"]),
            organization_id="melketabriz", bale_user_id=bale_user_id.strip(),
            bale_chat_id=bale_chat_id.strip(), status="pending")
        db.add(row)
        _audit(db, session, "ai_chat.reporter_admin.added", str(row.bale_user_id), "private admin destination pending start")
    return RedirectResponse("/admin/reporter?saved=ai_chat_admin_added", status_code=303)


@app.post("/api/admin/ai-chat/admins/{admin_id}/deactivate")
async def ai_chat_admin_deactivate(
    admin_id: int, csrf_token: Annotated[str, Form(min_length=1)],
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        row = db.scalar(select(AIChatReporterAdmin).where(AIChatReporterAdmin.id == admin_id,
            AIChatReporterAdmin.owner_id == int(session["owner_id"])))
        if row:
            row.status = "disabled"
        _audit(db, session, "ai_chat.reporter_admin.deactivated", str(admin_id), "private admin disabled")
    return RedirectResponse("/admin/reporter?saved=ai_chat_admin_deactivated", status_code=303)


@app.post("/api/admin/ai-chat/admins/{admin_id}/test")
async def ai_chat_admin_test(
    admin_id: int, csrf_token: Annotated[str, Form(min_length=1)],
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    raw_nonce = secrets.token_urlsafe(24)
    with session_scope() as db:
        row = db.scalar(select(AIChatReporterAdmin).where(
            AIChatReporterAdmin.id == admin_id, AIChatReporterAdmin.owner_id == int(session["owner_id"])))
        reporter = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "ai_chat"))
        # The test message is the step that verifies the private destination.
        # Do not require the reporter to be active here: activation itself
        # requires a verified destination, so requiring active would make the
        # first-time setup impossible (inactive -> test -> verified -> active).
        if (not row or row.status == "disabled" or not row.bale_chat_id or not reporter
                or reporter.connection_status != "verified"
                or not reporter.token_ciphertext):
            raise HTTPException(status_code=409, detail="AI Chat reporter or private destination is unavailable")
        challenge = AIChatReporterChallenge(admin_id=row.id,
            nonce_hash=hashlib.sha256(raw_nonce.encode()).hexdigest(), status="pending",
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=10))
        db.add(challenge)
        db.flush()
        challenge_id = challenge.id
        destination, ciphertext = row.bale_chat_id, reporter.token_ciphertext
    try:
        client = default_client_factory(decrypt_ai_chat_reporter_token(ciphertext))
        try:
            from bot.keyboards import kb
            await client.send_message(destination, "پیام آزمایشی گزارشگر AI Chat؛ دادهٔ مشتری ندارد.",
                reply_markup=kb([[{"text": "تأیید دریافت", "callback_data": f"ai_chat_test:{challenge_id}:{raw_nonce}"}]]))
        finally:
            await client.aclose()
    except Exception:
        with session_scope() as db:
            challenge = db.get(AIChatReporterChallenge, challenge_id)
            if challenge:
                challenge.status = "failed"
        return RedirectResponse("/admin/reporter?saved=ai_chat_test_failed", status_code=303)
    return RedirectResponse("/admin/reporter?saved=ai_chat_test_sent", status_code=303)


@app.post("/api/admin/ai-chat/advisors/{advisor_id}/approve")
async def ai_chat_advisor_approve(
    advisor_id: int, tenant_id: Annotated[int, Form()], csrf_token: Annotated[str, Form(min_length=1)],
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        try:
            advisor = approve_advisor(db, owner_id=int(session["owner_id"]), advisor_id=advisor_id, tenant_id=tenant_id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        _audit(db, session, "ai_chat.advisor.approved", str(advisor_id), "advisor identity approved")
    return RedirectResponse("/admin/reporter?saved=ai_chat_advisor_approved", status_code=303)


@app.get("/api/admin/reporter")
async def admin_reporter_status(session: dict = Depends(require_superadmin)) -> dict:
    with session_scope() as db:
        reporter = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
        _audit(db, session, "reporter.status.viewed", "central", "central reporter status viewed")
        return reporter_view(reporter)


@app.post("/api/admin/reporter/token")
async def admin_reporter_token(
    token: Annotated[str, Form()],
    csrf_token: Annotated[str, Form(min_length=1)],
    label: Annotated[str, Form(max_length=200)] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    if not re.fullmatch(r"[A-Za-z0-9:_-]{16,500}", token.strip()):
        return RedirectResponse("/admin/reporter?error=invalid_token", status_code=303)
    verification = await verify_token(token.strip(), require_bot=True)
    if not verification.ok:
        return RedirectResponse(f"/admin/reporter?error={quote(verification.code, safe='')}", status_code=303)
    try:
        encrypted = encrypt_token(token.strip())
    except RuntimeError:
        return RedirectResponse("/admin/reporter?error=encryption_unavailable", status_code=303)
    backup = await _reporter_backup()
    with session_scope() as db:
        reporter = lock_central_reporter(db)
        if reporter and reporter.token_ciphertext:
            raise HTTPException(status_code=409, detail="central reporter is already active")
        if reporter is None:
            reporter = ReporterBot(singleton_key="central")
            db.add(reporter)
            db.flush()
        duplicate = db.scalar(select(ReporterBot).where(ReporterBot.bale_bot_id == verification.bale_bot_id, ReporterBot.id != reporter.id))
        other_active = db.scalar(select(ReporterBot.id).where(ReporterBot.id != reporter.id, ReporterBot.status == "active"))
        tenant_identity = db.scalar(select(BaleBotIdentity.id).where(BaleBotIdentity.bale_bot_id == verification.bale_bot_id))
        if duplicate or tenant_identity or other_active:
            raise HTTPException(status_code=409, detail="reporter identity is already registered")
        reporter.token_ciphertext = encrypted
        reporter.bale_bot_id = verification.bale_bot_id
        reporter.username = verification.username
        reporter.display_name = verification.display_name
        reporter.connection_status = "verified"
        reporter.status = "active"
        reporter.verified_at = datetime.now(timezone.utc)
        reporter.last_error = ""
        _audit(db, session, "reporter.configured", "central", json.dumps({"backup": backup, "label": label.strip(), "bale_bot_id": verification.bale_bot_id}, ensure_ascii=False))
    return RedirectResponse("/admin/reporter?saved=1", status_code=303)


@app.post("/api/admin/reporter/deactivate")
async def admin_reporter_deactivate(
    csrf_token: Annotated[str, Form(min_length=1)],
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    await _reporter_backup()
    with session_scope() as db:
        reporter = lock_central_reporter(db)
        if reporter:
            reporter.status = "inactive"
        _audit(db, session, "reporter.deactivated", "central", "central reporter delivery disabled")
    return RedirectResponse("/admin/reporter?saved=deactivated", status_code=303)


@app.post("/api/admin/reporter/test")
async def admin_reporter_test(
    tenant_id: Annotated[int, Form()],
    csrf_token: Annotated[str, Form(min_length=1)],
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    key = f"admin.reporter.test:{tenant_id}:{datetime.now(timezone.utc).strftime('%Y%m%d%H%M')}"
    ok = await deliver_report(tenant_id=tenant_id, event_type="reporter.test", text="✅ پیام آزمایشی گزارشگر مرکزی مشاور ۲۴", idempotency_key=key, _allow_admin_test=True)
    with session_scope() as db:
        _audit(db, session, "reporter.test.sent" if ok else "reporter.test.failed", str(tenant_id), "central reporter test notification")
    return RedirectResponse(f"/admin/reporter?saved={'test_sent' if ok else 'test_failed'}", status_code=303)


@app.post("/api/admin/reporter/reset")
async def admin_reporter_reset(
    csrf_token: Annotated[str, Form(min_length=1)],
    confirmation: Annotated[str, Form()] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    if confirmation != "RESET_CENTRAL_REPORTER":
        raise HTTPException(status_code=400, detail="تأیید بازنشانی الزامی است.")
    backup = await _reporter_backup()
    with session_scope() as db:
        reporter = lock_central_reporter(db)
        archived = reset_central_reporter(db, reporter)
        _audit(db, session, "reporter.reset", "central", json.dumps({"backup": backup, "archived_fixtures": archived, "history_preserved": True}))
    return RedirectResponse("/admin/reporter?saved=reset", status_code=303)


@app.post("/api/admin/reporter/verify")
async def admin_reporter_verify(
    csrf_token: Annotated[str, Form(min_length=1)],
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        reporter = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
        if not reporter or not reporter.token_ciphertext:
            raise HTTPException(status_code=409, detail="ابتدا گزارشگر را ثبت کنید.")
        ciphertext, identity_id = reporter.token_ciphertext, reporter.bale_bot_id
    try:
        token = decrypt_token(ciphertext)
    except Exception:
        return RedirectResponse("/admin/reporter?error=encryption_unavailable", status_code=303)
    verification = await verify_token(token, require_bot=True)
    if not verification.ok:
        return RedirectResponse(f"/admin/reporter?error={quote(verification.code, safe='')}", status_code=303)
    if verification.bale_bot_id != identity_id:
        return RedirectResponse("/admin/reporter?error=identity_mismatch", status_code=303)
    await _reporter_backup()
    with session_scope() as db:
        reporter = lock_central_reporter(db)
        if not reporter or reporter.token_ciphertext != ciphertext:
            raise HTTPException(status_code=409, detail="تنظیمات تغییر کرده؛ دوباره بررسی کنید.")
        reporter.connection_status = "verified"
        reporter.username, reporter.display_name = verification.username, verification.display_name
        reporter.verified_at = datetime.now(timezone.utc)
        _audit(db, session, "reporter.connection.verified", "central", "getMe only; no delivery or polling")
    return RedirectResponse("/admin/reporter?saved=verified", status_code=303)


@app.post("/api/admin/reporter/enable")
async def admin_reporter_enable(
    csrf_token: Annotated[str, Form(min_length=1)],
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    await _reporter_backup()
    with session_scope() as db:
        reporter = lock_central_reporter(db)
        if not reporter or not reporter.token_ciphertext or reporter.connection_status != "verified" or reporter_view(reporter)["known_test_fixture"]:
            raise HTTPException(status_code=409, detail="گزارشگر واقعیِ تأییدشده لازم است.")
        if db.scalar(select(ReporterBot.id).where(ReporterBot.id != reporter.id, ReporterBot.status == "active")):
            raise HTTPException(status_code=409, detail="گزارشگر فعال دیگری وجود دارد؛ ابتدا موجودی را بررسی کنید.")
        reporter.status = "active"
        _audit(db, session, "reporter.enabled", "central", "notifications enabled")
    return RedirectResponse("/admin/reporter?saved=enabled", status_code=303)


@app.get("/admin/bots/{bot_id}", response_class=HTMLResponse)
async def admin_bot_detail(request: Request, bot_id: str, verify_error: str = "", detected: str = "", source_test: str = "", cache_cleared: str = "", session: dict = Depends(require_superadmin), csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None) -> HTMLResponse:
    csrf_token = csrf_cookie if csrf_cookie and verify_csrf(csrf_cookie) else issue_csrf()
    with session_scope() as db:
        tenant = _tenant_for(db, bot_id, session)
        identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id))
        events = db.scalars(select(Event).where(Event.bot_id == bot_id).order_by(Event.occurred_at.desc()).limit(25)).all()
        cache = _cache_view(db, tenant)
        bot_view = _bot_view(tenant, identity)
        config = _tenant_config(tenant)
        bot_view.update({"owner_bale_user_id": str(config.get("bale_owner_id") or ""), "owner_bale_chat_id": str(config.get("bale_owner_chat_id") or "")})
        bot_view["owner_account_id"] = tenant.owner_id
        bot_view["owner_accounts"] = [{"id": x.id, "name": x.display_name or x.username}
            for x in db.scalars(select(Owner).where(Owner.is_active.is_(True), Owner.role == "owner").order_by(Owner.id)).all()]
        owner_identity = db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.tenant_id == tenant.id))
        owner_account = db.get(Owner, tenant.owner_id) if tenant.owner_id is not None else None
        bot_view["owner_identity_ready"] = bool(owner_identity and owner_identity.status == "verified"
            and owner_identity.verification_method in {"superadmin_mapping", "admin_mapping"}
            and owner_identity.verified_by is not None
            and owner_identity.owner_id == tenant.owner_id and owner_account and owner_account.is_active
            and owner_identity.bale_user_id == str(config.get("bale_owner_id") or ""))
        bot_view["owner_account"] = {"id": owner_account.id, "name": owner_account.display_name or owner_account.username,
            "username": owner_account.username, "active": owner_account.is_active} if owner_account else None
        reporter_connection = _reporter_connection_view(db, tenant)
        if reporter_connection.get("identity"):
            bot_view["owner_bale_user_id"] = reporter_connection["identity"]["bale_user_id"]
            bot_view["owner_bale_chat_id"] = reporter_connection["identity"]["bale_chat_id"]
        reporter_history = _reporter_history_view(db, tenant)
        reporter_recipients = [_recipient_view(row) for row in db.scalars(
            select(ReporterRecipient).where(ReporterRecipient.tenant_id == tenant.id).order_by(ReporterRecipient.id)
        ).all()]
        _audit(db, session, "bot.configuration.viewed", bot_id, "private bot details viewed")
    response = _user_template(request, session, tenant.display_name, template="bot_detail.html", csrf_token=csrf_token,
        bot=bot_view, verify_error=verify_error, detected=detected, source_test=source_test,
        cache_cleared=cache_cleared, cache=cache, link_refresh=refresh_status(),
        owner_saved=request.query_params.get("owner_saved", ""), owner_error=request.query_params.get("owner_error", ""),
        reporter_connection=reporter_connection, reporter_history=reporter_history,
        reporter_recipients=reporter_recipients,
        events=[{"event_type": x.event_type, "outcome": x.outcome, "occurred_at": x.occurred_at.strftime("%Y-%m-%d %H:%M")} for x in events])
    if not csrf_cookie or not verify_csrf(csrf_cookie):
        response.set_cookie(CSRF_COOKIE, csrf_token, httponly=False, samesite="lax", secure=APP_BASE_URL.startswith("https://"), max_age=SESSION_TTL_SECONDS)
    return response


def _log_date(value: str | None, *, end: bool = False) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        return parsed + timedelta(days=1) if end else parsed
    except ValueError:
        return None


@app.get("/api/admin/bots/{bot_id}/logs")
async def admin_bot_logs(bot_id: str, level: str = "", category: str = "", q: str = "", start: str = "", end: str = "", page: int = 1, page_size: int = 50, session: dict = Depends(require_superadmin)) -> dict:
    with session_scope() as db:
        if not db.scalar(select(Tenant.id).where(Tenant.bot_id == bot_id)):
            raise HTTPException(status_code=404, detail="bot not found")
        rows, total = list_logs(db, bot_id=bot_id, level=level or None, category=category or None, query=q or None, start=_log_date(start), end=_log_date(end, end=True), page=max(page, 1), page_size=min(max(page_size, 10), 100))
        categories = db.scalars(select(AppLog.category).where(AppLog.bot_id == bot_id).distinct().order_by(AppLog.category)).all()
        _audit(db, session, "bot.logs.viewed", bot_id, "operational logs viewed")
        return {"bot_id": bot_id, "logs": [log_view(row) for row in rows], "total": total, "page": max(page, 1), "page_size": min(max(page_size, 10), 100), "categories": categories}


@app.get("/api/admin/reporter/logs")
async def admin_reporter_logs(level: str = "", category: str = "", q: str = "", start: str = "", end: str = "", page: int = 1, page_size: int = 50, session: dict = Depends(require_superadmin)) -> dict:
    with session_scope() as db:
        rows, total = list_logs(db, bot_id="__reporter__", level=level or None, category=category or None, query=q or None, start=_log_date(start), end=_log_date(end, end=True), page=max(page, 1), page_size=min(max(page_size, 10), 100))
        categories = db.scalars(select(AppLog.category).where(AppLog.bot_id == "__reporter__").distinct().order_by(AppLog.category)).all()
        _audit(db, session, "reporter.logs.viewed", "__reporter__", "reporter operational logs viewed")
        return {"logs": [log_view(row) for row in rows], "total": total, "page": max(page, 1), "page_size": min(max(page_size, 10), 100), "categories": categories}


def _region_group_snapshot(group_ids: list[int]) -> tuple[list[int], list[str]]:
    """Return active custom group ids and their de-duplicated source ids."""
    if not group_ids:
        return [], []
    with session_scope() as db:
        rows = db.scalars(select(RegionGroup).where(RegionGroup.id.in_(group_ids))).all()
        by_id = {row.id: row for row in rows}
    resolved: list[str] = []
    for group_id in group_ids:
        row = by_id.get(group_id)
        if not row:
            continue
        try:
            values = json.loads(row.region_ids_json or "[]")
        except (TypeError, ValueError):
            values = []
        for value in values if isinstance(values, list) else []:
            value = str(value).strip()
            if value and value not in resolved:
                resolved.append(value)
    return sorted(by_id), resolved


def _search_link_filters(payload: SearchLinkRequest, bot_id: str, db=None) -> dict:
    """Validate and store only filters understood by the current advisor search."""
    if not payload.title.strip():
        raise HTTPException(422, "عنوان لینک نباید خالی باشد")
    if payload.expires_at:
        end = payload.expires_at if payload.expires_at.tzinfo else payload.expires_at.replace(tzinfo=timezone.utc)
        if end <= datetime.now(timezone.utc):
            raise HTTPException(422, "زمان انقضای لینک باید در آینده باشد")
    mode = (payload.mode or "filters").strip().lower()
    if mode not in {"filters", "codes"}:
        raise HTTPException(status_code=422, detail="حالت لینک پشتیبانی نمی‌شود")
    if mode == "codes":
        max_codes = 5000
        if db is not None:
            tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
            if tenant is None:
                raise HTTPException(status_code=404, detail="بات پیدا نشد")
            enabled, max_codes = management.code_link_policy(tenant)
            if not enabled:
                raise HTTPException(status_code=403, detail="لینک ثابت با کد برای این بات غیرفعال است")
        digit_map = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
        codes: list[str] = []
        seen: set[str] = set()
        for value in payload.codes:
            for token in re.split(r"[\s,،]+", str(value or "").translate(digit_map)):
                token = token.strip()
                if token and token not in seen:
                    if not re.fullmatch(r"[0-9]{1,32}", token):
                        raise HTTPException(status_code=422, detail=f"کد نامعتبر: {token[:40]}؛ کد آگهی باید فقط شامل عدد باشد")
                    seen.add(token)
                    codes.append(token)
        if not codes:
            raise HTTPException(status_code=422, detail="حداقل یک کد آگهی وارد کنید")
        if len(codes) > max_codes:
            raise HTTPException(status_code=422, detail=f"حداکثر {max_codes} کد یکتا برای این بات مجاز است")
        return {"mode": "codes", "codes": codes}
    trade = (payload.trade or "").strip() or None
    ptype = (payload.ptype or "").strip() or None
    if trade not in {None, "خرید", "رهن و اجاره"}:
        raise HTTPException(status_code=422, detail="نوع معامله پشتیبانی نمی‌شود")
    if ptype not in {None, "آپارتمان", "خانه", "مغازه", "any"}:
        raise HTTPException(status_code=422, detail="نوع ملک پشتیبانی نمی‌شود")
    area_ids = list(dict.fromkeys(str(area_id).strip() for area_id in payload.area_ids if str(area_id).strip()))
    requested_groups = sorted({int(gid) for gid in payload.area_group_ids if str(gid).isdigit() and int(gid) > 0})
    if requested_groups:
        if db is None:
            groups, grouped_area_ids = _region_group_snapshot(requested_groups)
        else:
            rows = db.scalars(select(RegionGroup).where(RegionGroup.id.in_(requested_groups))).all()
            by_id = {row.id: row for row in rows}
            groups = [group_id for group_id in requested_groups if group_id in by_id]
            grouped_area_ids = []
            for group_id in groups:
                try:
                    values = json.loads(by_id[group_id].region_ids_json or "[]")
                except (TypeError, ValueError):
                    values = []
                for value in values if isinstance(values, list) else []:
                    value = str(value).strip()
                    if value and value not in grouped_area_ids:
                        grouped_area_ids.append(value)
    else:
        groups, grouped_area_ids = [], []
    if payload.area_all_selected:
        groups = []
        area_ids = []
    elif not payload.area_ids_explicit and grouped_area_ids:
        area_ids = list(dict.fromkeys(area_ids + grouped_area_ids))
    if area_ids:
        try:
            area_ids = validate_source_area_ids(bot_id, area_ids)
        except AreaSourceError as exc:
            if exc.reason == "invalid":
                raise HTTPException(status_code=422, detail="یکی از مناطق انتخاب‌شده در پاسخ فعلی منبع وجود ندارد") from exc
            raise HTTPException(status_code=503, detail=exc.public_message) from exc
    for low, high, label in (
        (payload.price_min, payload.price_max, "قیمت"),
        (payload.space_min, payload.space_max, "متراژ"),
        (payload.floor_min, payload.floor_max, "طبقه"),
        (payload.rooms_min, payload.rooms_max, "تعداد اتاق"),
        (payload.total_floors_min, payload.total_floors_max, "کل طبقات"),
        (payload.units_min, payload.units_max, "تعداد واحد در طبقه"),
    ):
        if low is not None and low <= 0:
            raise HTTPException(status_code=422, detail=f"حداقل {label} باید بیشتر از صفر باشد")
        if high is not None and high <= 0:
            raise HTTPException(status_code=422, detail=f"حداکثر {label} باید بیشتر از صفر باشد")
        if low is not None and high is not None and low > high:
            raise HTTPException(status_code=422, detail=f"بازهٔ {label} نامعتبر است")
    construct_types = list(dict.fromkeys(str(value).strip() for value in payload.construct_types if str(value).strip()))
    valid_construct_types = {"complex", "personal", "tower"}
    if any(value not in valid_construct_types for value in construct_types):
        raise HTTPException(status_code=422, detail="نوع ساخت انتخاب‌شده در API منبع پشتیبانی نمی‌شود")
    deed_types = list(dict.fromkeys(str(value).strip() for value in payload.deed_types if str(value).strip()))
    valid_deed_types = set(SUPPORTED_DEED_TYPES)
    if any(value not in valid_deed_types for value in deed_types):
        raise HTTPException(status_code=422, detail="نوع سند انتخاب‌شده در API منبع پشتیبانی نمی‌شود")
    for name in ("elevator", "parking", "warehouse", "installation", "luxury", "ocasion", "urgent"):
        if getattr(payload, name) is False:
            raise HTTPException(status_code=422, detail=f"حالت خاموش برای فیلتر {name} از طرف API تأیید نشده است")
    expires_at = payload.expires_at
    if expires_at and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at and expires_at <= datetime.now(timezone.utc):
        raise HTTPException(status_code=422, detail="زمان انقضای لینک باید در آینده باشد")
    return {
        "mode": "filters",
        "trade": trade,
        "ptype": None if ptype in {"", "any"} else ptype,
        "area_ids": [] if payload.area_all_selected else area_ids,
        "area_group_ids": groups,
        "area_all_selected": bool(payload.area_all_selected),
        "price_min": payload.price_min,
        "price_max": payload.price_max,
        "space_min": payload.space_min,
        "space_max": payload.space_max,
        "floor_min": payload.floor_min,
        "floor_max": payload.floor_max,
        "rooms_min": payload.rooms_min,
        "rooms_max": payload.rooms_max,
        "total_floors_min": payload.total_floors_min,
        "total_floors_max": payload.total_floors_max,
        "units_min": payload.units_min,
        "units_max": payload.units_max,
        "construct_types": construct_types,
        "deed_types": deed_types,
        **{name: True if getattr(payload, name) is True else None for name in ("elevator", "parking", "warehouse", "installation", "luxury", "ocasion", "urgent")},
    }


def _search_link_view(db, row: BotSearchLink, bot_username: str) -> dict:
    filters = json.loads(row.filters_json or "{}")
    tenant = db.scalar(select(Tenant).where(Tenant.bot_id == row.bot_id))
    events = db.scalars(select(BotSearchLinkEvent).where(BotSearchLinkEvent.link_id == row.id)).all()
    entries = [event for event in events if event.event_type == "entry"]
    preparation = link_status(row.bot_id, row.short_id, filters, getattr(tenant, "environment", "production"))
    if preparation.get("error"):
        # Cache exceptions can contain URLs or filesystem details. Preserve the
        # internal diagnostic in the cache, not in this public panel payload.
        preparation = {**preparation, "error": "آماده‌سازی کامل نشد؛ دوباره تلاش کنید."}
    return {
        "id": row.id,
        "title": row.title,
        "short_id": row.short_id,
        "content_version": int(row.content_version or 1),
        "filters": filters,
        "is_active": row.is_active,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "entry_count": len(entries),
        "unique_users": len({event.bale_user_id for event in entries}),
        "successful_searches": sum(event.event_type == "search_success" for event in events),
        "visits": sum(event.event_type == "visit" for event in events),
        "url": _bale_search_link(bot_username, row.short_id),
        "preparation": preparation,
    }


def _bale_search_link(username: str, short_id: str) -> str:
    username = str(username or "").strip().lstrip("@")
    if not re.fullmatch(r"[A-Za-z0-9_]{3,64}", username):
        return ""
    return f"https://ble.ir/{username}?start={quote(short_id, safe='_-')}"


def _safe_region_ids(value: str | None) -> list[str]:
    try:
        parsed = json.loads(value or "[]")
    except (TypeError, ValueError):
        return []
    return list(dict.fromkeys(str(item).strip() for item in parsed if str(item).strip())) if isinstance(parsed, list) else []


def _search_link_options(area_data: dict | None = None, region_groups: list[RegionGroup] | None = None) -> dict:
    area_data = area_data or {"areas": [], "error": "فهرست مناطق هنوز دریافت نشده است."}
    return {
        "trades": [{"value": "خرید", "label": "خرید"}, {"value": "رهن و اجاره", "label": "رهن و اجاره"}],
        # Keep catalog and link-builder choices aligned with the validated API IDs.
        "deed_types": [{"value": value, "label": label} for value, label in SUPPORTED_DEED_TYPES.items()],
        "property_types": [
            {"value": "آپارتمان", "label": "آپارتمان"},
            {"value": "خانه", "label": "خانه ویلایی"},
            {"value": "مغازه", "label": "مغازه"},
        ],
        "areas": [{"value": item["id"], "label": item["name"]} for item in area_data.get("areas", [])],
        "region_groups": [
            {"id": row.id, "name": row.name, "region_ids": _safe_region_ids(row.region_ids_json), "region_count": len(_safe_region_ids(row.region_ids_json))}
            for row in (region_groups or [])
        ],
        "area_source_id": area_data.get("source_id", ""),
        "area_source_version": area_data.get("source_version", ""),
        "area_source_cached": bool(area_data.get("cached")),
        "area_source_stale": bool(area_data.get("stale")),
        "area_last_valid_at": area_data.get("last_valid_at"),
        "area_source_error": area_data.get("error"),
        "source_error": area_data.get("error"),
        "unsupported_note": "در نسخهٔ فعلی منبع، فیلتر سن بنا و امکانات در مسیر جستجوی واقعی وجود ندارد؛ فیلتر پنهان یا حدسی اعمال نمی‌شود.",
    }


@app.get("/api/admin/bots/{bot_id}/search-links")
async def admin_search_links(bot_id: str, _: dict = Depends(require_superadmin), mode: str = "filters") -> dict:
    with session_scope() as db:
        tenant = _tenant_for(db, bot_id, _)
        identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id))
        username = identity.username if identity else ""
        rows = db.scalars(select(BotSearchLink).where(BotSearchLink.bot_id == bot_id).order_by(BotSearchLink.created_at.desc())).all()
        # Code collections have no area filter. In particular, do not let a
        # region-source timeout block their polling or the web event loop.
        area_data = ({"areas": [], "error": None} if mode == "codes"
                     else await run_in_threadpool(area_options_for_bot, bot_id))
        groups = db.scalars(select(RegionGroup).order_by(RegionGroup.name)).all()
        enabled, max_codes = management.code_link_policy(tenant)
        return {"bot_id": bot_id, "bot_username": username, "code_links_enabled": enabled,
                "code_links_max_codes": max_codes, "options": _search_link_options(area_data, groups),
                "links": [_search_link_view(db, row, username) for row in rows]}


@app.post("/api/admin/bots/{bot_id}/search-links")
async def create_admin_search_link(bot_id: str, payload: SearchLinkRequest, csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None, session: dict = Depends(require_superadmin)) -> dict:
    if not _csrf_ok(payload.csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        tenant = _tenant_for(db, bot_id, session)
        if tenant.bot_type != "advisor":
            raise HTTPException(status_code=422, detail="لینک‌ساز فقط برای بات مشاور است")
        filters = _search_link_filters(payload, bot_id, db)
        if filters.get("mode") == "codes":
            from core.management import create_code_link
            from core.management_access import panel_actor
            result = create_code_link(db, tenant, panel_actor(session), filters["codes"], payload.title,
                                      payload.expires_at, reuse=False, cache_marker=mark_link_preparing)
            row = db.scalar(select(BotSearchLink).where(BotSearchLink.bot_id == bot_id, BotSearchLink.short_id == result["short_id"]))
            identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id))
            return {"ok": True, "link": _search_link_view(db, row, identity.username if identity else "")}
        from core.management import create_filter_link
        from core.management_access import panel_actor
        expires_at = payload.expires_at
        if expires_at and expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        shared_row = create_filter_link(
            db, tenant, panel_actor(session), filters, payload.title, expires_at,
            cache_marker=mark_link_preparing,
            created_by=int(session["owner_id"]),
        )
        shared_identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id))
        return {"ok": True, "link": _search_link_view(db, shared_row, shared_identity.username if shared_identity else "")}
        identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id))
        username = (identity.username if identity else "").strip().lstrip("@")
        if not _bale_search_link(username, "check"):
            raise HTTPException(status_code=422, detail="نام کاربری بات در بله برای ساخت لینک ثبت نشده است")
        short_id = ""
        for _ in range(8):
            candidate = secrets.token_urlsafe(7).rstrip("=")
            if not db.scalar(select(BotSearchLink.id).where(BotSearchLink.bot_id == bot_id, BotSearchLink.short_id == candidate)):
                short_id = candidate
                break
        if not short_id:
            raise HTTPException(status_code=503, detail="ساخت شناسهٔ کوتاه انجام نشد")
        expires_at = payload.expires_at
        if expires_at and expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        row = BotSearchLink(bot_id=bot_id, short_id=short_id, title=payload.title.strip(), filters_json=json.dumps(filters, ensure_ascii=False), expires_at=expires_at, created_by=int(session["owner_id"]))
        db.add(row)
        db.flush()
        mark_link_preparing(bot_id, short_id, filters, tenant.environment)
        db.add(AdminAudit(owner_id=int(session["owner_id"]), action="bot.search_link.created", target=bot_id, detail=f"link={short_id}"))
        return {"ok": True, "link": _search_link_view(db, row, username)}


@app.put("/api/admin/bots/{bot_id}/search-links/{short_id}")
async def update_admin_search_link(bot_id: str, short_id: str, payload: SearchLinkRequest, csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None, session: dict = Depends(require_superadmin)) -> dict:
    if not _csrf_ok(payload.csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        tenant = _tenant_for(db, bot_id, session)
        if tenant.bot_type != "advisor":
            raise HTTPException(status_code=422, detail="لینک‌ساز فقط برای بات مشاور است")
        row = db.scalar(select(BotSearchLink).where(BotSearchLink.bot_id == bot_id, BotSearchLink.short_id == short_id))
        if row is None:
            raise HTTPException(status_code=404, detail="link not found")
        identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id))
        username = (identity.username if identity else "").strip().lstrip("@")
        if not _bale_search_link(username, "check"):
            raise HTTPException(status_code=422, detail="نام کاربری بات در بله برای ساخت لینک ثبت نشده است")
        filters = _search_link_filters(payload, bot_id, db)
        expires_at = payload.expires_at
        if expires_at and expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if filters.get("mode") == "codes":
            from core.management import update_link
            from core.management_access import panel_actor, AccessDenied
            if payload.version is None:
                raise HTTPException(status_code=409, detail="نسخهٔ لینک ارسال نشده است؛ فهرست را دوباره دریافت کنید")
            try:
                updated = update_link(
                    db, tenant, panel_actor(session), short_id, filters, payload.title,
                    expires_at, payload.version, cache_marker=mark_link_preparing,
                )
            except AccessDenied as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from None
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from None
            return {"ok": True, "link": _search_link_view(db, updated, username)}
        row.title = payload.title.strip()
        if payload.version is not None and int(row.content_version or 1) != payload.version:
            raise HTTPException(status_code=409, detail="نسخهٔ لینک تغییر کرده است؛ فهرست را دوباره دریافت کنید")
        unchanged_codes = filters.get("mode") == "codes" and json.loads(row.filters_json or "{}") == filters
        row.filters_json = json.dumps(filters, ensure_ascii=False)
        row.expires_at = expires_at
        row.content_version = int(row.content_version or 1) + 1
        if not unchanged_codes:
            mark_link_preparing(bot_id, short_id, filters, tenant.environment)
        db.add(AdminAudit(owner_id=int(session["owner_id"]), action="bot.search_link.updated", target=bot_id, detail=f"link={short_id}"))
        return {"ok": True, "link": _search_link_view(db, row, username)}


@app.post("/api/admin/bots/{bot_id}/search-links/{short_id}/deactivate")
async def deactivate_admin_search_link(bot_id: str, short_id: str, payload: dict, csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None, session: dict = Depends(require_superadmin)) -> dict:
    if not _csrf_ok(str(payload.get("csrf_token", "")), csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        _tenant_for(db, bot_id, session)
        row = db.scalar(select(BotSearchLink).where(BotSearchLink.bot_id == bot_id, BotSearchLink.short_id == short_id))
        if row is None:
            raise HTTPException(status_code=404, detail="link not found")
        row.is_active = False
        db.add(AdminAudit(owner_id=int(session["owner_id"]), action="bot.search_link.deactivated", target=bot_id, detail=f"link={short_id}"))
        return {"ok": True, "active": False}


@app.post("/api/admin/bots/{bot_id}/search-links/{short_id}/retry")
async def retry_admin_search_link(bot_id: str, short_id: str, payload: dict, csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None, session: dict = Depends(require_superadmin)) -> dict:
    if not _csrf_ok(str(payload.get("csrf_token", "")), csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        _tenant_for(db, bot_id, session)
        pair = db.execute(select(BotSearchLink, Tenant).join(Tenant, Tenant.bot_id == BotSearchLink.bot_id).where(BotSearchLink.bot_id == bot_id, BotSearchLink.short_id == short_id)).first()
        if pair is None:
            raise HTTPException(status_code=404, detail="link not found")
        row, tenant = pair
        if not row.is_active:
            raise HTTPException(status_code=409, detail="این لینک غیرفعال است")
        filters = json.loads(row.filters_json or "{}")
        status = mark_link_preparing(bot_id, short_id, filters, tenant.environment)
        db.add(AdminAudit(owner_id=int(session["owner_id"]), action="bot.search_link.retry", target=bot_id, detail=f"link={short_id}"))
        return {"ok": True, "preparation": status}


@app.post("/api/admin/link-cache-refresh/settings")
async def save_link_cache_refresh_settings(
    bot_id: Annotated[str, Form(min_length=1)],
    schedule_time: Annotated[str, Form(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")],
    enabled: Annotated[str, Form()] = "0",
    csrf_token: Annotated[str, Form(min_length=1)] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        _tenant_for(db, bot_id, session)
        _audit(db, session, "search_link.refresh_settings", bot_id, f"enabled={enabled == '1'} time={schedule_time}")
    update_schedule(enabled=enabled == "1", schedule_time=schedule_time)
    return RedirectResponse(f"/admin/bots/{quote(bot_id)}#links", status_code=303)


@app.post("/api/admin/link-cache-refresh/run")
async def manual_link_cache_refresh(
    bot_id: Annotated[str, Form(min_length=1)],
    csrf_token: Annotated[str, Form(min_length=1)] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        _tenant_for(db, bot_id, session)
        _audit(db, session, "search_link.refresh_requested", bot_id, "manual safe refresh")
    result = await run_in_threadpool(run_refresh, bot_id=bot_id)
    suffix = "refresh_busy=1" if not result.acquired else f"refresh_done={result.refreshed_count}&refresh_failed={result.failed_count}"
    return RedirectResponse(f"/admin/bots/{quote(bot_id)}?{suffix}#links", status_code=303)


def _normalize_advisor_phone(value: str) -> str:
    phone = value.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")).replace(" ", "").replace("-", "")
    if phone.startswith("+98"):
        phone = "0" + phone[3:]
    if not re.fullmatch(r"09\d{9}", phone):
        raise HTTPException(status_code=422, detail="شماره تماس باید با 09 و 11 رقم وارد شود")
    return phone


@app.post("/api/tenants/{bot_id}/contact")
async def update_advisor_contact(
    bot_id: str,
    advisor_name: Annotated[str, Form(min_length=1, max_length=200)],
    advisor_phone: Annotated[str, Form(min_length=10, max_length=20)],
    csrf_token: Annotated[str, Form(min_length=1)],
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_owner_or_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    phone = _normalize_advisor_phone(advisor_phone)
    with session_scope() as db:
        tenant = _tenant_for(db, bot_id, session)
        if tenant.bot_type != "advisor":
            raise HTTPException(status_code=409, detail="اطلاعات تماس فقط برای بات مشاور قابل تنظیم است")
        config = _tenant_config(tenant)
        config["advisor_name"] = advisor_name.strip()
        config["advisor_phone"] = phone
        config["contact_apply_status"] = "pending_external_sync" if tenant.execution_mode == "external" else "pending_runtime_reload"
        _save_tenant_config(tenant, config)
        db.add(AdminAudit(owner_id=int(session["owner_id"]), action="bot.owner_profile.updated", target=bot_id, detail="advisor contact updated from web panel"))
    destination = "/admin/bots/" + quote(bot_id, safe="") if session.get("role") == "superadmin" else "/panel"
    return RedirectResponse(destination, status_code=303)


@app.post("/api/admin/bots/{bot_id}/owner-account")
async def update_bot_owner_account(
    bot_id: str,
    owner_id: Annotated[int, Form()],
    confirm_change: Annotated[str, Form()] = "",
    csrf_token: Annotated[str, Form(min_length=1)] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    """Assign an existing owner only after explicit confirmation; never touches polling."""
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        tenant = _tenant_for(db, bot_id, session)
        account = db.get(Owner, owner_id)
        if account is None or account.role != "owner" or not account.is_active:
            raise HTTPException(status_code=409, detail="حساب Owner فعال و معتبر انتخاب نشده است")
        old_owner_id = tenant.owner_id
        if old_owner_id == account.id:
            _audit(db, session, "bot.owner_assignment.unchanged", bot_id, f"owner_id={account.id}")
            return RedirectResponse(f"/admin/bots/{quote(bot_id, safe='')}?owner_saved=unchanged#owner-management", status_code=303)
        if confirm_change != "yes":
            raise HTTPException(status_code=409, detail="تغییر مالک نیازمند تأیید صریح مدیر است")
        tenant_identity = db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.tenant_id == tenant.id))
        if tenant_identity:
            tenant_identity.status = "revoked"
            tenant_identity.reporter_chat_id = None
            tenant_identity.reporter_bot_id = None
            tenant_identity.reporter_enabled = False
        config = _tenant_config(tenant)
        config.pop("bale_owner_id", None)
        config.pop("bale_owner_chat_id", None)
        _save_tenant_config(tenant, config)
        tenant.owner_id = account.id
        _audit(db, session, "bot.owner_assignment.changed", bot_id, json.dumps({
            "old_owner_id": old_owner_id, "new_owner_id": account.id,
            "previous_tenant_identity_revoked": bool(tenant_identity),
        }))
    return RedirectResponse(f"/admin/bots/{quote(bot_id, safe='')}?owner_saved=changed#owner-management", status_code=303)


@app.get("/api/tenants/{bot_id}/reporter-status")
async def tenant_reporter_status(bot_id: str, session: dict = Depends(require_owner_or_superadmin)) -> dict:
    """Read readiness from the database only; never sends or starts a process."""
    with session_scope() as db:
        tenant = _tenant_for(db, bot_id, session)
        result = _reporter_connection_view(db, tenant)
        _audit(db, session, "reporter.connection.checked", bot_id, "database-only readiness check")
        return result


@app.get("/api/tenants/{bot_id}/reporter-history")
async def tenant_reporter_history(bot_id: str, session: dict = Depends(require_owner_or_superadmin)) -> dict:
    with session_scope() as db:
        tenant = _tenant_for(db, bot_id, session)
        rows = _reporter_history_view(db, tenant, limit=100)
        _audit(db, session, "reporter.history.viewed", bot_id, f"rows={len(rows)}")
        return {"bot_id": bot_id, "rows": rows}


def _recipient_view(row: ReporterRecipient) -> dict:
    raw = str(row.bale_chat_id or "")
    masked = (raw[:2] + "…" + raw[-4:]) if len(raw) > 6 else ("••••" if raw else "")
    return {
        "id": row.id, "display_name": row.display_name or raw,
        "destination_type": row.destination_type, "bale_chat_id": masked,
        "enabled": bool(row.enabled), "consultation_enabled": bool(row.consultation_enabled),
        "visit_enabled": bool(row.visit_enabled), "verification_status": row.verification_status,
        "can_post": bool(row.can_post), "last_success_at": row.last_success_at.isoformat() if row.last_success_at else None,
        "last_error": row.last_error or "", "verified_at": row.verified_at.isoformat() if row.verified_at else None,
    }


async def _verify_recipient_destination(db, tenant: Tenant, payload: ReporterRecipientRequest) -> dict:
    """Resolve and verify a destination through Bale metadata; never trust an ID alone."""
    chat_id = normalize_digits(payload.chat_id).replace("-", "-")
    if not re.fullmatch(r"-?[0-9]+", chat_id) or int(chat_id) == 0:
        raise HTTPException(status_code=422, detail="شناسهٔ گفت‌وگو معتبر نیست")
    reporter = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
    if (not reporter or reporter.status != "active" or reporter.connection_status != "verified"
            or not reporter.token_ciphertext or not reporter.bale_bot_id):
        raise HTTPException(status_code=409, detail="بات گزارشگر مرکزی فعال و تأییدشده نیست")
    if payload.destination_type == "private_user":
        user_id = normalize_digits(payload.bale_user_id or "")
        member = db.scalar(select(BotUser).where(BotUser.bot_id == tenant.bot_id,
                                                   BotUser.bale_user_id == user_id,
                                                   BotUser.chat_id == chat_id))
        if not user_id or member is None:
            raise HTTPException(status_code=409, detail="کاربر خصوصی باید از تعامل واقعی همین بات انتخاب شود")
    client = None
    try:
        token = decrypt_token(reporter.token_ciphertext)
        client = default_client_factory(token)
        chat = await client.get_chat(chat_id)
        actual_type = str(getattr(chat, "type", "") or "").lower()
        expected = "private" if payload.destination_type == "private_user" else payload.destination_type
        if expected == "group":
            accepted_types = {"group", "supergroup"}
        else:
            accepted_types = {expected}
        if actual_type not in accepted_types:
            raise HTTPException(status_code=422, detail="نوع گفت‌وگو با مقصد انتخاب‌شده مطابقت ندارد")
        if payload.destination_type in {"group", "channel"}:
            member_info = await client.get_chat_member(chat_id, reporter.bale_bot_id)
            member_status = str(getattr(member_info, "status", "") or "").lower()
            can_post = member_status in {"creator", "administrator"} and getattr(member_info, "can_post_messages", True) is not False
            if actual_type == "group" and member_status == "member":
                can_post = True
            if not can_post:
                raise HTTPException(status_code=409, detail="بات گزارشگر در این مقصد دسترسی ارسال ندارد")
        name = payload.display_name.strip()
        if not name:
            name = " ".join(x for x in (getattr(chat, "first_name", ""), getattr(chat, "last_name", "")) if x).strip()
            name = name or getattr(chat, "title", None) or getattr(chat, "username", None) or chat_id
        return {"chat_id": chat_id, "name": name, "can_post": True, "reporter_id": reporter.id}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=422, detail="مقصد در بله قابل تأیید نیست") from exc
    finally:
        try:
            await client.aclose()
        except Exception:
            pass


@app.get("/api/admin/bots/{bot_id}/report-recipients")
async def list_report_recipients(bot_id: str, session: dict = Depends(require_superadmin)) -> dict:
    with session_scope() as db:
        tenant = _tenant_for(db, bot_id, session)
        rows = db.scalars(select(ReporterRecipient).where(ReporterRecipient.tenant_id == tenant.id).order_by(ReporterRecipient.id)).all()
        return {"recipients": [_recipient_view(row) for row in rows]}


@app.post("/api/admin/bots/{bot_id}/report-recipients")
async def add_report_recipient(bot_id: str, payload: ReporterRecipientRequest,
                               csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
                               session: dict = Depends(require_superadmin)) -> dict:
    if not _csrf_ok(payload.csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        tenant = _tenant_for(db, bot_id, session)
        if tenant.bot_type != "advisor":
            raise HTTPException(status_code=409, detail="دریافت‌کننده فقط برای بات مشاور قابل تنظیم است")
        verified = await _verify_recipient_destination(db, tenant, payload)
        duplicate = db.scalar(select(ReporterRecipient).where(ReporterRecipient.tenant_id == tenant.id,
                                                              ReporterRecipient.bale_chat_id == verified["chat_id"]))
        if duplicate:
            raise HTTPException(status_code=409, detail="این مقصد قبلاً برای همین بات ثبت شده است")
        row = ReporterRecipient(tenant_id=tenant.id, reporter_id=verified["reporter_id"],
            destination_type=payload.destination_type, display_name=verified["name"],
            bale_chat_id=verified["chat_id"], bale_user_id=normalize_digits(payload.bale_user_id or "") or None,
            enabled=True, consultation_enabled=payload.consultation_enabled, visit_enabled=payload.visit_enabled,
            verification_status="verified", verification_method="bale_chat_metadata", can_post=True,
            verified_at=datetime.now(timezone.utc), verified_by=int(session["owner_id"]))
        db.add(row)
        try:
            db.flush()
        except IntegrityError as exc:
            raise HTTPException(status_code=409, detail="این مقصد قبلاً ثبت شده است") from exc
        _audit(db, session, "reporter.recipient.created", bot_id, json.dumps({"recipient_id": row.id, "type": row.destination_type}))
        return {"ok": True, "recipient": _recipient_view(row)}


@app.patch("/api/admin/bots/{bot_id}/report-recipients/{recipient_id}")
async def update_report_recipient(bot_id: str, recipient_id: int, payload: dict,
                                  csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
                                  session: dict = Depends(require_superadmin)) -> dict:
    if not _csrf_ok(str(payload.get("csrf_token", "")), csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        tenant = _tenant_for(db, bot_id, session)
        row = db.scalar(select(ReporterRecipient).where(ReporterRecipient.id == recipient_id, ReporterRecipient.tenant_id == tenant.id))
        if row is None:
            raise HTTPException(status_code=404, detail="دریافت‌کننده پیدا نشد")
        for field in ("display_name", "enabled", "consultation_enabled", "visit_enabled"):
            if field in payload:
                value = payload[field]
                if field == "display_name":
                    value = str(value).strip()[:240]
                elif not isinstance(value, bool):
                    value = str(value).strip().lower() in {"1", "true", "yes", "on"}
                setattr(row, field, value)
        _audit(db, session, "reporter.recipient.updated", bot_id, f"recipient_id={recipient_id}")
        return {"ok": True, "recipient": _recipient_view(row)}


@app.post("/api/admin/bots/{bot_id}/report-recipients/{recipient_id}/check")
async def check_report_recipient(bot_id: str, recipient_id: int,
                                 payload: dict,
                                 csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
                                 session: dict = Depends(require_superadmin)) -> dict:
    if not _csrf_ok(str(payload.get("csrf_token", "")), csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        tenant = _tenant_for(db, bot_id, session)
        row = db.scalar(select(ReporterRecipient).where(ReporterRecipient.id == recipient_id, ReporterRecipient.tenant_id == tenant.id))
        if row is None:
            raise HTTPException(status_code=404, detail="دریافت‌کننده پیدا نشد")
        probe = ReporterRecipientRequest(csrf_token=payload.get("csrf_token", ""), destination_type=row.destination_type,
                                         display_name=row.display_name, chat_id=row.bale_chat_id, bale_user_id=row.bale_user_id)
        verified = await _verify_recipient_destination(db, tenant, probe)
        row.can_post, row.verification_status, row.verified_at, row.last_error = True, "verified", datetime.now(timezone.utc), ""
        row.display_name = verified["name"]
        _audit(db, session, "reporter.recipient.checked", bot_id, f"recipient_id={recipient_id}")
        return {"ok": True, "recipient": _recipient_view(row)}


@app.post("/api/admin/bots/{bot_id}/report-recipients/{recipient_id}/disable")
async def disable_report_recipient(bot_id: str, recipient_id: int, payload: dict,
                                   csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
                                   session: dict = Depends(require_superadmin)) -> dict:
    if not _csrf_ok(str(payload.get("csrf_token", "")), csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        tenant = _tenant_for(db, bot_id, session)
        row = db.scalar(select(ReporterRecipient).where(ReporterRecipient.id == recipient_id, ReporterRecipient.tenant_id == tenant.id))
        if row is None:
            raise HTTPException(status_code=404, detail="دریافت‌کننده پیدا نشد")
        row.enabled = False
        _audit(db, session, "reporter.recipient.disabled", bot_id, f"recipient_id={recipient_id}")
        return {"ok": True, "recipient": _recipient_view(row)}


@app.delete("/api/admin/bots/{bot_id}/report-recipients/{recipient_id}")
async def delete_report_recipient(bot_id: str, recipient_id: int, payload: dict,
                                  csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
                                  session: dict = Depends(require_superadmin)) -> dict:
    if not _csrf_ok(str(payload.get("csrf_token", "")), csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        tenant = _tenant_for(db, bot_id, session)
        row = db.scalar(select(ReporterRecipient).where(ReporterRecipient.id == recipient_id, ReporterRecipient.tenant_id == tenant.id))
        if row is None:
            raise HTTPException(status_code=404, detail="دریافت‌کننده پیدا نشد")
        row.enabled, row.verification_status, row.can_post = False, "revoked", False
        _audit(db, session, "reporter.recipient.revoked", bot_id, f"recipient_id={recipient_id}")
        return {"ok": True}


@app.post("/api/admin/bots/{bot_id}/owner-identity")
async def update_owner_identity(
    bot_id: str,
    bale_user_id: Annotated[str, Form(min_length=1, max_length=100)],
    bale_chat_id: Annotated[str | None, Form()] = None,
    owner_id: Annotated[int | None, Form()] = None,
    confirm_owner_change: Annotated[str, Form()] = "",
    csrf_token: Annotated[str, Form(min_length=1)] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    """Map a verified human Bale identity; this never starts polling."""
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    user_id = normalize_digits(bale_user_id)
    chat_id = normalize_digits(bale_chat_id)
    if not re.fullmatch(r"[0-9]+", user_id) or int(user_id) <= 0:
        raise HTTPException(status_code=422, detail="کاربر بله را از فهرست کاربران همین بات انتخاب کنید")
    if chat_id and (not chat_id.lstrip("-").isdigit() or int(chat_id) == 0):
        raise HTTPException(status_code=422, detail="Bale chat id must be numeric")
    with session_scope() as db:
        tenant = _tenant_for(db, bot_id, session)
        old_owner_id = tenant.owner_id
        if owner_id is not None:
            account = db.get(Owner, owner_id)
            if account is None or not account.is_active or account.role != "owner":
                raise HTTPException(status_code=409, detail="حساب فعال صاحب بات انتخاب نشده است")
            if tenant.owner_id != account.id and confirm_owner_change != "yes":
                raise HTTPException(status_code=409, detail="تغییر مالک نیازمند تأیید صریح مدیر است")
            tenant.owner_id = account.id
        existing = db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.bale_user_id == user_id))
        if existing and existing.tenant_id != tenant.id:
            raise HTTPException(status_code=409, detail="Bale owner identity is mapped to another bot")
        member = db.scalar(select(BotUser).where(BotUser.bot_id == bot_id, BotUser.bale_user_id == user_id))
        observed = db.scalar(select(Event).where(Event.bot_id == bot_id, Event.bale_user_id == user_id,
            Event.event_type.in_(("message.received", "callback.received")),
            Event.dedupe_key.like("runtime:" + bot_id + ":%"),
        ).order_by(Event.occurred_at.desc(), Event.id.desc()).limit(1))
        if tenant.owner_id is None:
            raise HTTPException(status_code=409, detail="ابتدا حساب صاحب بات را تعیین کنید")
        owner_account = db.get(Owner, tenant.owner_id)
        if owner_account is None or not owner_account.is_active:
            raise HTTPException(status_code=409, detail="حساب صاحب بات فعال نیست")
        if member is None or observed is None:
            raise HTTPException(status_code=409, detail="شناسهٔ کاربر از پیام واقعی این بات تأیید نشده؛ صاحب بات ابتدا /start بفرستد")
        observed_chat = str(json.loads(observed.payload_json or "{}").get("chat_id") or "").strip()
        if not observed_chat.isdigit() or int(observed_chat) <= 0:
            raise HTTPException(status_code=409, detail="پیام تأیید هویت باید در گفت‌وگوی خصوصی همان بات دریافت شود")
        if chat_id and chat_id != observed_chat:
            raise HTTPException(status_code=409, detail="شناسهٔ چت با پیام دریافت‌شدهٔ کاربر تطبیق ندارد")
        chat_id = observed_chat
        identity = db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.tenant_id == tenant.id))
        old_user_id = identity.bale_user_id if identity else None
        if identity is None:
            identity = BaleOwnerIdentity(tenant_id=tenant.id)
            db.add(identity)
        if old_owner_id != tenant.owner_id or old_user_id != user_id:
            identity.reporter_chat_id = None
            identity.reporter_bot_id = None
            identity.reporter_enabled = False
        config = _tenant_config(tenant)
        identity.owner_id = tenant.owner_id
        identity.bale_user_id = user_id
        identity.bale_chat_id = chat_id or None
        identity.phone_snapshot = str(config.get("advisor_phone") or "").strip() or None
        identity.status = "verified"
        identity.verification_method = "superadmin_mapping"
        identity.verified_by = int(session["owner_id"])
        identity.verified_at = datetime.now(timezone.utc)
        config["bale_owner_id"] = user_id
        if chat_id:
            config["bale_owner_chat_id"] = chat_id
        else:
            config.pop("bale_owner_chat_id", None)
        _save_tenant_config(tenant, config)
        db.add(AdminAudit(owner_id=int(session["owner_id"]), action="bot.owner_identity.mapped", target=bot_id,
            detail=json.dumps({"old_bale_user_id": old_user_id, "new_bale_user_id": user_id,
                "old_owner_id": old_owner_id, "new_owner_id": tenant.owner_id,
                "verification": "observed_sender_confirmed_by_superadmin"})))
    return RedirectResponse("/admin/bots/" + quote(bot_id, safe=""), status_code=303)


@app.get("/api/admin/bots/{bot_id}/owner-candidates")
async def admin_owner_candidates(bot_id: str, q: str = "", page: int = 1,
                                 session: dict = Depends(require_superadmin)) -> dict:
    with session_scope() as db:
        _tenant_for(db, bot_id, session)
        result = owner_candidates(db, bot_id, q=q, page=page)
        _audit(db, session, "bot.owner_candidates.viewed", bot_id, "same-bot observed senders viewed")
        return result


def _placeholder_section(request: Request, session: dict, title: str, description: str, empty_title: str, empty_text: str, kicker: str = "مدیریت"):
    return _user_template(request, session, title, template="section_placeholder.html", section={"title": title, "description": description, "empty_title": empty_title, "empty_text": empty_text, "kicker": kicker, "headers": [], "rows": []})


def _audit(db, session: dict, action: str, target: str, detail: str = "") -> None:
    owner_id = session.get("owner_id")
    db.add(AdminAudit(owner_id=int(owner_id) if owner_id is not None else None, action=action, target=target, detail=detail))


def _ops_template(request: Request, session: dict, title: str, section: dict) -> HTMLResponse:
    return _user_template(request, session, title, template="admin_data.html", section=section)


def _admin_csrf(request: Request) -> str:
    token = request.cookies.get(CSRF_COOKIE)
    return token if token and verify_csrf(token) else issue_csrf()


def _owner_username(value: str) -> str:
    """Normalize a panel username without broadening the accepted account format."""
    username = str(value or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9_.@+-]{3,160}", username):
        raise HTTPException(status_code=422, detail="نام کاربری باید حداقل ۳ نویسه و فقط شامل حروف انگلیسی، عدد و . _ - @ + باشد")
    return username


def _reporter_connection_view(db, tenant: Tenant) -> dict:
    """Read the exact owner/reporter readiness used by the delivery path.

    Reporter subscriptions are owner-scoped in ``deliver_report``.  Prefer the
    identity observed on this tenant, then a verified identity belonging to the
    same owner on another authorized tenant.  No external call is made here.
    """
    owner = db.get(Owner, tenant.owner_id) if tenant.owner_id else None
    reporter = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
    identities = []
    if owner:
        identities = db.scalars(select(BaleOwnerIdentity).where(
            BaleOwnerIdentity.owner_id == owner.id,
        ).order_by(
            (BaleOwnerIdentity.tenant_id == tenant.id).desc(),
            BaleOwnerIdentity.verified_at.desc(),
        )).all()
    identity = next((row for row in identities if row.status == "verified"), None)
    source_tenant = db.get(Tenant, identity.tenant_id) if identity else None
    owner_connected = bool(owner and owner.role == "owner" and owner.is_active)
    identity_verified = bool(identity and identity.verification_method in {"superadmin_mapping", "admin_mapping"}
                             and identity.verified_by is not None)
    identity_matches = bool(identity_verified and identity.owner_id == tenant.owner_id and source_tenant
                            and source_tenant.owner_id == tenant.owner_id and source_tenant.bot_type == "advisor"
                            and source_tenant.status in {"active", "connection_verified", "running"})
    reporter_active = bool(reporter and reporter.status == "active" and reporter.connection_status == "verified"
                           and reporter.token_ciphertext and reporter.bale_bot_id)
    reporter_chat_registered = bool(identity and identity.reporter_chat_id)
    notifications_enabled = bool(identity and identity.reporter_enabled and reporter
                                 and identity.reporter_bot_id == str(reporter.bale_bot_id or ""))
    ready = all((owner_connected, identity_verified, identity_matches, reporter_chat_registered,
                 notifications_enabled, reporter_active))
    if not owner_connected:
        reason = "حساب Owner فعال و متصل به این بات نیست."
    elif not identity_verified:
        reason = "هویت بله مالک هنوز از یک پیام واقعی همین مالک تأیید نشده است."
    elif not identity_matches:
        reason = "هویت بله تأییدشده با حساب Owner این بات مطابقت ندارد."
    elif not reporter_active:
        reason = "بات گزارشگر مرکزی فعال و تأییدشده نیست."
    elif not reporter_chat_registered:
        reason = "هویت مالک تأیید شده، اما هنوز گفت‌وگوی خصوصی گزارشگر ثبت نشده است. مالک باید در بات گزارشگر /start بفرستد."
    elif not notifications_enabled:
        reason = "گفت‌وگوی گزارشگر ثبت شده، اما دریافت اعلان‌ها فعال نیست. مالک باید دوباره /start بفرستد."
    else:
        reason = "گزارشگر برای این مالک فعال است."
    member = None
    if identity:
        member = db.scalar(select(BotUser).where(
            BotUser.bot_id == (source_tenant.bot_id if source_tenant else tenant.bot_id),
            BotUser.bale_user_id == identity.bale_user_id,
        ))
    bale_name = " ".join(x for x in ((member.first_name if member else ""), (member.last_name if member else "")) if x).strip()
    return {
        "ready": ready,
        "reason": reason,
        "owner_connected": owner_connected,
        "identity_verified": identity_verified,
        "identity_matches": identity_matches,
        "reporter_chat_registered": reporter_chat_registered,
        "notifications_enabled": notifications_enabled,
        "reporter_active": reporter_active,
        "owner": {"id": owner.id, "name": owner.display_name or owner.username, "username": owner.username,
                  "active": owner.is_active} if owner else None,
        "identity": {"bale_name": bale_name or "ثبت نشده", "bale_user_id": identity.bale_user_id,
                     "bale_chat_id": identity.bale_chat_id or "", "reporter_chat_id": identity.reporter_chat_id or "",
                     "verified_at": identity.verified_at.isoformat() if identity.verified_at else None} if identity else None,
        "reporter_username": ("@" + reporter.username.lstrip("@")) if reporter and reporter.username else "",
    }


def _reporter_history_view(db, tenant: Tenant, limit: int = 25) -> list[dict]:
    rows = db.scalars(select(ReporterDeliveryLog).where(
        ReporterDeliveryLog.tenant_id == tenant.id,
        ReporterDeliveryLog.event_type.in_(("consultation.request", "visit.request")),
    ).order_by(ReporterDeliveryLog.created_at.desc()).limit(limit)).all()
    recipient_rows = db.scalars(select(ReporterRecipientDelivery).where(
        ReporterRecipientDelivery.tenant_id == tenant.id,
        ReporterRecipientDelivery.event_type.in_(("consultation.request", "visit.request")),
    ).order_by(ReporterRecipientDelivery.created_at.desc()).limit(limit)).all()
    owner_names = {}
    bale_ids = {row.bale_owner_id for row in rows if row.bale_owner_id}
    if bale_ids:
        for identity, owner in db.execute(select(BaleOwnerIdentity, Owner).join(
            Owner, Owner.id == BaleOwnerIdentity.owner_id,
        ).where(BaleOwnerIdentity.bale_user_id.in_(bale_ids))):
            owner_names[identity.bale_user_id] = owner.display_name or owner.username
    event_labels = {"consultation.request": "مشاوره", "visit.request": "بازدید"}
    status_labels = {"delivered": "موفق", "sending": "در انتظار", "pending": "در انتظار", "failed": "ناموفق"}
    result = [{
        "created_at": row.created_at.strftime("%Y-%m-%d %H:%M"),
        "bot_name": tenant.display_name or tenant.bot_id,
        "event_type": event_labels.get(row.event_type, row.event_type),
        "owner": owner_names.get(row.bale_owner_id or "", "ثبت نشده"),
        "status": status_labels.get(row.status, row.status),
        "status_code": row.status,
        "attempts": row.attempts or 0,
        "error": row.error or "",
    } for row in rows]
    for row in recipient_rows:
        recipient = db.get(ReporterRecipient, row.recipient_id)
        result.append({
            "created_at": row.created_at.strftime("%Y-%m-%d %H:%M"),
            "bot_name": tenant.display_name or tenant.bot_id,
            "event_type": event_labels.get(row.event_type, row.event_type),
            "owner": recipient.display_name if recipient else "مقصد ثبت‌شده",
            "status": status_labels.get(row.status, row.status), "status_code": row.status,
            "attempts": row.attempts or 0, "error": row.error or "",
        })
    return sorted(result, key=lambda item: item["created_at"], reverse=True)[:limit]


def _owners_location(*, saved: str = "", error: str = "") -> str:
    values = []
    if saved:
        values.append("saved=" + quote(saved, safe=""))
    if error:
        values.append("error=" + quote(error, safe=""))
    return "/admin/owners" + (("?" + "&".join(values)) if values else "")


@app.get("/admin/owners", response_class=HTMLResponse)
async def admin_owners(request: Request, q: str = "", status: str = "", session: dict = Depends(require_superadmin)) -> HTMLResponse:
    csrf = _admin_csrf(request)
    with session_scope() as db:
        query = select(Owner).where(Owner.role == "owner")
        if q.strip():
            needle = f"%{q.strip()}%"
            query = query.where(Owner.display_name.ilike(needle) | Owner.username.ilike(needle))
        if status == "active":
            query = query.where(Owner.is_active.is_(True))
        elif status == "inactive":
            query = query.where(Owner.is_active.is_(False))
        owners = db.scalars(query.order_by(Owner.created_at.desc(), Owner.id.desc())).all()
        rows = []
        for owner in owners:
            bots = db.scalars(select(Tenant).where(Tenant.owner_id == owner.id, Tenant.status != "archived").order_by(Tenant.display_name)).all()
            identities = db.scalars(select(BaleOwnerIdentity).where(BaleOwnerIdentity.owner_id == owner.id)).all()
            verified = next((item for item in identities if item.status == "verified" and item.verified_by is not None
                             and item.verification_method in {"superadmin_mapping", "admin_mapping"}), None)
            reporter_ready = any(_reporter_connection_view(db, bot)["ready"] for bot in bots)
            rows.append({
                "id": owner.id, "display_name": owner.display_name or "ثبت نشده", "username": owner.username,
                "is_active": owner.is_active, "created_at": owner.created_at.strftime("%Y-%m-%d %H:%M"),
                "bots": [{"bot_id": bot.bot_id, "name": bot.display_name or bot.bot_id} for bot in bots],
                "bale_connected": bool(verified), "bale_user_id": verified.bale_user_id if verified else "",
                "reporter_connected": reporter_ready,
            })
        _audit(db, session, "owners.list.viewed", "owners", "owner accounts list viewed")
    response = _user_template(request, session, "مدیریت مالکان", template="owners.html", owners=rows,
        csrf_token=csrf, q=q, status=status, saved=request.query_params.get("saved", ""),
        error=request.query_params.get("error", ""))
    if not request.cookies.get(CSRF_COOKIE) or not verify_csrf(request.cookies.get(CSRF_COOKIE)):
        response.set_cookie(CSRF_COOKIE, csrf, httponly=False, samesite="lax",
                            secure=APP_BASE_URL.startswith("https://"), max_age=SESSION_TTL_SECONDS)
    return response


@app.post("/api/admin/owners")
async def create_owner_account(
    display_name: Annotated[str, Form(min_length=1, max_length=200)],
    username: Annotated[str, Form(min_length=3, max_length=160)],
    password: Annotated[str, Form(min_length=8, max_length=300)],
    password_confirm: Annotated[str, Form(min_length=8, max_length=300)],
    is_active: Annotated[str, Form()] = "0",
    csrf_token: Annotated[str, Form(min_length=1)] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    normalized = _owner_username(username)
    if password != password_confirm:
        return RedirectResponse(_owners_location(error="password_mismatch"), status_code=303)
    with session_scope() as db:
        if db.scalar(select(Owner.id).where(func.lower(Owner.username) == normalized)):
            return RedirectResponse(_owners_location(error="duplicate_username"), status_code=303)
        owner = Owner(username=normalized, display_name=display_name.strip(), password_hash=hash_password(password),
                      role="owner", is_active=is_active == "1")
        db.add(owner)
        db.flush()
        _audit(db, session, "owner.created", str(owner.id), json.dumps({"username": normalized, "active": owner.is_active}))
    return RedirectResponse(_owners_location(saved="created"), status_code=303)


@app.post("/api/admin/owners/{owner_id}/update")
async def update_owner_account(
    owner_id: int,
    display_name: Annotated[str, Form(min_length=1, max_length=200)],
    username: Annotated[str, Form(min_length=3, max_length=160)],
    is_active: Annotated[str, Form()] = "0",
    confirm_status_change: Annotated[str, Form()] = "",
    csrf_token: Annotated[str, Form(min_length=1)] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    normalized = _owner_username(username)
    with session_scope() as db:
        owner = db.get(Owner, owner_id)
        if owner is None or owner.role != "owner":
            raise HTTPException(status_code=404, detail="حساب مالک پیدا نشد")
        duplicate = db.scalar(select(Owner.id).where(func.lower(Owner.username) == normalized, Owner.id != owner.id))
        if duplicate:
            return RedirectResponse(_owners_location(error="duplicate_username"), status_code=303)
        active = is_active == "1"
        if active != owner.is_active and confirm_status_change != "yes":
            raise HTTPException(status_code=409, detail="تغییر وضعیت حساب نیازمند تأیید صریح است")
        old = {"username": owner.username, "display_name": owner.display_name, "active": owner.is_active}
        owner.username, owner.display_name, owner.is_active = normalized, display_name.strip(), active
        _audit(db, session, "owner.updated", str(owner.id), json.dumps({"old": old,
            "new": {"username": normalized, "display_name": owner.display_name, "active": active}}, ensure_ascii=False))
    return RedirectResponse(_owners_location(saved="updated"), status_code=303)


@app.post("/api/admin/owners/{owner_id}/password")
async def reset_owner_password(
    owner_id: int,
    password: Annotated[str, Form(min_length=8, max_length=300)],
    password_confirm: Annotated[str, Form(min_length=8, max_length=300)],
    confirm_reset: Annotated[str, Form()] = "",
    csrf_token: Annotated[str, Form(min_length=1)] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    if confirm_reset != "yes":
        raise HTTPException(status_code=409, detail="بازنشانی رمز عبور نیازمند تأیید صریح است")
    if password != password_confirm:
        return RedirectResponse(_owners_location(error="password_mismatch"), status_code=303)
    with session_scope() as db:
        owner = db.get(Owner, owner_id)
        if owner is None or owner.role != "owner":
            raise HTTPException(status_code=404, detail="حساب مالک پیدا نشد")
        owner.password_hash = hash_password(password)
        _audit(db, session, "owner.password_reset", str(owner.id), "password hash replaced; secret not logged")
    return RedirectResponse(_owners_location(saved="password"), status_code=303)


@app.get("/admin/advisors", response_class=HTMLResponse)
async def admin_advisors(request: Request, session: dict = Depends(require_superadmin)) -> HTMLResponse:
    with session_scope() as db:
        rows = db.scalars(select(Tenant).where(Tenant.bot_type == "advisor", Tenant.status != "archived", Tenant.id.not_in(known_reporter_fixture_ids(db))).order_by(Tenant.created_at)).all()
    return _ops_template(request, session, "مشاوران", {"kind": "advisors", "title": "مشاوران", "description": "حساب، بات اختصاصی و وضعیت مشاوران ثبت‌شده.", "headers": ["نام", "شناسه بات", "محیط", "وضعیت", "عملیات"], "rows": [[x.display_name, x.bot_id, x.environment, x.status, f"/admin/bots/{x.bot_id}"] for x in rows]})
    with session_scope() as db:
        rows = db.scalars(select(Tenant).where(Tenant.bot_type == "advisor").order_by(Tenant.created_at)).all()
    return _user_template(request, session, "مشاوران", template="section_placeholder.html", section={"title": "مشاوران", "description": "صاحبان بات مشاور و وضعیت دسترسی آن‌ها.", "kicker": "مدیریت مشاوران", "empty_title": "مشاوری ثبت نشده است", "empty_text": "افزودن مشاور از صفحه مدیریت بات‌ها انجام می‌شود.", "headers": ["نام", "شناسه بات", "محیط", "وضعیت"], "rows": [[x.display_name, x.bot_id, x.environment, x.status] for x in rows]})


@app.get("/admin/users", response_class=HTMLResponse)
async def admin_users_page(request: Request, q: str = "", bot_id: str = "", environment: str = "",
                           page: int = 1, page_size: int = 50, view: str = "users", session: dict = Depends(require_superadmin)) -> HTMLResponse:
    with session_scope() as db:
        data = list_users(db, q=q, bot_id=bot_id, environment=environment, page=page, page_size=page_size)
        contacts = list_unmatched_contacts(db, q=q, bot_id=bot_id, environment=environment, page=page,
                                          page_size=page_size if view == "contacts" else 1)
        coverage = contact_coverage_summary(db, bot_id=bot_id, environment=environment)
        bots = db.scalars(select(Tenant).order_by(Tenant.display_name)).all()
        _audit(db, session, "admin.users.viewed", bot_id or "all", "central user page viewed")
    return _user_template(request, session, "کاربران بات‌ها", template="admin_users.html",
                          directory=data, contacts=contacts, coverage=coverage, view=view, bots=bots, filters={"q": q, "bot_id": bot_id, "environment": environment},
                          users_url=_page_url("/admin/users", 1, page_size, q=q, bot_id=bot_id, environment=environment, view="users"),
                          contacts_url=_page_url("/admin/users", 1, page_size, q=q, bot_id=bot_id, environment=environment, view="contacts"),
                          previous_url=_page_url("/admin/users", (contacts or data)["page"] - 1, data["page_size"], q=q, bot_id=bot_id, environment=environment, view=view),
                          next_url=_page_url("/admin/users", (contacts or data)["page"] + 1, data["page_size"], q=q, bot_id=bot_id, environment=environment, view=view))


@app.get("/admin/users/{bale_user_id}", response_class=HTMLResponse)
async def admin_user_page(request: Request, bale_user_id: str, page: int = 1, page_size: int = 50,
                          bot_id: str = "", session: dict = Depends(require_superadmin)) -> HTMLResponse:
    with session_scope() as db:
        detail = user_detail(db, bale_user_id, page=page, page_size=page_size, bot_id=bot_id)
        if detail is None:
            raise HTTPException(status_code=404, detail="user not found")
        _audit(db, session, "admin.user.detail.viewed", bale_user_id, "central user detail page viewed")
    return _user_template(request, session, "جزئیات کاربر", template="admin_user_detail.html", detail=detail,
                          previous_url=_page_url("/admin/users/" + quote(bale_user_id, safe=""), detail["page"] - 1, detail["page_size"], bot_id=bot_id),
                          next_url=_page_url("/admin/users/" + quote(bale_user_id, safe=""), detail["page"] + 1, detail["page_size"], bot_id=bot_id))


@app.get("/admin/analytics", response_class=HTMLResponse)
async def admin_insights(request: Request, q: str = "", session: dict = Depends(require_superadmin)) -> HTMLResponse:
    with session_scope() as db:
        tenants = db.scalars(select(Tenant).where(Tenant.environment == _environment(request)).order_by(Tenant.display_name)).all()
        identities = {i.tenant_id: i for i in db.scalars(select(BaleBotIdentity)).all()}
        bots = [_bot_view(t, identities.get(t.id)) for t in tenants]
    bots = [b for b in bots if not q or q.lower() in (b["detail_title"] + b["username"] + b["bot_id"]).lower()]
    return _user_template(request, session, "کاربران و تحلیل", template="admin_insights.html", bots=bots, query=q, releases=False)


@app.get("/admin/releases", response_class=HTMLResponse)
async def admin_releases(request: Request, session: dict = Depends(require_superadmin)) -> HTMLResponse:
    with session_scope() as db:
        menus = db.scalars(select(SalesMenuRevision).where(SalesMenuRevision.environment == _environment(request)).order_by(SalesMenuRevision.created_at.desc()).limit(100)).all()
        messages = db.scalars(select(SalesMessageRevision).where(SalesMessageRevision.environment == _environment(request)).order_by(SalesMessageRevision.created_at.desc()).limit(100)).all()
    revisions = [{"title": "منوی فروش", "version": r.version, "status": "ثبت‌شده", "date": r.created_at.isoformat()} for r in menus]
    revisions += [{"title": r.message_key, "version": r.version, "status": "منتشرشده" if r.status == "published" else "پیش‌نویس", "date": r.created_at.isoformat()} for r in messages]
    revisions.sort(key=lambda row: row["date"], reverse=True)
    return _user_template(request, session, "نسخه‌ها و انتشار", template="admin_insights.html", revisions=revisions, releases=True)


def _order_ui(db, order: Order) -> dict:
    snapshot = json.loads(order.snapshot_json or "{}")
    receipt = db.get(Receipt, order.id)
    history = db.scalars(select(AdminAudit).where(AdminAudit.target == str(order.id), AdminAudit.action.like("receipt.%")).order_by(AdminAudit.created_at.desc())).all()
    labels = {"pending":"در انتظار پرداخت", "paid":"پرداخت تأییدشده", "active":"فعال", "completed":"تکمیل‌شده", "receipt_pending":"رسید در انتظار بررسی", "receipt_rejected":"رسید ردشده", "receipt_failed":"خطای رسید"}
    return {"id":order.id, "name":snapshot.get("name") or "ثبت نشده", "phone":snapshot.get("phone") or "ثبت نشده", "bot_id":snapshot.get("target_bot_id") or order.bot_id or "ثبت نشده", "plan":snapshot.get("plan_name") or "ثبت نشده", "duration":snapshot.get("duration_days"), "base":order.base_amount, "discount":order.discount_amount, "amount":order.final_amount, "status":labels.get(order.status, order.status), "date":order.created_at.isoformat(), "receipt":_receipt_view(db,receipt) if receipt else None, "history":[{"action":x.action, "date":x.created_at.isoformat()} for x in history]}


def _orders_response(request, session, order_id=None, standalone=False):
    with session_scope() as db:
        query = select(Order).join(Tenant, Tenant.bot_id == Order.bot_id).where(Tenant.environment == _environment(request)).order_by(Order.created_at.desc())
        if request.query_params.get("status") == "pending":
            query = query.join(Receipt, Receipt.order_id == Order.id).where(Receipt.status == "pending")
        orders = db.scalars(query.limit(100)).all()
        selected = db.get(Order,order_id) if order_id else (orders[0] if orders else None)
        if order_id and selected is None:
            raise HTTPException(status_code=404, detail="سفارش پیدا نشد")
        detail = _order_ui(db,selected) if selected else None
        rows = [_order_ui(db,o) for o in orders]
    csrf = _admin_csrf(request)
    response = _user_template(request,session,"سفارش‌ها و رسیدها",template="orders.html",orders=rows,detail=detail,standalone=standalone,csrf_token=csrf)
    response.set_cookie(CSRF_COOKIE,csrf,httponly=False,samesite="lax",secure=APP_BASE_URL.startswith("https://"),max_age=SESSION_TTL_SECONDS)
    return response


@app.get("/admin/orders", response_class=HTMLResponse)
async def admin_orders(request: Request, order_id: int | None = None, session: dict = Depends(require_superadmin)) -> HTMLResponse:
    return _orders_response(request,session,order_id)


@app.get("/admin/orders/{order_id:int}", response_class=HTMLResponse)
async def admin_order_detail(order_id: int, request: Request, session: dict = Depends(require_superadmin)) -> HTMLResponse:
    return _orders_response(request,session,order_id,standalone=True)


@app.get("/admin/orders/receipts", response_class=HTMLResponse)
async def admin_receipts(request: Request, session: dict = Depends(require_superadmin)) -> HTMLResponse:
    status = request.query_params.get("status", "pending")
    with session_scope() as db:
        query = select(Receipt).join(Tenant, Tenant.bot_id == Receipt.bot_id).where(Tenant.environment == _environment(request)).order_by(Receipt.submitted_at.desc())
        if status in {"pending", "approved", "rejected", "failed"}:
            query = query.where(Receipt.status == status)
        receipts = db.scalars(query.limit(100)).all()
        receipt_views = [_receipt_view(db, r) for r in receipts]
    csrf = _admin_csrf(request)
    result = _user_template(request, session, "رسیدهای پرداخت", template="admin_receipts.html", receipts=receipt_views, detail=None, status=status, csrf_token=csrf)
    if not request.cookies.get(CSRF_COOKIE):
        result.set_cookie(CSRF_COOKIE, csrf, httponly=False, samesite="lax", secure=APP_BASE_URL.startswith("https://"), max_age=SESSION_TTL_SECONDS)
    return result
    return _placeholder_section(request, session, "رسیدهای نیازمند بررسی", "این مسیر از کارت رسیدهای داشبورد باز می‌شود.", "API رسید فعال نیست", "مدل یا API رسید پرداخت در نسخه فعلی وجود ندارد؛ برای جلوگیری از نمایش داده ساختگی، فهرست خالی نمایش داده شد.", "رسیدها")


def _receipt_view(db, receipt: Receipt) -> dict:
    path = Path(receipt.storage_path).resolve() if receipt.storage_path else Path("__missing__")
    valid = path.is_file() and path.stat().st_size > 0 and receipt.status != "failed"
    labels = {"pending": "در انتظار بررسی", "approved": "تأییدشده", "rejected": "ردشده", "failed": "خطای ذخیره"}
    tone = {"pending": "pending", "approved": "success", "rejected": "danger", "failed": "danger"}.get(receipt.status, "neutral")
    order = db.get(Order, receipt.order_id)
    return {"order_id": receipt.order_id, "bot_id": receipt.bot_id, "bale_user_id": receipt.bale_user_id or "—", "status": receipt.status, "status_label": labels.get(receipt.status, receipt.status), "tone": tone, "submitted_at": receipt.submitted_at.strftime("%Y-%m-%d %H:%M") if receipt.submitted_at else "—", "failure_reason": receipt.failure_reason or "", "valid": valid, "is_image": (receipt.mime_type or "").startswith("image/"), "amount": f"{order.final_amount:,}" if order else "—"}


@app.get("/admin/orders/receipts/{order_id}", response_class=HTMLResponse)
async def admin_receipt_detail(order_id: int, request: Request, session: dict = Depends(require_superadmin)) -> HTMLResponse:
    return _orders_response(request,session,order_id,standalone=True)


@app.get("/admin/subscriptions", response_class=HTMLResponse)
async def admin_subscriptions(request: Request, session: dict = Depends(require_superadmin)) -> HTMLResponse:
    with session_scope() as db:
        rows = db.scalars(select(Subscription).join(Tenant, Tenant.bot_id == Subscription.bot_id).where(Tenant.environment == _environment(request)).order_by(Subscription.ends_at.desc())).all()
        status_filter = request.query_params.get("status", "")
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        if status_filter == "active":
            rows = [x for x in rows if x.status == "active" and (x.ends_at is None or x.ends_at.replace(tzinfo=None) > now)]
        elif status_filter == "expired":
            rows = [x for x in rows if x.ends_at and x.ends_at.replace(tzinfo=None) <= now]
        elif status_filter == "expiring":
            rows = [x for x in rows if x.status == "active" and x.ends_at and now < x.ends_at.replace(tzinfo=None) <= now + timedelta(days=7)]
        views = []
        for s in rows:
            tenant = db.scalar(select(Tenant).where(Tenant.bot_id == s.bot_id))
            plan = db.get(Plan, s.plan_id) if s.plan_id else None
            history_count = db.scalar(select(func.count()).select_from(SubscriptionHistory).where(SubscriptionHistory.subscription_id == s.id)) or 0
            views.append({"id": s.id, "advisor": tenant.display_name if tenant else "—", "bot_id": s.bot_id, "plan": plan.name if plan else "—", "starts_at": str(s.starts_at or "—"), "ends_at": str(s.ends_at or "—"), "ends_at_input": s.ends_at.strftime("%Y-%m-%dT%H:%M") if s.ends_at else "", "status": s.status, "history_count": history_count})
    csrf = _admin_csrf(request)
    result = _user_template(request, session, "اشتراک‌ها", template="admin_subscriptions.html", subscriptions=views, csrf_token=csrf)
    if not request.cookies.get(CSRF_COOKIE):
        result.set_cookie(CSRF_COOKIE, csrf, httponly=False, samesite="lax", secure=APP_BASE_URL.startswith("https://"), max_age=SESSION_TTL_SECONDS)
    return result
    with session_scope() as db:
        rows = db.scalars(select(Subscription).order_by(Subscription.ends_at.desc())).all()
    return _ops_template(request, session, "اشتراک‌ها", {"kind": "subscriptions", "title": "اشتراک‌ها", "description": "وضعیت، شروع و پایان اشتراک‌های ثبت‌شده.", "headers": ["شناسه", "بات", "سفارش", "وضعیت", "شروع", "پایان"], "rows": [[str(x.id), x.bot_id, str(x.order_id or "—"), x.status, str(x.starts_at or "—"), str(x.ends_at or "—")] for x in rows]})
    with session_scope() as db:
        rows = db.scalars(select(Subscription).order_by(Subscription.starts_at.desc())).all()
    return _user_template(request, session, "اشتراک‌ها", template="section_placeholder.html", section={"title": "اشتراک‌ها", "description": "اشتراک‌های ذخیره‌شده در مدل فعلی.", "kicker": "درآمد تکرارشونده", "empty_title": "اشتراکی ثبت نشده است", "empty_text": "", "headers": ["شناسه", "بات", "وضعیت", "شروع", "پایان"], "rows": [[str(x.id), x.bot_id, x.status, str(x.starts_at or "—"), str(x.ends_at or "—")] for x in rows]})


@app.get("/admin/plans", response_class=HTMLResponse)
async def admin_plans(request: Request, tab: str = "plans", session: dict = Depends(require_superadmin)) -> HTMLResponse:
    with session_scope() as db:
        plans = db.scalars(select(Plan).where(Plan.environment == _environment(request)).order_by(Plan.name)).all()
        discounts = db.scalars(select(DiscountCode).order_by(DiscountCode.code)).all()
        plan_views = []
        for p in plans:
            count = db.scalar(select(func.count()).select_from(Order).where(Order.plan_id == p.id)) or 0
            features = json.loads(p.features_json or "[]")
            unit = p.duration_unit or "day"
            value = p.duration_value or p.duration_days
            plan_views.append({"id": p.id, "name": p.name, "environment": p.environment, "description": p.description, "price": p.price, "duration_days": p.duration_days, "duration_value": value, "duration_unit": unit, "duration_label": f"{value} {'ماه' if unit == 'month' else 'روز'}", "is_active": p.is_active, "orders": count, "json": json.dumps({"id": p.id, "name": p.name, "environment": p.environment, "description": p.description, "price": p.price, "duration_value": value, "duration_unit": unit, "features": "\n".join(features), "active": "1" if p.is_active else "0"}, ensure_ascii=False)})
        discount_views = []
        for d in discounts:
            plan_ids = json.loads(d.plan_ids_json or "[]")
            discount_views.append({"id": d.id, "code": d.code, "kind": d.kind, "percent": d.percent, "amount": d.amount, "starts_at": d.starts_at.isoformat(timespec="minutes") if d.starts_at else "", "expires_at": d.expires_at.isoformat(timespec="minutes") if d.expires_at else "", "used_count": d.used_count, "max_uses": d.max_uses, "plan_ids": ",".join(str(x) for x in plan_ids), "is_active": d.is_active, "json": json.dumps({"id": d.id, "code": d.code, "kind": d.kind, "percent": d.percent, "amount": d.amount, "starts": d.starts_at.isoformat(timespec="minutes") if d.starts_at else "", "expires": d.expires_at.isoformat(timespec="minutes") if d.expires_at else "", "max": d.max_uses or "", "plans": ",".join(str(x) for x in plan_ids), "active": "1" if d.is_active else "0"}, ensure_ascii=False)})
    csrf = _admin_csrf(request)
    result = _user_template(request, session, "پلن‌ها و تخفیف‌ها", template="admin_plans.html", plans=plan_views, discounts=discount_views, csrf_token=csrf, active_tab=tab if tab in {"plans", "discounts"} else "plans")
    if not request.cookies.get(CSRF_COOKIE):
        result.set_cookie(CSRF_COOKIE, csrf, httponly=False, samesite="lax", secure=APP_BASE_URL.startswith("https://"), max_age=SESSION_TTL_SECONDS)
    return result
    with session_scope() as db:
        rows = db.scalars(select(Plan).order_by(Plan.name)).all()
        discounts = db.scalars(select(DiscountCode).order_by(DiscountCode.code)).all()
    plan_rows = [[x.name, f"{x.price:,} تومان", f"{x.duration_days} روز", "فعال" if x.is_active else "غیرفعال"] for x in rows]
    plan_rows += [[f"کد تخفیف: {x.code}", f"درصد {x.percent}", f"مبلغ {x.amount:,}", "فعال" if x.is_active else "غیرفعال"] for x in discounts]
    return _ops_template(request, session, "پلن‌ها و تخفیف‌ها", {"kind": "plans", "title": "پلن‌ها و تخفیف‌ها", "description": "قیمت و مدت از snapshot سفارش خوانده می‌شود و تغییر بعدی روی سفارش قبلی اثر ندارد.", "headers": ["نام/کد", "قیمت یا درصد", "مدت یا مبلغ", "وضعیت"], "rows": plan_rows})
    with session_scope() as db:
        rows = db.scalars(select(Plan).order_by(Plan.name)).all()
    return _user_template(request, session, "پلن‌ها و تخفیف‌ها", template="section_placeholder.html", section={"title": "پلن‌ها و تخفیف‌ها", "description": "پلن‌های قابل فروش از مدل داده فعلی.", "kicker": "محصول", "empty_title": "پلنی ثبت نشده است", "empty_text": "", "headers": ["نام", "مبلغ", "مدت", "فعال"], "rows": [[x.name, f"{x.price:,} تومان", f"{x.duration_days} روز", "بله" if x.is_active else "خیر"] for x in rows]})


@app.get("/admin/support", response_class=HTMLResponse)
async def admin_support(request: Request, session: dict = Depends(require_superadmin)) -> HTMLResponse:
    with session_scope() as db:
        rows = db.scalars(select(SupportTicket).order_by(SupportTicket.created_at.desc()).limit(100)).all()
    csrf = _admin_csrf(request)
    result = _user_template(request, session, "پشتیبانی و تیکت‌ها", template="admin_support.html", tickets=rows, csrf_token=csrf)
    if not request.cookies.get(CSRF_COOKIE):
        result.set_cookie(CSRF_COOKIE, csrf, httponly=False, samesite="lax", secure=APP_BASE_URL.startswith("https://"), max_age=SESSION_TTL_SECONDS)
    return result
    return _placeholder_section(request, session, "پشتیبانی و تیکت‌ها", "مرکز رسیدگی به درخواست‌های پشتیبانی.", "API تیکت فعال نیست", "مدل Ticket در نسخه فعلی وجود ندارد؛ عدد و عملیات ساختگی نمایش داده نمی‌شود.", "پشتیبانی")


@app.get("/admin/sales-settings", response_class=HTMLResponse)
async def admin_sales_settings(request: Request, session: dict = Depends(require_superadmin)) -> HTMLResponse:
    with session_scope() as db:
        rows = db.scalars(select(SalesSetting).order_by(SalesSetting.environment)).all()
    csrf = _admin_csrf(request)
    result = _ops_template(request, session, "متن‌ها و تنظیمات فروش", {"kind": "sales_settings", "title": "متن‌ها و تنظیمات فروش", "description": "تنظیمات عملیاتی و تست جداگانه از دیتابیس خوانده می‌شود.", "headers": ["محیط", "نام کارت", "بانک", "شماره کارت", "آخرین تغییر"], "rows": [[x.environment, x.card_owner or "ثبت نشده", x.bank_name or "ثبت نشده", (x.card_number[-4:] if x.card_number else "ثبت نشده"), str(x.updated_at or "—")] for x in rows], "csrf_token": csrf})
    if not request.cookies.get(CSRF_COOKIE):
        result.set_cookie(CSRF_COOKIE, csrf, httponly=False, samesite="lax", secure=APP_BASE_URL.startswith("https://"), max_age=SESSION_TTL_SECONDS)
    return result
    return _placeholder_section(request, session, "متن‌ها و تنظیمات فروش", "تنظیمات قابل مدیریت بات فروش.", "API تنظیمات فروش فعال نیست", "متن‌های فروش فعلاً از تنظیمات runtime خوانده می‌شوند و API ویرایش پنلی برای آن‌ها وجود ندارد.", "فروش")


@app.get("/admin/health", response_class=HTMLResponse)
async def admin_health(request: Request, session: dict = Depends(require_superadmin)) -> HTMLResponse:
    return _user_template(request, session, "مرکز پایش و لاگ‌های عملیاتی", template="admin_health.html")
    with session_scope() as db:
        rows = db.scalars(select(AdminAudit).order_by(AdminAudit.created_at.desc()).limit(100)).all()
        events = db.scalars(select(Event).order_by(Event.occurred_at.desc()).limit(100)).all()
    data = [[str(x.id), x.target, x.action, x.created_at.strftime("%Y-%m-%d %H:%M")] for x in rows]
    data += [["event", x.bot_id, f"{x.event_type} ({x.outcome})", x.occurred_at.strftime("%Y-%m-%d %H:%M")] for x in events]
    return _ops_template(request, session, "فعالیت‌ها و سلامت سرویس", {"kind": "health", "title": "فعالیت‌ها و سلامت سرویس", "description": "تصمیم‌های مدیریتی و خطاهای ثبت‌شده، بدون دادهٔ ساختگی.", "headers": ["شناسه", "هدف", "رویداد", "زمان"], "rows": data})
    with session_scope() as db:
        rows = db.scalars(select(Event).order_by(Event.occurred_at.desc()).limit(100)).all()
    return _user_template(request, session, "فعالیت‌ها و سلامت سرویس", template="section_placeholder.html", section={"title": "فعالیت‌ها و سلامت سرویس", "description": "آخرین رویدادهای ثبت‌شده و وضعیت سرویس‌ها.", "kicker": "مشاهده‌پذیری", "empty_title": "رویدادی ثبت نشده است", "empty_text": "", "headers": ["بات", "رویداد", "نتیجه", "زمان"], "rows": [[x.bot_id, x.event_type, x.outcome, x.occurred_at.strftime("%Y-%m-%d %H:%M")] for x in rows]})


_OPS_CATEGORY_LABELS = {
    "http.exception": "خطای درخواست وب", "http.security": "رد امنیتی درخواست",
    "management.access_denied": "رد دسترسی مدیریت بات", "bale.outbound": "خطای ارسال به بله",
    "miniapp.auth": "احراز هویت Mini App", "miniapp.request_rejected": "رد درخواست Mini App",
    "reporter.worker": "چرخهٔ بات گزارشگر", "runtime.supervisor": "ناظر اجرای بات‌ها",
}


@app.get("/api/admin/ops/overview")
async def admin_ops_overview(hours: int = 24, session: dict = Depends(require_superadmin)) -> dict:
    hours = max(1, min(hours, 168))
    now = datetime.now(timezone.utc)
    start = now - timedelta(hours=hours)
    with session_scope() as db:
        counts = {level: db.scalar(select(func.count()).select_from(AppLog).where(
            AppLog.created_at >= start, AppLog.level == level)) or 0
            for level in ("WARNING", "ERROR", "CRITICAL")}
        log_points = db.execute(select(AppLog.created_at, AppLog.level).where(AppLog.created_at >= start)).all()
        latest = db.scalars(select(AppLog).where(AppLog.level.in_(("ERROR", "CRITICAL")))
                            .order_by(AppLog.created_at.desc()).limit(8)).all()
        tenants = db.scalars(select(Tenant).where(Tenant.bot_type == "advisor")).all()
        reporter = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
        categories = db.scalars(select(AppLog.category).distinct().order_by(AppLog.category)).all()
        services = db.scalars(select(AppLog.service).distinct().order_by(AppLog.service)).all()
        bot_rows = []
        runtime_counts = {"running": 0, "stopped": 0, "restarting": 0, "failed": 0, "unknown": 0}
        for tenant in tenants:
            config = _tenant_config(tenant)
            status = str(config.get("runtime_status") or "unknown").lower()
            if status not in runtime_counts:
                status = "failed" if status in {"error", "crashed", "failed"} else "unknown"
            runtime_counts[status] += 1
            bot_rows.append({"bot_id": tenant.bot_id, "display_name": redact_log_value(tenant.display_name, 100),
                             "status": status, "desired_status": str(config.get("desired_status") or "unknown"),
                             "last_successful_poll_at": config.get("last_successful_poll_at"),
                             "last_runtime_error": "runtime error recorded" if config.get("last_runtime_error") else ""})
    bucket_count = min(24, hours)
    bucket_width_seconds = hours * 3600 / bucket_count
    buckets = [{"label": (start + timedelta(seconds=index * bucket_width_seconds)).strftime("%H:%M"),
                "errors": 0, "warnings": 0} for index in range(bucket_count)]
    for created, level in log_points:
        if created is None:
            continue
        created = created.replace(tzinfo=timezone.utc) if created.tzinfo is None else created
        index = int((created - start).total_seconds() / bucket_width_seconds)
        if 0 <= index < bucket_count:
            buckets[index]["errors"] += int(level in {"ERROR", "CRITICAL"})
            buckets[index]["warnings"] += int(level == "WARNING")
    reporter_state = ("unknown" if reporter is None else
                      "healthy" if reporter.status == "active" and reporter.connection_status == "verified" else
                      "degraded" if reporter.status == "active" else "stopped")
    return {
        "window_hours": hours, "release_version": ADVISOR24_VERSION,
        "totals": {"warnings": counts["WARNING"], "errors": counts["ERROR"], "critical": counts["CRITICAL"],
                   "active_runtimes": runtime_counts["running"], "failed_runtimes": runtime_counts["failed"] + runtime_counts["restarting"]},
        "services": [{"service": "web", "state": "healthy", "basis": "پاسخ موفق این صفحه"},
                     {"service": "worker", "state": "unknown", "basis": "وضعیت process از دیتابیس heartbeat ندارد؛ وضعیت runtime بات‌ها جداست"},
                     {"service": "reporter", "state": reporter_state, "basis": "وضعیت ثبت‌شدهٔ بات گزارشگر"}],
        "runtime_counts": runtime_counts, "bots": bot_rows[:200], "trends": buckets,
        "recent_critical": [{**log_view(row), "category_label": _OPS_CATEGORY_LABELS.get(row.category, row.category)} for row in latest], "categories": categories,
        "services_filter": services,
    }


@app.get("/api/admin/ops/events")
async def admin_ops_events(level: str = "", service: str = "", category: str = "", bot_id: str = "",
                           component: str = "", correlation_id: str = "", http_status: int | None = None, error_type: str = "",
                           q: str = "", hours: int = 24, page: int = 1, page_size: int = 25,
                           session: dict = Depends(require_superadmin)) -> dict:
    hours = max(1, min(hours, 168))
    page = max(page, 1)
    page_size = min(100, max(10, page_size))
    with session_scope() as db:
        rows, total = list_logs(db, level=level or None, service=service or None,
                                category=category or None, bot_id=bot_id or None, component=component or None,
                                correlation_id=correlation_id or None, http_status=http_status,
                                error_type=error_type or None, query=q or None,
                                start=datetime.now(timezone.utc) - timedelta(hours=hours),
                                page=page, page_size=page_size)
        categories = db.scalars(select(AppLog.category).distinct().order_by(AppLog.category)).all()
        services = db.scalars(select(AppLog.service).distinct().order_by(AppLog.service)).all()
    return {"events": [{**log_view(row), "category_label": _OPS_CATEGORY_LABELS.get(row.category, row.category)} for row in rows], "total": total,
            "page": page, "page_size": page_size, "pages": max(1, (total + page_size - 1) // page_size),
            "categories": categories, "services": services, "category_labels": _OPS_CATEGORY_LABELS}


def _csrf_ok(form_token: str, cookie_token: str | None) -> bool:
    return bool(cookie_token) and secrets.compare_digest(form_token, cookie_token) and verify_csrf(form_token)


def _tenant_config(tenant: Tenant) -> dict:
    try:
        value = json.loads(tenant.config_json or "{}")
        return value if isinstance(value, dict) else {}
    except json.JSONDecodeError:
        return {}


def _save_tenant_config(tenant: Tenant, config: dict) -> None:
    tenant.config_json = json.dumps(config, ensure_ascii=False, separators=(",", ":"))


def _tenant_source(tenant: Tenant) -> dict:
    config = _tenant_config(tenant)
    configured = config.get("property_source")
    if isinstance(configured, dict):
        return normalize_source_config(configured)
    path = source_config_path(tenant.bot_id)
    if path.exists():
        return read_source_config(path)
    return normalize_source_config(default_source_config())


def _source_probe(source: dict) -> tuple[bool, str]:
    """Probe a candidate source without saving it or logging its URL."""
    try:
        response = requests.get(
            f"{str(source.get('api_base_url', '')).rstrip('/')}/properties/list",
            params={"page": 1, "limit": 1},
            timeout=(3, 8),
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or payload.get("status") is False:
            return False, "پاسخ منبع معتبر نبود"
        return True, "اتصال منبع تأیید شد"
    except requests.Timeout:
        return False, "زمان پاسخ منبع تمام شد"
    except requests.RequestException:
        return False, "اتصال به منبع برقرار نشد"
    except (ValueError, TypeError):
        return False, "پاسخ منبع قابل خواندن نبود"


def _source_version(source: dict) -> str:
    material = {key: source.get(key) for key in ("source_id", "api_base_url", "site_base", "share_api", "search_ttl_seconds", "code_ttl_seconds", "image_ttl_seconds", "empty_ttl_seconds")}
    return hashlib.sha256(json.dumps(material, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def _cache_control_path(bot_id: str) -> Path:
    return source_config_path(bot_id).with_name("cache_control.json")


def _write_cache_control(bot_id: str, scope: str) -> None:
    target = _cache_control_path(bot_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {"generation": secrets.token_hex(12), "scope": scope, "at": datetime.now(timezone.utc).isoformat()}
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    temporary.replace(target)


def _cache_view(db, tenant: Tenant) -> dict:
    source = _tenant_source(tenant)
    now = datetime.now(timezone.utc)
    rows = db.scalars(select(PropertyCache).where(PropertyCache.bot_id == tenant.bot_id)).all()
    active_rows = 0
    for row in rows:
        expires = row.expires_at.replace(tzinfo=timezone.utc) if row.expires_at.tzinfo is None else row.expires_at
        active_rows += int(expires > now)
    metric = db.get(CacheMetric, tenant.bot_id)
    image_root = source_config_path(tenant.bot_id).parent / "downloaded_images"
    image_cache_file = source_config_path(tenant.bot_id).parent / "property_image_cache.json"
    image_bytes = image_cache_file.stat().st_size if image_cache_file.exists() else 0
    if image_root.exists():
        for item in image_root.rglob("*"):
            if item.is_file() and item.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}:
                try:
                    image_bytes += item.stat().st_size
                except OSError:
                    pass
    return {
        "source_id": source.get("source_id", "—"),
        "source_version": source.get("source_version", "—"),
        "api_base_url": source.get("api_base_url", "—"),
        "site_base": source.get("site_base", "—"),
        "share_api": source.get("share_api", "—"),
        "search_ttl_seconds": source.get("search_ttl_seconds", 60),
        "code_ttl_seconds": source.get("code_ttl_seconds", 60),
        "image_ttl_seconds": source.get("image_ttl_seconds", 300),
        "empty_ttl_seconds": source.get("empty_ttl_seconds", 10),
        "result_rows": len(rows),
        "active_result_rows": active_rows,
        "image_bytes": image_bytes,
        "search_hits": metric.search_hits if metric else 0,
        "search_misses": metric.search_misses if metric else 0,
        "code_hits": metric.code_hits if metric else 0,
        "code_misses": metric.code_misses if metric else 0,
        "image_hits": metric.image_hits if metric else 0,
        "image_misses": metric.image_misses if metric else 0,
        "source_calls": metric.source_calls if metric else 0,
        "last_error": metric.last_error if metric and metric.last_error else "—",
        "last_error_at": metric.last_error_at.isoformat() if metric and metric.last_error_at else "—",
    }


def _record_verification_failure(tenant: Tenant, result: BotVerification) -> None:
    config = _tenant_config(tenant)
    config["connection_status"] = result.code
    config["connection_message"] = result.message
    _save_tenant_config(tenant, config)
    tenant.last_error = result.message


def _record_verification_success(db, tenant: Tenant, result: BotVerification) -> None:
    now = datetime.now(timezone.utc)
    config = _tenant_config(tenant)
    config.update({
        "connection_status": "verified",
        "connection_message": result.message,
        "last_verified_at": now.isoformat(),
        "bale_bot_id": result.bale_bot_id,
        "bale_username": result.username,
        "bale_display_name": result.display_name,
    })
    _save_tenant_config(tenant, config)
    tenant.last_seen_at = now
    tenant.last_error = None
    identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id))
    if identity is None:
        identity = BaleBotIdentity(tenant_id=tenant.id)
        db.add(identity)
    identity.bale_bot_id = result.bale_bot_id
    identity.username = result.username
    identity.display_name = result.display_name
    identity.verified_at = now
    tenant.status = "connection_verified"


def _duplicate_identity(db, tenant: Tenant, result: BotVerification) -> BaleBotIdentity | None:
    return db.scalar(select(BaleBotIdentity).where(and_(BaleBotIdentity.bale_bot_id == result.bale_bot_id, BaleBotIdentity.tenant_id != tenant.id)))


def _error_redirect(code: str, detected: str = "") -> RedirectResponse:
    suffix = f"&detected={quote(detected, safe='')}" if detected else ""
    return RedirectResponse(f"/admin/bots?error={quote(code, safe='')}{suffix}", status_code=303)


@app.get("/admin/bots-legacy", include_in_schema=False, response_class=HTMLResponse)
async def admin_bots(
    saved: int = 0,
    error: str = "",
    detected: str = "",
    session: dict = Depends(require_superadmin),
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
) -> HTMLResponse:
    csrf_cookie_valid = bool(csrf_cookie) and verify_csrf(csrf_cookie)
    csrf_token = csrf_cookie if csrf_cookie_valid else issue_csrf()
    with session_scope() as db:
        _ensure_builtin_bots(db)
        db.commit()
        rows = db.scalars(select(Tenant).order_by(Tenant.created_at)).all()
        identities = {item.tenant_id: item for item in db.scalars(select(BaleBotIdentity)).all()}

    entries = []
    connected_count = 0
    running_count = 0
    for tenant in rows:
        config = _tenant_config(tenant)
        identity = identities.get(tenant.id)
        bot_type = tenant.bot_type if tenant.bot_type in {"advisor", "sales"} else ("sales" if config.get("bot_type") == "sales" else "advisor")
        environment = tenant.environment if tenant.environment in {"production", "test"} else "production"
        execution_mode = tenant.execution_mode if tenant.execution_mode in {"central", "external"} else "central"
        bot_type_label = {"advisor": "مشاور", "sales": "فروش"}[bot_type]
        environment_label = {"production": "عملیاتی", "test": "تست"}[environment]
        owner_label = "—"
        if config.get("bale_owner_id"):
            owner_label = html.escape(str(config["bale_owner_id"]))
        token_state = "توکن ثبت شده" if tenant.token_ciphertext else "در انتظار توکن"
        action = "تعویض توکن" if tenant.token_ciphertext else "ثبت توکن"
        bot_numeric_id = identity.bale_bot_id if identity else config.get("bale_bot_id", "—")
        bot_username = identity.username if identity else config.get("bale_username", "—")
        connection_status = config.get("connection_status", "pending")
        if connection_status == "verified" and environment == "production":
            connected_count += 1
        connection_label = {
            "verified": "اتصال تأیید شد",
            "duplicate_bot": "تکراری",
            "invalid_token": "توکن نامعتبر",
            "network_error": "خطای شبکه",
            "bale_unavailable": "بله موقتاً در دسترس نیست",
            "pending": "بررسی نشده",
        }.get(connection_status, "بررسی ناموفق")
        last_verified = config.get("last_verified_at", "—")
        desired_status = config.get("desired_status", "stopped")
        runtime_status = config.get("runtime_status", "stopped")
        if execution_mode == "external":
            runtime_status = "external"
        if runtime_status == "running" and environment == "production":
            running_count += 1
        runtime_labels = {"starting": "در حال راه‌اندازی", "running": "فعال", "stopped": "متوقف", "error": "خطا"}
        runtime_labels["external"] = "اجرای بیرونی"
        runtime_labels["running"] = "بات در حال اجراست"
        runtime_actions = ""
        if tenant.token_ciphertext and execution_mode == "central":
            runtime_actions = "".join(f'<form method="post" action="/api/admin/bots/{html.escape(tenant.bot_id)}/runtime/{action}"><input type="hidden" name="csrf_token" value="{html.escape(csrf_token)}"><button type="submit">{label}</button></form>' for action, label in (("start", "شروع"), ("stop", "توقف"), ("restart", "ری‌استارت")))
            runtime_actions += f'<form method="post" action="/api/admin/bots/{html.escape(tenant.bot_id)}/external"><input type="hidden" name="csrf_token" value="{html.escape(csrf_token)}"><button class="ghost" type="submit">ثبت اجرای بیرونی</button></form>'
        elif execution_mode == "external":
            runtime_actions = '<span class="pill">کنترل مرکزی غیرفعال؛ اجرای سرور بیرونی</span>'
        external_health = config.get("external_health", "unknown")
        status_class = "online" if runtime_status == "running" or (runtime_status == "external" and external_health == "healthy") else ("danger" if runtime_status == "error" else "neutral")
        entries.append(f"""
        <article class="bot-card {status_class}">
          <div class="bot-head"><div><span class="eyebrow">{html.escape(tenant.bot_id)}</span><h3>{html.escape(tenant.display_name)}</h3></div><span class="status-dot"></span></div>
          <div class="identity-grid"><div><span>نوع بات</span><strong>{bot_type_label}</strong></div><div><span>محیط اجرا</span><strong>{environment_label}</strong></div><div><span>شناسه بات بله</span><strong>{html.escape(str(bot_numeric_id))}</strong></div><div><span>نام کاربری</span><strong dir="ltr">@{html.escape(str(bot_username).lstrip('@'))}</strong></div><div><span>صاحب بات</span><strong>{owner_label}</strong></div><div><span>توکن</span><strong>{token_state}</strong></div></div>
          <div class="state-row"><span>اتصال</span><b class="pill ok">{connection_label}</b><span>اجرا</span><b class="pill {status_class}">{html.escape(runtime_labels.get(runtime_status, runtime_status))}</b></div>
          <div class="meta">آخرین بررسی اتصال: {html.escape(str(last_verified))}<br>آخرین ارتباط موفق: {html.escape(str(config.get("last_successful_connection_at", "—")))}<br>آخرین خطا: {html.escape(str(tenant.last_error or config.get("last_runtime_error", "—") or "—"))}</div>
          <div class="actions"><form method="post" action="/api/admin/bots/{html.escape(tenant.bot_id)}/token"><input type="hidden" name="csrf_token" value="{html.escape(csrf_token)}"><input name="token" type="password" autocomplete="new-password" required placeholder="توکن جدید"><button class="primary" type="submit">{action}</button></form><form method="post" action="/api/admin/bots/{html.escape(tenant.bot_id)}/verify"><input type="hidden" name="csrf_token" value="{html.escape(csrf_token)}"><button class="ghost" type="submit">بررسی اتصال</button></form></div>
          <div class="runtime-actions">{runtime_actions}</div>
        </article>""")
    messages = {"invalid_token": "توکن نامعتبر است و توکن فعلی حفظ شد.", "network_error": "خطای شبکه؛ توکن فعلی حفظ شد.", "bale_unavailable": "سرویس بله در دسترس نیست؛ توکن فعلی حفظ شد.", "bale_error": "بررسی توکن ناموفق بود؛ توکن فعلی حفظ شد.", "token_unavailable": "توکن قابل بررسی نیست؛ توکن فعلی حفظ شد.", "encryption_unavailable": "کلید رمزگذاری امن تنظیم نشده است؛ توکن فعلی حفظ شد.", "duplicate_bot": f"این توکن متعلق به بات دیگری است: {html.escape(detected or 'نامشخص')}. توکن فعلی حفظ شد."}
    notice = "<p class='ok'>عملیات با موفقیت انجام شد.</p>" if saved == 1 else (f"<p class='error'>{messages.get(error, 'عملیات انجام نشد.')}</p>" if error else "")
    page = f"""<!doctype html><html lang="fa" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>مرکز کنترل بات‌ها</title>
    <style>
      :root{{--bg:#0b1020;--card:#121a2e;--card2:#18233b;--text:#edf3ff;--muted:#93a4c5;--line:#263657;--purple:#8b5cf6;--cyan:#22d3ee;--green:#34d399;--red:#fb7185;}}
      *{{box-sizing:border-box}} body{{margin:0;min-height:100vh;font-family:Vazirmatn,Tahoma,Arial,sans-serif;color:var(--text);background:radial-gradient(circle at 10% 0%,#263b78 0,transparent 34%),radial-gradient(circle at 90% 10%,#3b1e65 0,transparent 30%),var(--bg)}}
      .wrap{{max-width:1450px;margin:auto;padding:34px 22px 60px}} .topbar{{display:flex;justify-content:space-between;align-items:center;gap:20px;margin-bottom:26px}} .brand{{display:flex;gap:14px;align-items:center}} .logo{{width:48px;height:48px;border-radius:16px;background:linear-gradient(135deg,var(--cyan),var(--purple));box-shadow:0 10px 30px #8b5cf655;display:grid;place-items:center;font-size:24px}} h1,h2,h3,p{{margin:0}} h1{{font-size:28px}} h2{{font-size:18px;margin-bottom:18px}} h3{{font-size:20px;margin-top:4px}} .sub,.eyebrow,.meta,.identity-grid span{{color:var(--muted);font-size:12px}} .eyebrow{{direction:ltr;display:block;letter-spacing:.08em}}
      .stats,.grid{{display:grid;grid-template-columns:repeat(4,1fr);gap:16px}} .stat,.panel,.bot-card{{background:linear-gradient(145deg,#151f37dd,#0f172add);border:1px solid var(--line);border-radius:22px;box-shadow:0 18px 45px #0003;backdrop-filter:blur(12px)}} .stat{{padding:20px}} .stat strong{{display:block;font-size:30px;margin-top:8px}} .stat.cyan{{border-color:#22d3ee66}} .stat.green{{border-color:#34d39966}} .stat.purple{{border-color:#8b5cf666}}
      .panel{{padding:24px;margin-top:22px}} .grid{{grid-template-columns:repeat(auto-fit,minmax(360px,1fr))}} .bot-card{{padding:22px;position:relative;overflow:hidden}} .bot-card::before{{content:"";position:absolute;inset:0 0 auto;height:3px;background:linear-gradient(90deg,var(--cyan),var(--purple));opacity:.9}} .bot-card.danger::before{{background:linear-gradient(90deg,var(--red),#f97316)}} .bot-head,.state-row,.actions,.runtime-actions{{display:flex;align-items:center;gap:10px;flex-wrap:wrap}} .bot-head{{justify-content:space-between;margin-bottom:20px}} .status-dot{{width:11px;height:11px;border-radius:50%;background:var(--muted);box-shadow:0 0 0 5px #93a4c522}} .online .status-dot{{background:var(--green);box-shadow:0 0 0 5px #34d39922}} .danger .status-dot{{background:var(--red);box-shadow:0 0 0 5px #fb718522}}
      .identity-grid{{display:grid;grid-template-columns:repeat(2,1fr);gap:12px;margin-bottom:18px}} .identity-grid div{{padding:12px;border-radius:14px;background:#0b1325;border:1px solid #21304e}} .identity-grid strong{{display:block;margin-top:5px;font-size:14px;overflow-wrap:anywhere}} .state-row{{border-top:1px solid var(--line);border-bottom:1px solid var(--line);padding:14px 0;margin-bottom:14px;font-size:13px}} .pill{{padding:5px 10px;border-radius:999px;font-size:11px;background:#293752;color:var(--muted)}} .pill.ok,.pill.online{{background:#0d3a35;color:var(--green)}} .pill.danger{{background:#401c2d;color:var(--red)}} .meta{{line-height:2;margin-bottom:15px}}
      form{{display:flex;gap:8px;align-items:center;flex-wrap:wrap}} input{{min-width:180px;flex:1;padding:11px 13px;border:1px solid var(--line);border-radius:12px;background:#0b1325;color:var(--text);outline:none}} input:focus{{border-color:var(--cyan);box-shadow:0 0 0 3px #22d3ee22}} button{{border:0;border-radius:11px;padding:10px 14px;color:white;cursor:pointer;font:inherit;transition:.2s;white-space:nowrap}} button:hover{{transform:translateY(-1px);filter:brightness(1.12)}} .primary{{background:linear-gradient(135deg,#7c3aed,#2563eb)}} .ghost{{background:#243452}} .runtime-actions{{margin-top:12px;border-top:1px solid var(--line);padding-top:14px}} .runtime-actions form button{{background:linear-gradient(135deg,#0891b2,#2563eb);font-size:12px}} .notice{{margin-bottom:18px;padding:13px 16px;border-radius:13px}} .ok{{color:var(--green)}} .error{{color:var(--red)}} .notice.ok{{background:#0d3a3533}} .notice.error{{background:#401c2d66}} .form-grid{{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;align-items:end}} .form-grid label{{display:flex;flex-direction:column;gap:7px;color:var(--muted);font-size:13px}} .form-grid button{{height:43px}} @media(max-width:800px){{.stats,.form-grid{{grid-template-columns:1fr 1fr}}}} @media(max-width:520px){{.stats,.form-grid{{grid-template-columns:1fr}}.wrap{{padding:20px 12px}}.grid{{grid-template-columns:1fr;}}}}
    </style></head><body><main class="wrap"><header class="topbar"><div class="brand"><div class="logo">✦</div><div><h1>مرکز کنترل بات‌ها</h1><p class="sub">مدیریت اتصال، امنیت توکن و اجرای سرویس‌ها</p></div></div><span class="pill online">پنل امن سوپرادمین</span></header>
    <div class="stats"><div class="stat cyan"><span class="sub">همه بات‌ها</span><strong>{len(rows)}</strong></div><div class="stat green"><span class="sub">اتصال تأییدشده</span><strong>{connected_count}</strong></div><div class="stat purple"><span class="sub">در حال اجرا</span><strong>{running_count}</strong></div><div class="stat"><span class="sub">وضعیت اطلاعات</span><strong>محلی</strong></div></div>
    {notice}<section class="panel"><h2>افزودن بات مشاور</h2><form class="form-grid" method="post" action="/api/admin/bots/consultant"><input type="hidden" name="csrf_token" value="{html.escape(csrf_token)}"><label>نام مشاور<input name="advisor_name" required maxlength="200"></label><label>شناسه عددی صاحب بات در بله<input name="bale_owner_id" inputmode="numeric" pattern="[0-9]+" required></label><label>توکن<input name="token" type="password" autocomplete="new-password" required></label><button class="primary" type="submit">＋ افزودن بات مشاور</button></form></section>
    <section class="panel"><h2>بات‌های ثبت‌شده</h2><div class="grid">{''.join(entries)}</div></section></main><script>document.querySelectorAll('form').forEach(function(f){{f.addEventListener('submit',function(e){{var b=f.querySelector('button[type=submit]');if(b&&f.action.includes('/runtime/')){{b.disabled=true;b.textContent='در حال ثبت...';}}}});}});setTimeout(function(){{location.reload();}},15000);</script></body></html>"""
    result = HTMLResponse(page)
    if not csrf_cookie_valid:
        result.set_cookie(CSRF_COOKIE, csrf_token, httponly=False, samesite="lax", secure=APP_BASE_URL.startswith("https://"), max_age=SESSION_TTL_SECONDS)
    return result


async def _verify_ciphertext(ciphertext: str | None) -> BotVerification:
    if not ciphertext:
        return BotVerification(False, "token_unavailable", "توکنی برای بررسی ثبت نشده است.")
    try:
        token = decrypt_token(ciphertext)
    except Exception:
        return BotVerification(False, "token_unavailable", "توکن قابل بررسی نیست.")
    return await verify_token(token)


async def _notify_order_user(order_id: int, text: str) -> None:
    client = None
    try:
        with session_scope() as db:
            order = db.get(Order, order_id)
            if not order or not order.bot_id:
                return
            snapshot = json.loads(order.snapshot_json or "{}")
            user_id = snapshot.get("bale_user_id")
            tenant = db.scalar(select(Tenant).where(Tenant.bot_id == order.bot_id))
            if not user_id or not tenant or not tenant.token_ciphertext:
                return
            token = decrypt_token(tenant.token_ciphertext)
        client = default_client_factory(token)
        await client.send_message(user_id, text)
    except Exception:
        return
    finally:
        if client is not None:
            try:
                await client.aclose()
            except Exception:
                pass


async def _notify_ticket_user(ticket_id: int, text: str) -> None:
    client = None
    try:
        with session_scope() as db:
            ticket = db.get(SupportTicket, ticket_id)
            tenant = db.scalar(select(Tenant).where(Tenant.bot_id == ticket.bot_id)) if ticket and ticket.bot_id else None
            if not ticket or not tenant or not ticket.bale_user_id or not tenant.token_ciphertext:
                return
            token = decrypt_token(tenant.token_ciphertext)
            user_id = ticket.bale_user_id
        client = default_client_factory(token)
        await client.send_message(user_id, text)
    except Exception:
        return
    finally:
        if client is not None:
            try:
                await client.aclose()
            except Exception:
                pass


@app.post("/api/admin/bots/{bot_id}/runtime/{command}")
async def admin_runtime_command(
    bot_id: str,
    command: str,
    csrf_token: Annotated[str, Form(min_length=1)],
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    if command not in {"start", "stop", "restart"}:
        raise HTTPException(status_code=404, detail="runtime command is not enabled")
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
        if tenant is None:
            raise HTTPException(status_code=404, detail="bot not found")
        if tenant.execution_mode == "external":
            raise HTTPException(status_code=409, detail="external runtime is not centrally controlled")
        if not tenant.token_ciphertext:
            raise HTTPException(status_code=409, detail="bot token is not registered")
        desired = "stopped" if command == "stop" else "starting"
        config = _tenant_config(tenant)
        config["desired_status"] = desired
        config["runtime_status"] = "stopped" if command == "stop" else "starting"
        _save_tenant_config(tenant, config)
        db.add(RuntimeCommand(command_id=secrets.token_hex(16), bot_id=bot_id, command=command, requested_by=int(session["owner_id"])))
    return RedirectResponse("/admin/bots?saved=1", status_code=303)


@app.post("/api/admin/bots/{bot_id}/external")
async def admin_register_external(
    bot_id: str,
    csrf_token: Annotated[str, Form(min_length=1)],
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    _: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
        if tenant is None:
            raise HTTPException(status_code=404, detail="bot not found")
        tenant.execution_mode = "external"
        config = _tenant_config(tenant)
        config["execution_mode"] = "external"
        config.setdefault("external_health", "unknown")
        _save_tenant_config(tenant, config)
    return RedirectResponse("/admin/bots?saved=1", status_code=303)


@app.get("/api/admin/bots/{bot_id}/runtime")
async def admin_runtime_status(bot_id: str, _: dict = Depends(require_superadmin)) -> dict:
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
        if tenant is None:
            raise HTTPException(status_code=404, detail="bot not found")
        config = _tenant_config(tenant)
        command = db.scalar(select(RuntimeCommand).where(RuntimeCommand.bot_id == bot_id).order_by(RuntimeCommand.requested_at.desc()))
        order_count = db.scalar(select(func.count()).select_from(Order).where(Order.bot_id == bot_id)) or 0
        paid_count = db.scalar(select(func.count()).select_from(Order).where(Order.bot_id == bot_id, Order.status.in_(("paid", "active", "completed")))) or 0
        return {"bot_id": bot_id, "connection_status": config.get("connection_status", "pending"), "desired_status": config.get("desired_status", "stopped"), "runtime_status": config.get("runtime_status", "stopped"), "runtime_version": config.get("runtime_version") or "ثبت نشده", "last_successful_connection_at": config.get("last_successful_connection_at"), "last_successful_poll_at": config.get("last_successful_poll_at"), "startup_at": config.get("startup_at"), "last_error": config.get("last_runtime_error", ""), "last_command": command.status if command else None, "business": {"orders_total": order_count, "orders_completed": paid_count}}


def _duplicate_label(db, tenant: Tenant, result: BotVerification) -> str:
    if db.scalar(select(ReporterBot.id).where(ReporterBot.bale_bot_id == result.bale_bot_id)):
        return "بات گزارشگر مرکزی"
    identity = _duplicate_identity(db, tenant, result)
    if identity:
        return identity.display_name or (f"@{identity.username}" if identity.username else identity.bale_bot_id)
    return ""


@app.post("/api/admin/bots/{bot_id}/verify")
async def admin_verify_connection(
    bot_id: str,
    csrf_token: Annotated[str, Form(min_length=1)],
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    _: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
        if not tenant:
            raise HTTPException(status_code=404, detail="bot not found")
        ciphertext = tenant.token_ciphertext
    result = await _verify_ciphertext(ciphertext)
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
        if result.ok:
            duplicate = _duplicate_label(db, tenant, result)
            if duplicate:
                failure = BotVerification(False, "duplicate_bot", "این بات قبلاً در محیط ثبت شده است.")
                _record_verification_failure(tenant, failure)
                return _error_redirect("duplicate_bot", duplicate)
            _record_verification_success(db, tenant, result)
            return RedirectResponse("/admin/bots?saved=1", status_code=303)
        _record_verification_failure(tenant, result)
    return _error_redirect(result.code)


@app.post("/api/admin/bots/{bot_id}/external/verify")
async def admin_verify_external_identity(
    bot_id: str,
    token: Annotated[str | None, Form(max_length=500)] = None,
    csrf_token: Annotated[str, Form(min_length=1)] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    _: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
        if tenant is None:
            raise HTTPException(status_code=404, detail="bot not found")
        if tenant.execution_mode != "external":
            raise HTTPException(status_code=409, detail="external identity verification is only for external bots")
        ciphertext = tenant.token_ciphertext
    token_value = (token or "").strip()
    if token_value:
        result = await verify_token(token_value)
    else:
        result = await _verify_ciphertext(ciphertext)
    base = f"/admin/bots/{quote(bot_id, safe='')}"
    if not result.ok:
        return RedirectResponse(f"{base}?verify_error={quote(result.code, safe='')}", status_code=303)
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
        existing = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id))
        duplicate = _duplicate_label(db, tenant, result)
        old_id = str(existing.bale_bot_id) if existing else ""
        if duplicate or (old_id and old_id != result.bale_bot_id):
            detected = f"{result.bale_bot_id}|@{result.username.lstrip('@')}"
            return RedirectResponse(f"{base}?verify_error=identity_mismatch&detected={quote(detected, safe='')}", status_code=303)
        if token_value:
            try:
                tenant.token_ciphertext = encrypt_token(token_value)
            except RuntimeError:
                return RedirectResponse(f"{base}?verify_error=encryption_unavailable", status_code=303)
        _record_verification_success(db, tenant, result)
        config = _tenant_config(tenant)
        config["external_identity_verified"] = True
        config["external_health"] = config.get("external_health", "unknown")
        _save_tenant_config(tenant, config)
    return RedirectResponse(f"{base}?verify_error=verified", status_code=303)


@app.post("/api/admin/bots/{bot_id}/token")
async def admin_set_token(
    bot_id: str,
    token: Annotated[str, Form(min_length=1, max_length=500)],
    csrf_token: Annotated[str, Form(min_length=1)],
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    _: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    if not token.strip():
        raise HTTPException(status_code=422, detail="token is required")
    verification = await verify_token(token.strip())
    if not verification.ok:
        return _error_redirect(verification.code)
    try:
        encrypted = encrypt_token(token.strip())
    except RuntimeError:
        return _error_redirect("encryption_unavailable")
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
        if not tenant:
            raise HTTPException(status_code=404, detail="bot not found")
        duplicate = _duplicate_label(db, tenant, verification)
        if duplicate:
            return _error_redirect("duplicate_bot", duplicate)
        tenant.token_ciphertext = encrypted
        _record_verification_success(db, tenant, verification)
    return RedirectResponse(f"/admin/bots/{quote(bot_id, safe='')}?saved=1", status_code=303)


@app.post("/api/admin/bots/consultant")
async def admin_add_consultant(
    advisor_name: Annotated[str, Form(min_length=1, max_length=200)],
    bale_owner_id: Annotated[str, Form(min_length=1, max_length=30)],
    token: Annotated[str, Form(min_length=1, max_length=500)],
    csrf_token: Annotated[str, Form(min_length=1)],
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    _: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    owner_id = bale_owner_id.strip()
    if not owner_id.isdigit() or int(owner_id) <= 0:
        raise HTTPException(status_code=422, detail="bale owner id must be numeric")
    if not token.strip():
        raise HTTPException(status_code=422, detail="token is required")
    verification = await verify_token(token.strip())
    if not verification.ok:
        return _error_redirect(verification.code)
    bot_id = f"consultant_{owner_id}"
    try:
        encrypted = encrypt_token(token.strip())
    except RuntimeError:
        return _error_redirect("encryption_unavailable")
    with session_scope() as db:
        if db.scalar(select(Tenant).where(Tenant.bot_id == bot_id)):
            raise HTTPException(status_code=409, detail="a bot already exists for this owner")
        existing_identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.bale_bot_id == verification.bale_bot_id))
        if db.scalar(select(ReporterBot.id).where(ReporterBot.bale_bot_id == verification.bale_bot_id)):
            return _error_redirect("duplicate_bot", "بات گزارشگر مرکزی")
        if existing_identity:
            detected = existing_identity.display_name or (f"@{existing_identity.username}" if existing_identity.username else verification.bale_bot_id)
            return _error_redirect("duplicate_bot", detected)
        username = f"bale-owner-{owner_id}"
        owner = db.scalar(select(Owner).where(Owner.username == username))
        if owner is None:
            owner = Owner(username=username, display_name=advisor_name.strip(), password_hash=hash_password(secrets.token_urlsafe(32)), role="owner")
            db.add(owner)
            db.flush()
        config = {"bot_type": "advisor", "environment": "production", "execution_mode": "central", "bale_owner_id": owner_id}
        tenant = Tenant(bot_id=bot_id, display_name=advisor_name.strip(), bot_type="advisor", environment="production", execution_mode="central", status="pending_token", token_ciphertext=encrypted, config_json=json.dumps(config, ensure_ascii=False), owner_id=owner.id)
        db.add(tenant)
        db.flush()
        _record_verification_success(db, tenant, verification)
    return RedirectResponse("/admin/bots?saved=1", status_code=303)


@app.get("/api/tenants")
async def tenants(session: dict = Depends(require_owner_or_superadmin)) -> JSONResponse:
    with session_scope() as db:
        query = select(Tenant).where(Tenant.status != "archived", Tenant.id.not_in(known_reporter_fixture_ids(db))).order_by(Tenant.created_at.desc())
        if session.get("role") != "superadmin":
            query = query.where(Tenant.owner_id == int(session["owner_id"]))
        rows = db.scalars(query).all()
        _audit(db, session, "bot.configuration.list.viewed", "all", "private bot configuration list viewed")
        return JSONResponse({"tenants": [{"bot_id": x.bot_id, "display_name": x.display_name, "status": x.status, "owner_id": x.owner_id, "bot_type": x.bot_type, "environment": x.environment, "execution_mode": x.execution_mode, "contact_name": _tenant_config(x).get("advisor_name", ""), "contact_phone": _tenant_config(x).get("advisor_phone", ""), "contact_apply_label": "اعمال روی سرور تأیید نشده" if x.execution_mode == "external" else "در شروع بعدی worker اعمال می‌شود", "last_seen_at": x.last_seen_at.isoformat() if x.last_seen_at else None} for x in rows]})


def _tenant_for(db, bot_id: str, session: dict) -> Tenant:
    tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
    if not tenant:
        raise HTTPException(status_code=404, detail="bot not found")
    if session.get("role") != "superadmin" and tenant.owner_id != int(session["owner_id"]):
        raise HTTPException(status_code=403, detail="bot access denied")
    return tenant


@app.get("/api/tenants/{bot_id}/summary")
async def tenant_summary(bot_id: str, session: dict = Depends(require_owner_or_superadmin)) -> dict:
    with session_scope() as db:
        _tenant_for(db, bot_id, session)
        return {
            "bot_id": bot_id,
            "users": db.scalar(select(func.count(func.distinct(BotUser.bale_user_id))).where(BotUser.bot_id == bot_id, BotUser.bale_user_id.is_not(None), func.trim(BotUser.bale_user_id) != "")) or 0,
            "events": db.scalar(select(func.count()).select_from(Event).where(Event.bot_id == bot_id)) or 0,
            "leads": db.scalar(select(func.count()).select_from(Lead).where(Lead.bot_id == bot_id)) or 0,
        }


@app.get("/api/tenants/{bot_id}/users-legacy", include_in_schema=False)
async def tenant_users(bot_id: str, page: int = 1, page_size: int = 50, session: dict = Depends(require_owner_or_superadmin)) -> dict:
    page, page_size = max(page, 1), min(max(page_size, 1), 100)
    with session_scope() as db:
        _tenant_for(db, bot_id, session)
        base = select(BotUser).where(BotUser.bot_id == bot_id)
        total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
        rows = db.scalars(base.order_by(BotUser.last_seen_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
        _audit(db, session, "bot.users.viewed", bot_id, "legacy private user list viewed")
        return {"users": [{"bale_user_id": x.bale_user_id, "chat_id": x.chat_id, "username": x.username, "first_name": x.first_name, "last_name": x.last_name, "phone": x.phone, "first_seen_at": x.first_seen_at.isoformat(), "last_seen_at": x.last_seen_at.isoformat()} for x in rows], "page": page, "page_size": page_size, "total": total, "pages": max((total + page_size - 1) // page_size, 1)}


@app.get("/api/tenants/{bot_id}/leads")
async def tenant_leads(bot_id: str, page: int = 1, page_size: int = 50, session: dict = Depends(require_owner_or_superadmin)) -> dict:
    page, page_size = max(page, 1), min(max(page_size, 1), 100)
    with session_scope() as db:
        _tenant_for(db, bot_id, session)
        base = select(Lead).where(Lead.bot_id == bot_id)
        total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
        rows = db.scalars(base.order_by(Lead.created_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
        _audit(db, session, "bot.leads.viewed", bot_id, "private leads viewed")
        return {"leads": [{"id": x.id, "bale_user_id": x.bale_user_id, "lead_type": x.lead_type, "created_at": x.created_at.isoformat(), "payload": json.loads(x.payload_json)} for x in rows], "page": page, "page_size": page_size, "total": total, "pages": max((total + page_size - 1) // page_size, 1)}


@app.get("/api/tenants/{bot_id}/events")
async def tenant_events(bot_id: str, page: int = 1, page_size: int = 50, session: dict = Depends(require_owner_or_superadmin)) -> dict:
    page, page_size = max(page, 1), min(max(page_size, 1), 100)
    with session_scope() as db:
        _tenant_for(db, bot_id, session)
        base = select(Event).where(Event.bot_id == bot_id)
        total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
        rows = db.scalars(base.order_by(Event.occurred_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
        return {"events": [{"id": x.id, "bale_user_id": x.bale_user_id, "event_type": x.event_type, "outcome": x.outcome, "occurred_at": x.occurred_at.isoformat()} for x in rows], "page": page, "page_size": page_size, "total": total, "pages": max((total + page_size - 1) // page_size, 1)}


def _parse_optional_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        raise HTTPException(status_code=422, detail="invalid date filter")


@app.get("/api/tenants/{bot_id}/users")
async def tenant_users_v2(bot_id: str, page: int = 1, page_size: int = 50, q: str = "", session: dict = Depends(require_owner_or_superadmin)) -> dict:
    page, page_size = max(page, 1), min(max(page_size, 1), 100)
    with session_scope() as db:
        _tenant_for(db, bot_id, session)
        base = select(BotUser).where(BotUser.bot_id == bot_id)
        if q.strip():
            needle = f"%{q.strip()}%"
            base = base.where(BotUser.bale_user_id.ilike(needle) | BotUser.chat_id.ilike(needle) | BotUser.username.ilike(needle) | BotUser.first_name.ilike(needle) | BotUser.last_name.ilike(needle) | BotUser.phone.ilike(needle))
        total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
        rows = db.scalars(base.order_by(BotUser.last_seen_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
        result = []
        for user in rows:
            interactions = interaction_count(db, user)
            result.append({"bale_user_id": user.bale_user_id, "chat_id": user.chat_id, "display_name": " ".join(x for x in (user.first_name, user.last_name) if x).strip() or "ثبت نشده", "username": user.username or "ثبت نشده", "phone": user.phone or "ثبت نشده", "phone_source": user.phone_source or "ثبت نشده", "interactions": interactions, "first_seen_at": user.first_seen_at.isoformat(), "last_seen_at": user.last_seen_at.isoformat()})
        last_received = db.scalar(select(func.max(BotUser.last_seen_at)).where(BotUser.bot_id == bot_id))
        _audit(db, session, "bot.users.viewed", bot_id, "private bot user list viewed")
        source = "کپی legacy users.jsonl واردشده به دیتابیس" if bot_id == "tenant_001" else "دیتابیس runtime"
        return {"users": result, "page": page, "page_size": page_size, "total": total, "pages": max((total + page_size - 1) // page_size, 1), "source": source, "last_received_at": last_received.isoformat() if last_received else None}


@app.get("/api/admin/users")
async def admin_users(page: int = 1, page_size: int = 50, q: str = "", bot_id: str = "", environment: str = "",
                      view: str = "users", session: dict = Depends(require_superadmin)) -> dict:
    with session_scope() as db:
        result = (list_unmatched_contacts if view == "contacts" else list_users)(db, page=page, page_size=page_size, q=q, bot_id=bot_id, environment=environment)
        _audit(db, session, "admin.users.viewed", bot_id or "all", "central user list viewed")
        return result


@app.get("/api/admin/users/{bale_user_id}")
async def admin_user_detail(bale_user_id: str, page: int = 1, page_size: int = 50, bot_id: str = "",
                            session: dict = Depends(require_superadmin)) -> dict:
    with session_scope() as db:
        result = user_detail(db, str(bale_user_id).strip(), page=page, page_size=page_size, bot_id=bot_id)
        if result is None:
            raise HTTPException(status_code=404, detail="user not found")
        _audit(db, session, "admin.user.detail.viewed", bale_user_id, "central user detail viewed")
        return result


@app.get("/api/tenants/{bot_id}/users/{user_id}/timeline")
async def tenant_user_timeline(bot_id: str, user_id: str, page: int = 1, page_size: int = 50, session: dict = Depends(require_owner_or_superadmin)) -> dict:
    page, page_size = max(page, 1), min(max(page_size, 1), 100)
    with session_scope() as db:
        _tenant_for(db, bot_id, session)
        user = db.scalar(select(BotUser).where(BotUser.bot_id == bot_id, BotUser.bale_user_id == user_id))
        if not user:
            raise HTTPException(status_code=404, detail="user not found")
        events = db.scalars(select(Event).where(user_events(bot_id, user.bale_user_id, user.chat_id)).order_by(Event.occurred_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
        clicks = db.scalars(select(ButtonClick).where(ButtonClick.bot_id == bot_id, ButtonClick.bale_user_id == user_id).order_by(ButtonClick.occurred_at.desc()).limit(page_size)).all()
        _audit(db, session, "bot.user.timeline.viewed", bot_id, "private user timeline viewed")
        return {"user": {"bale_user_id": user.bale_user_id, "chat_id": user.chat_id, "display_name": " ".join(x for x in (user.first_name, user.last_name) if x).strip() or "ثبت نشده"}, "events": [{"type": x.event_type, "at": x.occurred_at.isoformat(), "outcome": x.outcome} for x in events], "button_clicks": [{"button_id": x.button_id, "button_label": x.button_label, "at": x.occurred_at.isoformat()} for x in clicks]}


@app.get("/api/tenants/{bot_id}/button-stats")
async def tenant_button_stats(bot_id: str, page: int = 1, page_size: int = 25, q: str = "", trade_type: str = "", start: str = "", end: str = "", session: dict = Depends(require_owner_or_superadmin)) -> dict:
    page, page_size = max(page, 1), min(max(page_size, 1), 100)
    start_dt, end_dt = _parse_optional_datetime(start), _parse_optional_datetime(end)
    with session_scope() as db:
        _tenant_for(db, bot_id, session)
        base = select(ButtonClick.button_id, func.count(ButtonClick.id).label("selections"), func.count(func.distinct(ButtonClick.bale_user_id)).label("unique_users"), func.min(ButtonClick.occurred_at).label("first_at"), func.max(ButtonClick.occurred_at).label("last_at")).where(ButtonClick.bot_id == bot_id)
        if q.strip():
            base = base.where(ButtonClick.button_id.ilike(f"%{q.strip()}%") | ButtonClick.button_label.ilike(f"%{q.strip()}%"))
        if trade_type:
            base = base.where(ButtonClick.trade_type == trade_type)
        if start_dt:
            base = base.where(ButtonClick.occurred_at >= start_dt)
        if end_dt:
            base = base.where(ButtonClick.occurred_at <= end_dt)
        grouped = base.group_by(ButtonClick.button_id).order_by(func.count(ButtonClick.id).desc())
        rows = db.execute(grouped.offset((page - 1) * page_size).limit(page_size)).all()
        total = db.scalar(select(func.count()).select_from(select(ButtonClick.button_id).where(ButtonClick.bot_id == bot_id).group_by(ButtonClick.button_id).subquery())) or 0
        coverage_start = db.scalar(select(func.min(ButtonClick.occurred_at)).where(ButtonClick.bot_id == bot_id))
        result = []
        for x in rows:
            latest = db.scalar(select(ButtonClick).where(ButtonClick.bot_id == bot_id, ButtonClick.button_id == x.button_id).order_by(ButtonClick.occurred_at.desc()).limit(1))
            result.append({"button_id": x.button_id, "button_label": latest.button_label if latest else "", "selections": x.selections, "unique_users": x.unique_users, "completed_searches": None, "related_visits": None, "first_at": x.first_at.isoformat() if x.first_at else None, "last_at": x.last_at.isoformat() if x.last_at else None})
        return {"button_stats": result, "page": page, "page_size": page_size, "total": total, "pages": max((total + page_size - 1) // page_size, 1), "coverage_start": coverage_start.isoformat() if coverage_start else None, "related_metrics_note": "برای جستجو و بازدید، رابطهٔ مستند با دکمه در دادهٔ فعلی ثبت نشده است."}


@app.get("/api/tenants/{bot_id}/button-stats/{button_id}/users")
async def tenant_button_users(bot_id: str, button_id: str, page: int = 1, page_size: int = 50, session: dict = Depends(require_owner_or_superadmin)) -> dict:
    page, page_size = max(page, 1), min(max(page_size, 1), 100)
    with session_scope() as db:
        _tenant_for(db, bot_id, session)
        base = select(ButtonClick.bale_user_id, func.count(ButtonClick.id).label("selections"), func.max(ButtonClick.occurred_at).label("last_selected")).where(ButtonClick.bot_id == bot_id, ButtonClick.button_id == button_id).group_by(ButtonClick.bale_user_id).order_by(func.max(ButtonClick.occurred_at).desc())
        rows = db.execute(base.offset((page - 1) * page_size).limit(page_size)).all()
        total = db.scalar(select(func.count()).select_from(select(ButtonClick.bale_user_id).where(ButtonClick.bot_id == bot_id, ButtonClick.button_id == button_id).group_by(ButtonClick.bale_user_id).subquery())) or 0
        return {"users": [{"user_id": x.bale_user_id, "selections": x.selections, "last_selected": x.last_selected.isoformat() if x.last_selected else None} for x in rows], "page": page, "page_size": page_size, "total": total, "pages": max((total + page_size - 1) // page_size, 1)}


def _analytics_bounds(start: str = "", end: str = "") -> tuple[datetime | None, datetime | None]:
    """Parse an inclusive date range without making a missing range look like zero data."""
    start_dt = _parse_optional_datetime(start)
    end_dt = _parse_optional_datetime(end)
    if end and len(end.strip()) == 10 and end_dt is not None:
        end_dt += timedelta(days=1)
    return start_dt, end_dt


def _analytics_scope(column, start_dt: datetime | None, end_dt: datetime | None):
    conditions = []
    if start_dt is not None:
        conditions.append(column >= start_dt)
    if end_dt is not None:
        conditions.append(column < end_dt)
    return conditions


def _analytics_metric(value, available: bool, href: str, note: str = "") -> dict:
    return {
        "value": value if available else None,
        "available": bool(available),
        "href": href,
        "note": note or ("داده ثبت نشده" if not available else ""),
    }


def _analytics_href(bot_id: str, metric: str, start: str, end: str, **extra: str) -> str:
    params = {"metric": metric, "start": start, "end": end, **extra}
    params = {key: value for key, value in params.items() if value not in (None, "")}
    return f"/api/tenants/{quote(bot_id, safe='')}/analytics/related?" + "&".join(
        f"{quote(str(key), safe='')}={quote(str(value), safe='')}" for key, value in params.items()
    )


def _event_payload(event: Event) -> dict:
    try:
        value = json.loads(event.payload_json or "{}")
        return value if isinstance(value, dict) else {}
    except (TypeError, json.JSONDecodeError):
        return {}


def _event_search_kind(event: Event) -> str | None:
    event_name = (event.event_type or "").lower()
    payload = _event_payload(event)
    if not any(term in event_name for term in ("search", "lookup", "code", "استعلام", "جستجو")):
        return None
    result_count = payload.get("result_count", payload.get("results_count"))
    if result_count is not None:
        try:
            return "empty" if int(result_count) == 0 else "success"
        except (TypeError, ValueError):
            pass
    outcome = (event.outcome or "").lower()
    if outcome in {"empty", "not_found", "no_result", "notfound", "ناموفق"} or any(term in event_name for term in ("empty", "not_found", "notfound")):
        return "empty"
    if outcome in {"ok", "success", "completed", "found"}:
        return "success"
    return None


def _button_category(button_id: str, button_label: str) -> str | None:
    haystack = f"{button_id} {button_label}".lower()
    if "apartment" in haystack or "آپارتمان" in haystack:
        return "آپارتمان"
    if "shop" in haystack or "مغازه" in haystack:
        return "مغازه"
    if "villa" in haystack or "house" in haystack or "خانه" in haystack or "ویلایی" in haystack:
        return "خانه ویلایی"
    if any(term in haystack for term in ("area", "region", "neighbour", "neighborhood", "arpick", "منطقه", "محله")):
        return "انتخاب مناطق"
    return None


def _analytics_meta(db, tenant: Tenant, bot: dict, events: list[Event], clicks: list[ButtonClick], users: list[BotUser], orders: list[Order], receipts: list[Receipt], subscriptions: list[Subscription]) -> dict:
    times = [x.occurred_at for x in events] + [x.occurred_at for x in clicks] + [x.first_seen_at for x in users] + [x.created_at for x in orders] + [x.submitted_at for x in receipts]
    times += [x.starts_at for x in subscriptions if x.starts_at]
    cache = _cache_view(db, tenant)
    config = _tenant_config(tenant)
    return {
        "execution_mode": bot["execution_mode"],
        "execution_label": bot["execution_label"],
        "external_health": bot["external_health_label"],
        "source_id": cache.get("source_id") or "داده ثبت نشده",
        "source_version": cache.get("source_version") or "داده ثبت نشده",
        "coverage_start": min(times).isoformat() if times else None,
        "last_sync_at": max(times).isoformat() if times else None,
        "source_last_successful": config.get("last_successful_connection_at") or None,
        "scope": f"فقط {tenant.bot_id} · محیط {tenant.environment}",
    }


@app.get("/api/tenants/{bot_id}/analytics")
async def tenant_analytics(
    bot_id: str,
    start: str = "",
    end: str = "",
    page: int = 1,
    page_size: int = 25,
    session: dict = Depends(require_owner_or_superadmin),
) -> dict:
    """Server-side analytics for one bot. Missing source coverage is null, never a fabricated zero."""
    page, page_size = max(page, 1), min(max(page_size, 1), 100)
    start_dt, end_dt = _analytics_bounds(start, end)
    with session_scope() as db:
        tenant = _tenant_for(db, bot_id, session)
        identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id))
        bot = _bot_view(tenant, identity)
        event_conditions = [Event.bot_id == bot_id, *_analytics_scope(Event.occurred_at, start_dt, end_dt)]
        click_conditions = [ButtonClick.bot_id == bot_id, *_analytics_scope(ButtonClick.occurred_at, start_dt, end_dt)]
        user_conditions = [BotUser.bot_id == bot_id]
        order_conditions = [Order.bot_id == bot_id, *_analytics_scope(Order.created_at, start_dt, end_dt)]
        receipt_conditions = [Receipt.bot_id == bot_id, *_analytics_scope(Receipt.submitted_at, start_dt, end_dt)]
        subscription_conditions = [Subscription.bot_id == bot_id, *_analytics_scope(Subscription.starts_at, start_dt, end_dt)]
        events = db.scalars(select(Event).where(*event_conditions)).all()
        clicks = db.scalars(select(ButtonClick).where(*click_conditions)).all()
        users = db.scalars(select(BotUser).where(*user_conditions)).all()
        orders = db.scalars(select(Order).where(*order_conditions)).all()
        receipts = db.scalars(select(Receipt).where(*receipt_conditions)).all()
        subscriptions = db.scalars(select(Subscription).where(*subscription_conditions)).all()

        click_groups: dict[str, dict] = {}
        for click in clicks:
            group = click_groups.setdefault(click.button_id, {"button_id": click.button_id, "button_label": click.button_label, "selections": 0, "users": set(), "first_at": click.occurred_at, "last_at": click.occurred_at})
            group["selections"] += 1
            group["users"].add(click.bale_user_id)
            group["first_at"] = min(group["first_at"], click.occurred_at)
            group["last_at"] = max(group["last_at"], click.occurred_at)
            if click.button_label:
                group["button_label"] = click.button_label
        event_users = {x.bale_user_id for x in events if x.bale_user_id}
        click_users = {x.bale_user_id for x in clicks if x.bale_user_id}
        order_users = set()
        renewals = 0
        renewal_field_seen = False
        target_bot_ids = set()
        for order in orders:
            try:
                snapshot = json.loads(order.snapshot_json or "{}")
            except (TypeError, json.JSONDecodeError):
                snapshot = {}
            if snapshot.get("bale_user_id"):
                order_users.add(str(snapshot["bale_user_id"]))
            if "renew" in snapshot:
                renewal_field_seen = True
                renewals += int(bool(snapshot.get("renew")))
            if snapshot.get("target_bot_id"):
                target_bot_ids.add(str(snapshot["target_bot_id"]))
        all_users = event_users | click_users | order_users
        event_count, click_count = len(events), len(clicks)
        search_success = sum(1 for event in events if _event_search_kind(event) == "success")
        search_empty = sum(1 for event in events if _event_search_kind(event) == "empty")
        code_events = sum(1 for event in events if any(term in (event.event_type or "").lower() for term in ("code", "lookup", "استعلام")))
        code_clicks = sum(1 for click in clicks if "search_code" in (click.button_id or "").lower() or "code" in (click.button_id or "").lower())
        visit_rows = [lead for lead in db.scalars(select(Lead).where(Lead.bot_id == bot_id, *_analytics_scope(Lead.created_at, start_dt, end_dt))).all() if "visit" in (lead.lead_type or "").lower() or "بازدید" in (lead.lead_type or "")]
        source_errors = [event for event in events if (event.outcome or "").lower() not in {"ok", "success", "completed"} or any(term in (event.event_type or "").lower() for term in ("source", "timeout", "error", "خطا"))]
        new_users = [user for user in users if (start_dt is None or user.first_seen_at >= start_dt) and (end_dt is None or user.first_seen_at < end_dt)]
        active_user_ids = all_users
        paid_orders = [order for order in orders if order.status in {"paid", "active", "completed"}]
        pending_orders = [order for order in orders if order.status in {"pending", "receipt_pending", "receipt_failed", "receipt_rejected"}]
        pending_receipts = [receipt for receipt in receipts if receipt.status == "pending"]
        approved_amount = sum(int(order.final_amount or 0) for order in paid_orders)
        plan_clicks = [click for click in clicks if any(term in (click.button_id or "").lower() for term in ("plan", "buy"))]
        plan_events = [event for event in events if "plan" in (event.event_type or "").lower()]

        base = f"/api/tenants/{quote(bot_id, safe='')}/analytics/related"
        def metric(name: str, value, available: bool, note: str = ""):
            return _analytics_metric(value, available, _analytics_href(bot_id, name, start, end), note)

        if bot["type"] == "advisor":
            categories: dict[str, dict] = {}
            for group in click_groups.values():
                category = _button_category(group["button_id"], group["button_label"])
                if not category:
                    continue
                row = categories.setdefault(category, {"selections": 0, "unique_users": set(), "last_at": group["last_at"]})
                row["selections"] += group["selections"]
                row["unique_users"].update(group["users"])
                row["last_at"] = max(row["last_at"], group["last_at"])
            button_rows = []
            for group in sorted(click_groups.values(), key=lambda item: (-item["selections"], item["button_id"])):
                button_rows.append({"button_id": group["button_id"], "button_label": group["button_label"], "selections": group["selections"], "unique_users": len(group["users"]), "category": _button_category(group["button_id"], group["button_label"]), "last_at": group["last_at"].isoformat()})
            advisor_metrics = {
                "users_new": metric("users_new", len(new_users), bool(users)),
                "users_active": metric("users_active", len(active_user_ids), bool(active_user_ids)),
                "interactions": metric("interactions", event_count + click_count, bool(event_count or click_count)),
                "code_lookups": metric("code_lookups", code_events or code_clicks, bool(code_events or code_clicks)),
                "search_success": metric("search_success", search_success, bool(search_success or search_empty)),
                "search_empty": metric("search_empty", search_empty, bool(search_success or search_empty)),
                "area_selections": metric("area_selections", categories.get("انتخاب مناطق", {}).get("selections"), "انتخاب مناطق" in categories),
                "property_type_selections": metric("property_type_selections", sum(row["selections"] for name, row in categories.items() if name in {"آپارتمان", "مغازه", "خانه ویلایی"}), any(name in categories for name in {"آپارتمان", "مغازه", "خانه ویلایی"})),
                "visit_requests": metric("visit_requests", len(visit_rows), bool(visit_rows) or bool(db.scalar(select(func.count()).select_from(Lead).where(Lead.bot_id == bot_id)))),
                "source_errors": metric("source_errors", len(source_errors), bool(source_errors) or bool(events)),
            }
            for category in ("آپارتمان", "مغازه", "خانه ویلایی"):
                row = categories.get(category)
                advisor_metrics[f"button_{category}"] = _analytics_metric(
                    {"selections": row["selections"], "unique_users": len(row["unique_users"]), "last_at": row["last_at"].isoformat()} if row else None,
                    bool(row),
                    _analytics_href(bot_id, "button_category", start, end, button_id=category),
                )
            button_total = len(button_rows)
            button_begin = (page - 1) * page_size
            button_rows = button_rows[button_begin:button_begin + page_size]
            related_note = "رابطهٔ انتخاب دسته با بازدید در دادهٔ فعلی ثبت نشده است."
            metrics = advisor_metrics
            extras = {"button_stats": button_rows, "button_stats_total": button_total, "button_stats_page": page, "button_stats_pages": max((button_total + page_size - 1) // page_size, 1), "related_visits_note": related_note}
        else:
            buyer_tenants = db.scalars(select(Tenant).where(Tenant.bot_id.in_(target_bot_ids))).all() if target_bot_ids else []
            launch_counts = {"ready": 0, "starting": 0, "error": 0, "pending": 0}
            for buyer in buyer_tenants:
                config = _tenant_config(buyer)
                runtime = config.get("runtime_status", buyer.status)
                if runtime == "running" or buyer.status in {"running", "connection_verified"}:
                    launch_counts["ready"] += 1
                elif runtime in {"starting", "queued"}:
                    launch_counts["starting"] += 1
                elif runtime == "error" or buyer.status == "error":
                    launch_counts["error"] += 1
                else:
                    launch_counts["pending"] += 1
            sales_metrics = {
                "unique_users": metric("unique_users", len(all_users), bool(all_users) or bool(users) or bool(orders)),
                "plan_selection": metric("plan_selection", len(plan_clicks) + len(plan_events), bool(plan_clicks or plan_events)),
                "incomplete_orders": metric("incomplete_orders", len(pending_orders), bool(orders)),
                "pending_receipts": metric("pending_receipts", len(pending_receipts), bool(receipts)),
                "approved_purchases": metric("approved_purchases", len(paid_orders), bool(orders)),
                "approved_amount": metric("approved_amount", approved_amount, bool(orders)),
                "renewals": metric("renewals", renewals, renewal_field_seen),
                "buyer_launch": metric("buyer_launch", launch_counts, bool(target_bot_ids)),
            }
            metrics = sales_metrics
            extras = {"button_stats": [], "button_stats_total": 0, "button_stats_page": 1, "button_stats_pages": 1, "related_visits_note": ""}
        meta = _analytics_meta(db, tenant, bot, events, clicks, users, orders, receipts, subscriptions)
        meta.update({"bot_id": bot_id, "display_name": tenant.display_name, "bot_type": bot["type"], "environment": tenant.environment})
        return {"bot": meta, "range": {"start": start or None, "end": end or None}, "metrics": metrics, **extras}


@app.get("/api/tenants/{bot_id}/analytics/related")
async def tenant_analytics_related(
    bot_id: str,
    metric: str,
    button_id: str = "",
    start: str = "",
    end: str = "",
    page: int = 1,
    page_size: int = 25,
    session: dict = Depends(require_owner_or_superadmin),
) -> dict:
    """Paginated drill-down endpoint. Every query is scoped by the requested bot_id."""
    page, page_size = max(page, 1), min(max(page_size, 1), 100)
    start_dt, end_dt = _analytics_bounds(start, end)
    with session_scope() as db:
        tenant = _tenant_for(db, bot_id, session)
        def paginate(items: list[dict]) -> dict:
            total = len(items)
            begin = (page - 1) * page_size
            return {"metric": metric, "rows": items[begin:begin + page_size], "page": page, "page_size": page_size, "total": total, "pages": max((total + page_size - 1) // page_size, 1), "bot_id": bot_id}

        if metric in {"users_new", "users_active", "unique_users"}:
            users = db.scalars(select(BotUser).where(BotUser.bot_id == bot_id).order_by(BotUser.last_seen_at.desc())).all()
            event_ids = {x for x in db.scalars(select(Event.bale_user_id).where(Event.bot_id == bot_id, Event.bale_user_id.is_not(None), *_analytics_scope(Event.occurred_at, start_dt, end_dt))).all() if x}
            click_ids = {x for x in db.scalars(select(ButtonClick.bale_user_id).where(ButtonClick.bot_id == bot_id, *_analytics_scope(ButtonClick.occurred_at, start_dt, end_dt))).all() if x}
            if metric == "users_new":
                users = [x for x in users if (start_dt is None or x.first_seen_at >= start_dt) and (end_dt is None or x.first_seen_at < end_dt)]
            elif metric in {"users_active", "unique_users"}:
                ids = event_ids | click_ids | {str(_event_payload(order).get("bale_user_id")) for order in db.scalars(select(Order).where(Order.bot_id == bot_id, *_analytics_scope(Order.created_at, start_dt, end_dt))).all() if _event_payload(order).get("bale_user_id")}
                users = [x for x in users if x.bale_user_id in ids]
                known = {x.bale_user_id for x in users}
                return paginate([{"user_id": item, "display_name": "ثبت نشده", "interactions": None, "last_at": None} for item in sorted(ids - known)] + [{"user_id": x.bale_user_id, "display_name": " ".join(y for y in (x.first_name, x.last_name) if y).strip() or "ثبت نشده", "interactions": None, "last_at": x.last_seen_at.isoformat()} for x in users])
            return paginate([{"user_id": x.bale_user_id, "display_name": " ".join(y for y in (x.first_name, x.last_name) if y).strip() or "ثبت نشده", "username": x.username or "ثبت نشده", "first_seen_at": x.first_seen_at.isoformat(), "last_seen_at": x.last_seen_at.isoformat()} for x in users])

        if metric in {"area_selections", "property_type_selections"}:
            clicks = db.scalars(select(ButtonClick).where(ButtonClick.bot_id == bot_id, *_analytics_scope(ButtonClick.occurred_at, start_dt, end_dt))).all()
            allowed = {"انتخاب مناطق"} if metric == "area_selections" else {"آپارتمان", "مغازه", "خانه ویلایی"}
            grouped: dict[str, dict] = {}
            for click in clicks:
                if _button_category(click.button_id, click.button_label) not in allowed:
                    continue
                row = grouped.setdefault(click.bale_user_id, {"selections": 0, "last_selected": click.occurred_at})
                row["selections"] += 1
                row["last_selected"] = max(row["last_selected"], click.occurred_at)
            result = []
            for user_id, row in sorted(grouped.items(), key=lambda item: item[1]["last_selected"], reverse=True):
                user = db.scalar(select(BotUser).where(BotUser.bot_id == bot_id, BotUser.bale_user_id == user_id))
                result.append({"user_id": user_id, "display_name": (" ".join(x for x in (user.first_name, user.last_name) if x).strip() if user else "ثبت نشده") or "ثبت نشده", "selections": row["selections"], "last_selected": row["last_selected"].isoformat()})
            return paginate(result)

        if metric in {"button", "button_category"} or (metric.startswith("button_") and metric not in {"button_stats"}):
            category_filter = button_id if metric == "button_category" else ""
            button_id = button_id if metric == "button" else ""
            clicks = db.scalars(select(ButtonClick).where(ButtonClick.bot_id == bot_id, *_analytics_scope(ButtonClick.occurred_at, start_dt, end_dt))).all()
            if button_id:
                clicks = [x for x in clicks if x.button_id == button_id]
            if category_filter:
                clicks = [x for x in clicks if _button_category(x.button_id, x.button_label) == category_filter]
            grouped: dict[str, dict] = {}
            for click in clicks:
                row = grouped.setdefault(click.bale_user_id, {"selections": 0, "last_selected": click.occurred_at})
                row["selections"] += 1
                row["last_selected"] = max(row["last_selected"], click.occurred_at)
            rows = [type("AnalyticsButtonUser", (), {"bale_user_id": key, "selections": value["selections"], "last_selected": value["last_selected"]}) for key, value in grouped.items()]
            rows.sort(key=lambda x: x.last_selected, reverse=True)
            result = []
            for row in rows:
                user = db.scalar(select(BotUser).where(BotUser.bot_id == bot_id, BotUser.bale_user_id == row.bale_user_id))
                result.append({"user_id": row.bale_user_id, "display_name": (" ".join(x for x in (user.first_name, user.last_name) if x).strip() if user else "ثبت نشده") or "ثبت نشده", "selections": row.selections, "last_selected": row.last_selected.isoformat() if row.last_selected else None})
            return paginate(result)

        if metric in {"users_active", "interactions", "code_lookups", "search_success", "search_empty", "source_errors", "plan_selection"}:
            events = db.scalars(select(Event).where(Event.bot_id == bot_id, *_analytics_scope(Event.occurred_at, start_dt, end_dt)).order_by(Event.occurred_at.desc())).all()
            rows = []
            for event in events:
                kind = _event_search_kind(event)
                name = (event.event_type or "").lower()
                match = metric == "interactions" or (metric == "code_lookups" and any(x in name for x in ("code", "lookup", "استعلام"))) or (metric == "search_success" and kind == "success") or (metric == "search_empty" and kind == "empty") or (metric == "source_errors" and ((event.outcome or "").lower() not in {"ok", "success", "completed"} or any(x in name for x in ("source", "timeout", "error", "خطا")))) or (metric == "plan_selection" and "plan" in name)
                if match:
                    rows.append({"id": event.id, "user_id": event.bale_user_id or "ثبت نشده", "event_type": event.event_type, "outcome": event.outcome, "occurred_at": event.occurred_at.isoformat()})
            if metric in {"interactions", "code_lookups", "plan_selection"}:
                click_rows = db.scalars(select(ButtonClick).where(ButtonClick.bot_id == bot_id, *_analytics_scope(ButtonClick.occurred_at, start_dt, end_dt)).order_by(ButtonClick.occurred_at.desc())).all()
                for click in click_rows:
                    name = (click.button_id or "").lower()
                    if metric == "interactions" or (metric == "code_lookups" and "code" in name) or (metric == "plan_selection" and ("plan" in name or "buy" in name)):
                        rows.append({"id": click.id, "user_id": click.bale_user_id, "event_type": click.button_id, "outcome": "ok", "occurred_at": click.occurred_at.isoformat()})
            rows.sort(key=lambda item: item["occurred_at"], reverse=True)
            return paginate(rows)

        if metric in {"visit_requests", "source_errors"}:
            leads = db.scalars(select(Lead).where(Lead.bot_id == bot_id, *_analytics_scope(Lead.created_at, start_dt, end_dt)).order_by(Lead.created_at.desc())).all()
            if metric == "visit_requests":
                return paginate([{"id": x.id, "user_id": x.bale_user_id or "ثبت نشده", "lead_type": x.lead_type, "created_at": x.created_at.isoformat()} for x in leads if "visit" in (x.lead_type or "").lower() or "بازدید" in (x.lead_type or "")])

        if metric in {"incomplete_orders", "pending_receipts", "approved_purchases", "approved_amount", "renewals", "buyer_launch"}:
            if metric == "pending_receipts":
                receipts = db.scalars(select(Receipt).where(Receipt.bot_id == bot_id, Receipt.status == "pending", *_analytics_scope(Receipt.submitted_at, start_dt, end_dt)).order_by(Receipt.submitted_at.desc())).all()
                return paginate([{"order_id": x.order_id, "user_id": x.bale_user_id or "ثبت نشده", "status": x.status, "submitted_at": x.submitted_at.isoformat()} for x in receipts])
            orders = db.scalars(select(Order).where(Order.bot_id == bot_id, *_analytics_scope(Order.created_at, start_dt, end_dt)).order_by(Order.created_at.desc())).all()
            result = []
            for order in orders:
                try:
                    snapshot = json.loads(order.snapshot_json or "{}")
                except (TypeError, json.JSONDecodeError):
                    snapshot = {}
                if metric == "incomplete_orders" and order.status in {"pending", "receipt_pending", "receipt_failed", "receipt_rejected"}:
                    result.append({"order_id": order.id, "user_id": snapshot.get("bale_user_id", "ثبت نشده"), "status": order.status, "amount": order.final_amount, "created_at": order.created_at.isoformat()})
                elif metric in {"approved_purchases", "approved_amount"} and order.status in {"paid", "active", "completed"}:
                    result.append({"order_id": order.id, "user_id": snapshot.get("bale_user_id", "ثبت نشده"), "status": order.status, "amount": order.final_amount, "created_at": order.created_at.isoformat()})
                elif metric == "renewals" and bool(snapshot.get("renew")):
                    result.append({"order_id": order.id, "user_id": snapshot.get("bale_user_id", "ثبت نشده"), "status": order.status, "created_at": order.created_at.isoformat()})
            if metric == "buyer_launch":
                target_ids = {str(json.loads(x.snapshot_json or "{}").get("target_bot_id")) for x in orders if json.loads(x.snapshot_json or "{}").get("target_bot_id")}
                tenants = db.scalars(select(Tenant).where(Tenant.bot_id.in_(target_ids))).all() if target_ids else []
                result = [{"bot_id": x.bot_id, "display_name": x.display_name, "status": x.status, "execution_mode": x.execution_mode, "last_error": x.last_error or "ثبت نشده"} for x in tenants]
            return paginate(result)
        return {"metric": metric, "rows": [], "page": page, "page_size": page_size, "total": 0, "pages": 1, "bot_id": bot_id, "note": "معیار پشتیبانی نمی‌شود"}


@app.post("/api/admin/plans/save")
async def save_plan(
    plan_id: Annotated[int | None, Form()] = None,
    name: Annotated[str, Form()] = "",
    environment: Annotated[str, Form()] = "production",
    description: Annotated[str, Form()] = "",
    features: Annotated[str, Form()] = "",
    price: Annotated[int, Form()] = 0,
    duration_days: Annotated[int, Form()] = 0,
    duration_value: Annotated[int, Form()] = 0,
    duration_unit: Annotated[str, Form()] = "day",
    is_active: Annotated[str, Form()] = "1",
    csrf_token: Annotated[str, Form(min_length=1)] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if duration_value < 1 and duration_days > 0:
        duration_value, duration_unit = duration_days, "day"
    if duration_unit not in {"day", "month"}:
        raise HTTPException(status_code=422, detail="invalid duration unit")
    if duration_value < 1:
        raise HTTPException(status_code=422, detail="invalid duration")
    duration_days = duration_value if duration_unit == "day" else duration_value * 30
    if not _csrf_ok(csrf_token, csrf_cookie) or environment not in {"production", "test"} or not name.strip() or price < 0:
        raise HTTPException(status_code=422, detail="invalid plan")
    with session_scope() as db:
        plan = db.get(Plan, plan_id) if plan_id else None
        duplicate = db.scalar(select(Plan).where(Plan.name == name.strip(), Plan.id != (plan_id or -1)))
        if duplicate:
            raise HTTPException(status_code=409, detail="plan name already exists")
        if plan is None:
            plan = Plan(name=name.strip(), environment=environment, price=price, duration_days=duration_days, duration_unit=duration_unit, duration_value=duration_value)
            db.add(plan)
        plan.name, plan.environment, plan.description = name.strip(), environment, description.strip()
        plan.features_json, plan.price, plan.duration_days, plan.duration_unit, plan.duration_value, plan.is_active = json.dumps([x.strip() for x in features.splitlines() if x.strip()], ensure_ascii=False), price, duration_days, duration_unit, duration_value, is_active == "1"
        _audit(db, session, "plan.saved", str(plan.id or name.strip()))
    return RedirectResponse("/admin/plans?tab=plans", status_code=303)


@app.post("/api/admin/discounts/save")
async def save_discount(
    discount_id: Annotated[int | None, Form()] = None,
    code: Annotated[str, Form()] = "",
    kind: Annotated[str, Form()] = "percent",
    percent: Annotated[int, Form()] = 0,
    amount: Annotated[int, Form()] = 0,
    starts_at: Annotated[str, Form()] = "",
    expires_at: Annotated[str, Form()] = "",
    max_uses: Annotated[int | None, Form()] = None,
    plan_ids: Annotated[str, Form()] = "",
    is_active: Annotated[str, Form()] = "1",
    csrf_token: Annotated[str, Form(min_length=1)] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie) or kind not in {"percent", "amount"} or not code.strip():
        raise HTTPException(status_code=422, detail="invalid discount")
    normalized_code = code.strip().upper()
    parsed_ids = [int(x.strip()) for x in plan_ids.split(",") if x.strip().isdigit()]
    parse_dt = lambda value: datetime.fromisoformat(value) if value else None
    with session_scope() as db:
        discount = db.get(DiscountCode, discount_id) if discount_id else None
        duplicate = db.scalar(select(DiscountCode).where(DiscountCode.code == normalized_code, DiscountCode.id != (discount_id or -1)))
        if duplicate:
            raise HTTPException(status_code=409, detail="discount code already exists")
        if discount is None:
            discount = DiscountCode(code=normalized_code)
            db.add(discount)
        discount.code, discount.kind, discount.percent, discount.amount = normalized_code, kind, max(0, percent), max(0, amount)
        discount.starts_at, discount.expires_at, discount.max_uses = parse_dt(starts_at), parse_dt(expires_at), max_uses
        discount.plan_ids_json, discount.is_active = json.dumps(parsed_ids), is_active == "1"
        _audit(db, session, "discount.saved", discount.code)
    return RedirectResponse("/admin/plans?tab=discounts", status_code=303)


@app.post("/api/admin/discounts/{discount_id}/deactivate")
async def deactivate_discount(
    discount_id: int,
    csrf_token: Annotated[str, Form(min_length=1)] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="csrf failed")
    with session_scope() as db:
        discount = db.get(DiscountCode, discount_id)
        if discount is None:
            raise HTTPException(status_code=404, detail="discount not found")
        discount.is_active = False
        _audit(db, session, "discount.deactivated", discount.code)
    return RedirectResponse("/admin/plans?tab=discounts", status_code=303)


@app.post("/api/admin/subscriptions/{subscription_id}/action")
async def subscription_action(
    subscription_id: int,
    action: Annotated[str, Form()],
    ends_at: Annotated[str, Form()] = "",
    reason: Annotated[str, Form()] = "",
    csrf_token: Annotated[str, Form(min_length=1)] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie) or action not in {"renew", "suspend", "activate", "adjust"} or not reason.strip():
        raise HTTPException(status_code=422, detail="action and reason are required")
    with session_scope() as db:
        subscription = db.get(Subscription, subscription_id)
        if not subscription:
            raise HTTPException(status_code=404, detail="subscription not found")
        old_status, old_end = subscription.status, subscription.ends_at
        if action == "suspend":
            subscription.status = "suspended"
        elif action == "activate":
            subscription.status = "active"
        else:
            if not ends_at:
                raise HTTPException(status_code=422, detail="end date is required")
            new_end = datetime.fromisoformat(ends_at)
            if action == "renew" and subscription.ends_at and new_end <= subscription.ends_at:
                new_end = subscription.ends_at + timedelta(days=30)
            subscription.ends_at, subscription.status = new_end, "active"
        db.add(SubscriptionHistory(subscription_id=subscription.id, action=action, old_status=old_status, new_status=subscription.status, old_ends_at=old_end, new_ends_at=subscription.ends_at, reason=reason.strip(), acted_by=int(session["owner_id"])))
        _audit(db, session, f"subscription.{action}", str(subscription_id), reason.strip())
    return RedirectResponse("/admin/subscriptions", status_code=303)


@app.post("/api/admin/orders/{order_id}/receipt")
async def upload_receipt(
    order_id: int,
    receipt_file: UploadFile = File(...),
    csrf_token: Annotated[str, Form(min_length=1)] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> dict:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    if not receipt_file.content_type or not (receipt_file.content_type.startswith("image/") or receipt_file.content_type == "application/pdf"):
        raise HTTPException(status_code=415, detail="receipt must be an image or PDF")
    with session_scope() as db:
        order = db.get(Order, order_id)
        if not order:
            raise HTTPException(status_code=404, detail="order not found")
        if session.get("role") != "superadmin":
            if not order.bot_id:
                raise HTTPException(status_code=403, detail="order access denied")
            _tenant_for(db, order.bot_id, session)
        existing = db.get(Receipt, order_id)
        if existing and existing.status in {"pending", "approved"}:
            return {"ok": True, "status": existing.status, "duplicate": True}
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == order.bot_id)) if order.bot_id else None
        environment = tenant.environment if tenant else "test"
        directory = RECEIPT_STORAGE_ROOT / environment / "receipts"
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"order_{order_id}{Path(receipt_file.filename or 'receipt').suffix.lower()[:10]}"
        target.write_bytes(await receipt_file.read())
        if existing:
            existing.storage_path = str(target)
            existing.original_name = receipt_file.filename or "receipt"
            existing.mime_type = receipt_file.content_type
            existing.status = "pending"
            existing.failure_reason = None
            existing.submitted_at = datetime.now(timezone.utc)
        else:
            db.add(Receipt(order_id=order_id, bot_id=order.bot_id or "", storage_path=str(target), original_name=receipt_file.filename or "receipt", mime_type=receipt_file.content_type, status="pending", bale_user_id=json.loads(order.snapshot_json or "{}").get("bale_user_id")))
        order.status = "receipt_pending"
        _audit(db, session, "receipt.submitted", str(order_id))
    return {"ok": True, "status": "pending", "duplicate": False}


@app.get("/private/media/{filename:path}")
async def private_media(filename: str, _: dict = Depends(require_superadmin)) -> FileResponse:
    """Serve retained admin media only to an authenticated superadmin."""
    candidate = (PRIVATE_MEDIA_DIR / filename).resolve()
    if PRIVATE_MEDIA_DIR.resolve() not in candidate.parents or not candidate.is_file():
        raise HTTPException(status_code=404, detail="media not found")
    return FileResponse(candidate)


@app.get("/private/receipts/{order_id}")
async def private_receipt(order_id: int, session: dict = Depends(require_superadmin)) -> FileResponse:
    with session_scope() as db:
        receipt = db.get(Receipt, order_id)
        if not receipt:
            raise HTTPException(status_code=404, detail="receipt not found")
        path = Path(receipt.storage_path).resolve()
        root = RECEIPT_STORAGE_ROOT.resolve()
        if root not in path.parents or not path.is_file():
            raise HTTPException(status_code=404, detail="receipt file not available")
        return FileResponse(path, media_type=receipt.mime_type, filename=receipt.original_name)


@app.get("/activate/{invite_token}", response_class=HTMLResponse)
async def activation_form(request: Request, invite_token: str) -> HTMLResponse:
    token_hash = hashlib.sha256(invite_token.encode()).hexdigest()
    with session_scope() as db:
        invite = db.scalar(select(SalesActivationInvite).where(SalesActivationInvite.token_hash == token_hash))
        order = db.get(Order, invite.order_id) if invite else None
        snapshot = json.loads(order.snapshot_json or "{}") if order else {}
        environment = str(snapshot.get("environment") or "test")
        return_url = _sales_bot_return_url(db, environment)
    expires_at = invite.expires_at.replace(tzinfo=timezone.utc) if invite and invite.expires_at and invite.expires_at.tzinfo is None else (invite.expires_at if invite else None)
    if not invite or invite.used_at or (expires_at and expires_at < datetime.now(timezone.utc)):
        return TEMPLATES.TemplateResponse(request=request, name="activation_result.html", context={"title": "لینک فعال‌سازی", "heading": "این لینک دیگر قابل استفاده نیست", "message": "لینک ثبت توکن منقضی شده یا قبلاً استفاده شده است. برای دریافت راهنمایی، به بات فروش برگردید.", "return_url": return_url, "return_label": "بازگشت به بات فروش"}, status_code=410)
    return TEMPLATES.TemplateResponse(request=request, name="activation.html", context={
        "title": "راه‌اندازی دستیار اختصاصی",
        "advisor_name": "",
        "advisor_phone": "",
        "return_url": return_url,
    })


@app.post("/activate/{invite_token}", response_class=HTMLResponse)
async def activate_bot(
    request: Request,
    invite_token: str,
    token: Annotated[str, Form(min_length=1, max_length=500)],
    advisor_name: Annotated[str, Form(min_length=1, max_length=200)] = "",
    advisor_phone: Annotated[str, Form()] = "",
) -> HTMLResponse:
    token_hash = hashlib.sha256(invite_token.encode()).hexdigest()
    return_url = "/"
    with session_scope() as db:
        invite = db.scalar(select(SalesActivationInvite).where(SalesActivationInvite.token_hash == token_hash))
        order = db.get(Order, invite.order_id) if invite else None
        snapshot = json.loads(order.snapshot_json or "{}") if order else {}
        return_url = _sales_bot_return_url(db, str(snapshot.get("environment") or "test"))
        expires_at = invite.expires_at.replace(tzinfo=timezone.utc) if invite and invite.expires_at and invite.expires_at.tzinfo is None else (invite.expires_at if invite else None)
        if not invite or invite.used_at or (expires_at and expires_at < datetime.now(timezone.utc)):
            return TEMPLATES.TemplateResponse(request=request, name="activation_result.html", context={"title": "لینک فعال‌سازی", "heading": "این لینک دیگر قابل استفاده نیست", "message": "لینک فعال‌سازی منقضی شده یا قبلاً استفاده شده است.", "return_url": return_url, "return_label": "بازگشت به بات فروش"}, status_code=410)
        subscription = db.scalar(select(Subscription).where(Subscription.order_id == invite.order_id))
        now = datetime.now(timezone.utc)
        subscription_end = subscription.ends_at if subscription else None
        if subscription_end and subscription_end.tzinfo is None:
            subscription_end = subscription_end.replace(tzinfo=timezone.utc)
        if (
            not order
            or order.status != "paid"
            or not subscription
            or subscription.status != "active"
            or not subscription_end
            or subscription_end <= now
        ):
            return TEMPLATES.TemplateResponse(request=request, name="activation_result.html", context={"title": "فعال‌سازی در دسترس نیست", "heading": "اشتراک فعال لازم است", "message": "این لینک فقط پس از تأیید پرداخت و فعال بودن اشتراک قابل استفاده است.", "return_url": return_url, "return_label": "بازگشت به بات فروش"}, status_code=409)
        expires_at = invite.expires_at.replace(tzinfo=timezone.utc) if invite and invite.expires_at and invite.expires_at.tzinfo is None else (invite.expires_at if invite else None)
        if not invite or invite.used_at or (expires_at and expires_at < datetime.now(timezone.utc)):
            return TEMPLATES.TemplateResponse(request=request, name="activation_result.html", context={"title": "لینک فعال‌سازی", "heading": "این لینک دیگر قابل استفاده نیست", "message": "لینک ثبت توکن منقضی شده یا قبلاً استفاده شده است. برای دریافت راهنمایی، به بات فروش برگردید.", "return_url": return_url, "return_label": "بازگشت به بات فروش"}, status_code=410)
    verification = await verify_token(token.strip())
    if not verification.ok:
        return TEMPLATES.TemplateResponse(request=request, name="activation_result.html", context={"title": "بررسی توکن", "heading": "توکن تأیید نشد", "message": "توکن معتبر نیست یا سرویس بله پاسخ نداد؛ اطلاعات قبلی تغییر نکرد. توکن را از BotFather بله کپی و دوباره امتحان کن.", "return_url": return_url, "return_label": "بازگشت به بات فروش"}, status_code=422)
    try:
        encrypted = encrypt_token(token.strip())
    except RuntimeError:
        return TEMPLATES.TemplateResponse(request=request, name="activation_result.html", context={"title": "تنظیمات امنیتی", "heading": "ثبت امن توکن آماده نیست", "message": "کلید رمزگذاری محیط اجرا تنظیم نشده است؛ توکن فعلی تغییر نکرد.", "return_url": "/", "return_label": "بازگشت"}, status_code=503)
    bot_to_start = ""
    detected_username = verification.username or verification.bale_bot_id
    with session_scope() as db:
        invite = db.scalar(select(SalesActivationInvite).where(SalesActivationInvite.token_hash == token_hash))
        expires_at = invite.expires_at.replace(tzinfo=timezone.utc) if invite and invite.expires_at and invite.expires_at.tzinfo is None else (invite.expires_at if invite else None)
        if not invite or invite.used_at or (expires_at and expires_at < datetime.now(timezone.utc)):
            return TEMPLATES.TemplateResponse(request=request, name="activation_result.html", context={"title": "لینک فعال‌سازی", "heading": "این لینک دیگر قابل استفاده نیست", "message": "لینک ثبت توکن منقضی شده یا قبلاً استفاده شده است. برای دریافت راهنمایی، به بات فروش برگردید.", "return_url": "/", "return_label": "بازگشت"}, status_code=410)
        order = db.get(Order, invite.order_id)
        snapshot = json.loads(order.snapshot_json or "{}") if order else {}
        return_url = _sales_bot_return_url(db, str(snapshot.get("environment") or "test"))
        advisor_name = advisor_name.strip() or str(snapshot.get("name") or "بات اختصاصی مشاور")
        try:
            advisor_phone = _normalize_advisor_phone(advisor_phone.strip() or str(snapshot.get("phone") or ""))
        except HTTPException:
            return TEMPLATES.TemplateResponse(request=request, name="activation_result.html", context={"title": "اطلاعات مشاور", "heading": "شماره تماس معتبر نیست", "message": "شماره تماس باید معتبر باشد؛ اطلاعات قبلی تغییری نکرد.", "return_url": return_url, "return_label": "بازگشت به بات فروش"}, status_code=422)
        existing_identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.bale_bot_id == verification.bale_bot_id))
        if existing_identity or db.scalar(select(ReporterBot.id).where(ReporterBot.bale_bot_id == verification.bale_bot_id)):
            raise HTTPException(status_code=409, detail="this Bale bot is already registered")
        bot_id = f"consultant_{invite.order_id}"
        tenant = Tenant(bot_id=bot_id, display_name=advisor_name, bot_type="advisor", environment=snapshot.get("environment", "test"), execution_mode="central", status="connection_verified", token_ciphertext=encrypted, config_json=json.dumps({"bot_type": "advisor", "environment": snapshot.get("environment", "test"), "execution_mode": "central", "advisor_name": advisor_name, "advisor_phone": advisor_phone}, ensure_ascii=False))
        db.add(tenant)
        db.flush()
        _record_verification_success(db, tenant, verification)
        invite.bot_id = tenant.bot_id
        invite.used_at = datetime.now(timezone.utc)
        subscription = db.scalar(select(Subscription).where(Subscription.order_id == invite.order_id))
        if subscription:
            subscription.bot_id = tenant.bot_id
        bot_to_start = tenant.bot_id
        _audit(db, {"owner_id": None}, "sales.activation.completed", tenant.bot_id)
    if bot_to_start:
        create_command(bot_to_start, "start")
    return TEMPLATES.TemplateResponse(request=request, name="activation_result.html", context={
        "title": "ثبت موفق توکن",
        "heading": "توکن با موفقیت ثبت شد ✅",
        "message": f"هویت بات {detected_username} تأیید شد. راه‌اندازی بات شروع شد؛ بعد از برقراری اتصال موفق، پیام فعال‌شدن و لینک بات برایت ارسال می‌شود.",
        "success": True,
        "bot_link": f"https://ble.ir/{str(verification.username).strip().lstrip('@')}" if verification.username else "",
        "return_url": return_url,
        "return_label": "بازگشت به بات فروش",
    })


@app.post("/api/admin/receipts/review")
async def review_receipt(
    order_id: Annotated[int, Form()],
    decision: Annotated[str, Form()],
    reason: Annotated[str, Form()] = "",
    csrf_token: Annotated[str, Form(min_length=1)] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    if decision == "reject" and not reason.strip():
        raise HTTPException(status_code=422, detail="دلیل رد رسید را وارد کنید")
    if decision not in {"approve", "reject"}:
        raise HTTPException(status_code=422, detail="invalid decision")
    invite_link = ""
    message = ""
    token_message = "برای راه‌اندازی دستیار اختصاصی، توکن را فقط در لینک امن زیر ثبت کن."
    with session_scope() as db:
        receipt = db.get(Receipt, order_id)
        order = db.get(Order, order_id)
        if not receipt or not order:
            raise HTTPException(status_code=404, detail="order or receipt not found")
        if receipt.status != "pending":
            return RedirectResponse("/admin/orders/receipts?status=" + receipt.status, status_code=303)
        receipt_path = Path(receipt.storage_path).resolve() if receipt.storage_path else Path("__missing__")
        if decision == "approve" and (not receipt_path.is_file() or receipt_path.stat().st_size == 0 or not (receipt.mime_type or "").startswith(("image/", "application/pdf"))):
            receipt.status = "failed"
            receipt.failure_reason = "فایل رسید معتبر یا قابل دسترسی نیست"
            order.status = "receipt_failed"
            _audit(db, session, "receipt.approve_blocked", str(order_id), receipt.failure_reason)
            return RedirectResponse(f"/admin/orders/receipts/{order_id}", status_code=303)
        now = datetime.now(timezone.utc)
        receipt.reviewed_at = now
        receipt.reviewed_by = int(session["owner_id"])
        receipt.status = "approved" if decision == "approve" else "rejected"
        receipt.failure_reason = None if decision == "approve" else (reason.strip() or "رسید رد شد")
        order.status = "paid" if decision == "approve" else "receipt_rejected"
        if decision == "approve":
            snapshot = json.loads(order.snapshot_json or "{}")
            days = int(snapshot.get("duration_days", 0) or 0)
            existing = db.scalar(select(Subscription).where(Subscription.order_id == order.id))
            target_bot_id = str(snapshot.get("target_bot_id") or order.bot_id or "")
            if existing is None and snapshot.get("renew"):
                existing = db.scalar(select(Subscription).join(Order, Subscription.order_id == Order.id).where(Subscription.bot_id == target_bot_id, Order.snapshot_json.like(f'%%"bale_user_id": "{snapshot.get("bale_user_id", "")}"%%')).order_by(Subscription.ends_at.desc()))
            if existing is None:
                start = now
                db.add(Subscription(bot_id=target_bot_id, order_id=order.id, plan_id=order.plan_id, status="active", starts_at=start, ends_at=start + timedelta(days=max(days, 1))))
            elif existing.order_id == order.id:
                existing.status = "active"
            else:
                old_end = existing.ends_at.replace(tzinfo=timezone.utc) if existing.ends_at and existing.ends_at.tzinfo is None else existing.ends_at
                start = old_end if old_end and old_end > now else now
                old_status, old_end_value = existing.status, existing.ends_at
                existing.status, existing.starts_at, existing.ends_at, existing.plan_id = "active", existing.starts_at or start, start + timedelta(days=max(days, 1)), order.plan_id
                db.add(SubscriptionHistory(subscription_id=existing.id, action="renew", old_status=old_status, new_status="active", old_ends_at=old_end_value, new_ends_at=existing.ends_at, reason="تمدید از سفارش فروش", acted_by=int(session["owner_id"])))
            if order.discount_code:
                discount = db.scalar(select(DiscountCode).where(DiscountCode.code == order.discount_code))
                if discount and (discount.max_uses is None or discount.used_count < discount.max_uses):
                    discount.used_count += 1
            if not snapshot.get("renew"):
                raw_invite = secrets.token_urlsafe(32)
                db.add(SalesActivationInvite(order_id=order.id, token_hash=hashlib.sha256(raw_invite.encode()).hexdigest(), expires_at=now + timedelta(hours=24)))
                invite_link = f"{APP_BASE_URL.rstrip('/')}/activate/{raw_invite}"
            tenant = db.scalar(select(Tenant).where(Tenant.bot_id == order.bot_id)) if order.bot_id else None
            environment = tenant.environment if tenant else "test"
            message = _sales_text(db, environment, "payment_approved", {"order_id": order_id})
            token_message = _sales_text(db, environment, "token_pending", {})
            _audit(db, session, "receipt.approved", str(order_id))
        else:
            tenant = db.scalar(select(Tenant).where(Tenant.bot_id == order.bot_id)) if order.bot_id else None
            environment = tenant.environment if tenant else "test"
            message = _sales_text(db, environment, "payment_rejected", {"order_id": order_id, "reason": receipt.failure_reason or "رسید رد شد"})
            _audit(db, session, "receipt.rejected", str(order_id), receipt.failure_reason or "")
    if decision == "approve" and invite_link:
        message += f"\n\n{token_message}\n🔐 لینک امن ثبت توکن:\n{invite_link}\n\nتوکن را در چت بله ارسال نکن؛ فقط در همین صفحه واردش کن."
    await _notify_order_user(order_id, message)
    return RedirectResponse("/admin/orders/receipts?status=" + ("approved" if decision == "approve" else "rejected"), status_code=303)


@app.post("/api/admin/sales-settings")
async def save_sales_settings(
    environment: Annotated[str, Form()],
    welcome_text: Annotated[str, Form()] = "",
    demo_text: Annotated[str, Form()] = "",
    faq_text: Annotated[str, Form()] = "",
    support_text: Annotated[str, Form()] = "",
    card_number: Annotated[str, Form()] = "",
    card_owner: Annotated[str, Form()] = "",
    bank_name: Annotated[str, Form()] = "",
    csrf_token: Annotated[str, Form(min_length=1)] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if environment not in {"production", "test"} or not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid request")
    with session_scope() as db:
        setting = db.get(SalesSetting, environment)
        if setting is None:
            setting = SalesSetting(environment=environment)
            db.add(setting)
        setting.welcome_text, setting.demo_text, setting.faq_text = welcome_text, demo_text, faq_text
        setting.support_text, setting.card_number, setting.card_owner, setting.bank_name = support_text, card_number, card_owner, bank_name
        _audit(db, session, "sales_settings.updated", environment)
    return RedirectResponse("/admin/sales-settings", status_code=303)


@app.post("/api/admin/support/{ticket_id}/reply")
async def reply_support_ticket(ticket_id: int, response_text: Annotated[str, Form(min_length=1, max_length=4000)], csrf_token: Annotated[str, Form(min_length=1)] = "", csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None, session: dict = Depends(require_superadmin)) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        ticket = db.get(SupportTicket, ticket_id)
        if not ticket:
            raise HTTPException(status_code=404, detail="ticket not found")
        ticket.response, ticket.status = response_text.strip(), "answered"
        _audit(db, session, "support.replied", str(ticket_id))
    await _notify_ticket_user(ticket_id, response_text.strip())
    return RedirectResponse("/admin/support", status_code=303)


@app.get("/admin/sales", response_class=HTMLResponse)
async def admin_sales_center(request: Request, environment: str = "test", session: dict = Depends(require_superadmin)) -> HTMLResponse:
    environment = _environment(request)
    with session_scope() as db:
        _ensure_sales_content(db, environment)
        sales_ids = [x.bot_id for x in db.scalars(select(Tenant).where(Tenant.bot_type == "sales", Tenant.environment == environment)).all()]
        bot_filter = Order.bot_id.in_(sales_ids) if sales_ids else Order.id < 0
        receipt_filter = Receipt.bot_id.in_(sales_ids) if sales_ids else Receipt.order_id < 0
        subscription_filter = Subscription.bot_id.in_(sales_ids) if sales_ids else Subscription.id < 0
        sales_stats = {
            "starts": db.scalar(select(func.count()).select_from(Event).where(Event.bot_id.in_(sales_ids), Event.event_type.in_(("start", "message.start")))) if sales_ids else 0,
            "unique_users": db.scalar(select(func.count(func.distinct(BotUser.bale_user_id))).where(BotUser.bot_id.in_(sales_ids))) if sales_ids else 0,
            "interactions": db.scalar(select(func.count()).select_from(Event).where(Event.bot_id.in_(sales_ids))) if sales_ids else 0,
            "pending_orders": db.scalar(select(func.count()).select_from(Order).where(bot_filter, Order.status.in_(("pending", "receipt_pending")))) or 0,
            "pending_receipts": db.scalar(select(func.count()).select_from(Receipt).where(receipt_filter, Receipt.status == "pending")) or 0,
            "paid": db.scalar(select(func.count()).select_from(Order).where(bot_filter, Order.status == "paid")) or 0,
            "revenue": db.scalar(select(func.coalesce(func.sum(Order.final_amount), 0)).where(bot_filter, Order.status.in_(("paid", "active", "completed")))) or 0,
            "subscriptions": db.scalar(select(func.count()).select_from(Subscription).where(subscription_filter, Subscription.status == "active")) or 0,
            "discounts": db.scalar(select(func.coalesce(func.sum(DiscountCode.used_count), 0))) or 0,
            "ready": db.scalar(select(func.count()).select_from(Tenant).where(Tenant.bot_type == "advisor", Tenant.environment == environment, Tenant.status.in_(("connection_verified", "running")))) or 0,
            "errors": db.scalar(select(func.count()).select_from(Tenant).where(Tenant.bot_type == "advisor", Tenant.environment == environment, Tenant.status == "error")) or 0,
        }
        buttons = db.scalars(select(SalesMenuButton).where(SalesMenuButton.environment == environment).order_by(SalesMenuButton.deleted_at, SalesMenuButton.position)).all()
        messages = db.scalars(select(SalesMessage).where(SalesMessage.environment == environment).order_by(SalesMessage.message_key)).all()
        revisions = db.scalars(select(SalesMessageRevision).where(SalesMessageRevision.environment == environment).order_by(SalesMessageRevision.created_at.desc()).limit(30)).all()
    csrf = _admin_csrf(request)
    result = _user_template(request, session, "بات فروش", template="sales_center.html", environment=environment, buttons=buttons, messages=messages, revisions=revisions, sales_stats=sales_stats, csrf_token=csrf, allowed_targets=["text", "media", "link", "submenu", "plans", "buy", "status", "renew", "demo", "support"])
    if not request.cookies.get(CSRF_COOKIE):
        result.set_cookie(CSRF_COOKIE, csrf, httponly=False, samesite="lax", secure=APP_BASE_URL.startswith("https://"), max_age=SESSION_TTL_SECONDS)
    return result


@app.post("/api/admin/sales/menu/save")
async def save_sales_menu(
    environment: Annotated[str, Form()], button_id: Annotated[int | None, Form()] = None,
    button_key: Annotated[str, Form()] = "", title: Annotated[str, Form()] = "", emoji: Annotated[str, Form()] = "",
    row: Annotated[int, Form()] = 1, position: Annotated[int, Form()] = 1, target: Annotated[str, Form()] = "text",
    target_value: Annotated[str, Form()] = "", is_active: Annotated[str, Form()] = "1",
    csrf_token: Annotated[str, Form(min_length=1)] = "", csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if environment not in {"production", "test"} or not _csrf_ok(csrf_token, csrf_cookie) or not re.fullmatch(r"[a-zA-Z0-9_-]{2,100}", button_key.strip()) or not title.strip() or target not in {"text", "media", "link", "submenu", "plans", "buy", "status", "renew", "demo", "support"}:
        raise HTTPException(status_code=422, detail="invalid sales menu")
    with session_scope() as db:
        item = db.get(SalesMenuButton, button_id) if button_id else None
        duplicate = db.scalar(select(SalesMenuButton).where(SalesMenuButton.environment == environment, SalesMenuButton.button_key == button_key.strip(), SalesMenuButton.id != (button_id or -1), SalesMenuButton.deleted_at.is_(None)))
        if duplicate:
            raise HTTPException(status_code=409, detail="button key already exists")
        if item is None:
            item = SalesMenuButton(environment=environment, button_key=button_key.strip())
            db.add(item)
        item.environment, item.title, item.emoji = environment, title.strip(), emoji.strip()
        item.row, item.position, item.target, item.target_value = max(1, row), max(1, position), target, target_value.strip()
        item.is_active, item.deleted_at, item.is_published = is_active == "1", None, False
        _audit(db, session, "sales.menu.saved", item.button_key, environment)
    return RedirectResponse(f"/admin/sales?environment={environment}", status_code=303)


@app.post("/api/admin/sales/menu/publish")
async def publish_sales_menu(environment: Annotated[str, Form()], csrf_token: Annotated[str, Form(min_length=1)] = "", csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None, session: dict = Depends(require_superadmin)) -> RedirectResponse:
    if environment not in {"production", "test"} or not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid request")
    with session_scope() as db:
        rows = db.scalars(select(SalesMenuButton).where(SalesMenuButton.environment == environment, SalesMenuButton.deleted_at.is_(None))).all()
        for row in rows:
            row.is_published = row.is_active
        version = (db.scalar(select(func.max(SalesMenuRevision.version)).where(SalesMenuRevision.environment == environment)) or 0) + 1
        snapshot = [{"button_key": x.button_key, "title": x.title, "emoji": x.emoji, "row": x.row, "position": x.position, "target": x.target, "target_value": x.target_value, "is_active": x.is_active} for x in rows]
        db.add(SalesMenuRevision(environment=environment, version=version, snapshot_json=json.dumps(snapshot, ensure_ascii=False), created_by=int(session["owner_id"])))
        _audit(db, session, "sales.menu.published", environment)
    return RedirectResponse(f"/admin/sales?environment={environment}", status_code=303)


@app.post("/api/admin/sales/menu/restore")
async def restore_sales_menu(environment: Annotated[str, Form()], csrf_token: Annotated[str, Form(min_length=1)] = "", csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None, session: dict = Depends(require_superadmin)) -> RedirectResponse:
    if environment not in {"production", "test"} or not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid request")
    with session_scope() as db:
        revisions = db.scalars(select(SalesMenuRevision).where(SalesMenuRevision.environment == environment).order_by(SalesMenuRevision.version.desc()).limit(2)).all()
        if len(revisions) < 2:
            raise HTTPException(status_code=409, detail="no previous menu version")
        snapshot = json.loads(revisions[1].snapshot_json or "[]")
        existing = {x.button_key: x for x in db.scalars(select(SalesMenuButton).where(SalesMenuButton.environment == environment)).all()}
        for item in snapshot:
            row = existing.get(item["button_key"])
            if row is None:
                row = SalesMenuButton(environment=environment, button_key=item["button_key"])
                db.add(row)
            row.title, row.emoji, row.row, row.position, row.target, row.target_value = item["title"], item.get("emoji", ""), item["row"], item["position"], item["target"], item.get("target_value", "")
            row.is_active, row.is_published, row.deleted_at = item.get("is_active", True), True, None
        _audit(db, session, "sales.menu.restored", environment)
    return RedirectResponse(f"/admin/sales?environment={environment}", status_code=303)


@app.post("/api/admin/sales/menu/delete")
async def delete_sales_menu(button_id: Annotated[int, Form()], environment: Annotated[str, Form()], csrf_token: Annotated[str, Form(min_length=1)] = "", csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None, session: dict = Depends(require_superadmin)) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        item = db.get(SalesMenuButton, button_id)
        if item and item.environment == environment:
            item.is_active, item.deleted_at = False, datetime.now(timezone.utc)
            _audit(db, session, "sales.menu.deleted", item.button_key, environment)
    return RedirectResponse(f"/admin/sales?environment={environment}", status_code=303)


@app.post("/api/admin/sales/messages/save")
async def save_sales_message(
    environment: Annotated[str, Form()], message_id: Annotated[int | None, Form()] = None, message_key: Annotated[str, Form()] = "", title: Annotated[str, Form()] = "", draft_text: Annotated[str, Form()] = "", action: Annotated[str, Form()] = "draft", csrf_token: Annotated[str, Form(min_length=1)] = "", csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None, session: dict = Depends(require_superadmin)
) -> RedirectResponse:
    if environment not in {"production", "test"} or action not in {"draft", "publish", "restore"} or not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid request")
    with session_scope() as db:
        row = db.get(SalesMessage, message_id) if message_id else db.scalar(select(SalesMessage).where(SalesMessage.environment == environment, SalesMessage.message_key == message_key.strip()))
        if row is None:
            raise HTTPException(status_code=404, detail="message not found")
        allowed = set(json.loads(row.allowed_variables_json or "[]"))
        placeholders = {name for _, name, _, _ in __import__("string").Formatter().parse(draft_text) if name}
        if placeholders - allowed:
            raise HTTPException(status_code=422, detail="message contains an unsupported variable")
        if action == "restore":
            previous = db.scalar(select(SalesMessageRevision).where(SalesMessageRevision.message_id == row.id, SalesMessageRevision.status == "published").order_by(SalesMessageRevision.version.desc()).offset(1).limit(1))
            if previous:
                row.draft_text = previous.text
        else:
            row.draft_text = draft_text
            if action == "publish":
                row.published_text = draft_text
                row.published_at = datetime.now(timezone.utc)
                row.published_by = int(session["owner_id"])
                version = (db.scalar(select(func.max(SalesMessageRevision.version)).where(SalesMessageRevision.message_id == row.id)) or 0) + 1
                db.add(SalesMessageRevision(message_id=row.id, environment=environment, message_key=row.message_key, text=draft_text, version=version, status="published", created_by=int(session["owner_id"])))
        _audit(db, session, f"sales.message.{action}", row.message_key, environment)
    return RedirectResponse(f"/admin/sales?environment={environment}", status_code=303)


@app.post("/api/tenants")
async def create_tenant(request: Request, payload: TenantRequest, _: dict = Depends(require_superadmin)) -> dict:
    if not _csrf_ok(payload.csrf_token, request.cookies.get(CSRF_COOKIE)):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    verification = await verify_token(payload.token.strip())
    if not verification.ok:
        raise HTTPException(status_code=422, detail=verification.message)
    try:
        encrypted = encrypt_token(payload.token.strip())
    except RuntimeError:
        raise HTTPException(status_code=503, detail="token encryption is not configured")
    with session_scope() as db:
        if db.scalar(select(Tenant).where(Tenant.bot_id == payload.bot_id)):
            raise HTTPException(status_code=409, detail="bot_id already exists")
        identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.bale_bot_id == verification.bale_bot_id))
        if identity or db.scalar(select(ReporterBot.id).where(ReporterBot.bale_bot_id == verification.bale_bot_id)):
            raise HTTPException(status_code=409, detail="this Bale bot is already registered")
        tenant = Tenant(bot_id=payload.bot_id, display_name=payload.display_name, token_ciphertext=encrypted, owner_id=payload.owner_id, status="pending_token")
        db.add(tenant)
        db.flush()
        _record_verification_success(db, tenant, verification)
    return {"ok": True, "bot_id": payload.bot_id, "status": "connection_verified", "token_saved": True}


# ---------------------------------------------------------------------------
# Per-bot property source and cache administration.
# ---------------------------------------------------------------------------

_legacy_bot_view = _bot_view


def _bot_view(tenant: Tenant, identity: BaleBotIdentity | None = None) -> dict:
    value = _legacy_bot_view(tenant, identity)
    source = _tenant_source(tenant)
    value.update({
        "source_id": source.get("source_id", "—"),
        "source_version": source.get("source_version", "—"),
        "source_ttl_seconds": source.get("search_ttl_seconds", 60),
    })
    return value


def _source_form(source_id: str, api_base_url: str, site_base: str, share_api: str, search_ttl: str, code_ttl: str, image_ttl: str, empty_ttl: str) -> dict:
    return normalize_source_config({
        "source_id": source_id,
        "api_base_url": api_base_url,
        "site_base": site_base,
        "share_api": share_api,
        "search_ttl_seconds": search_ttl,
        "code_ttl_seconds": code_ttl,
        "image_ttl_seconds": image_ttl,
        "empty_ttl_seconds": empty_ttl,
    })


@app.post("/api/admin/bots/{bot_id}/source/test")
async def admin_test_bot_source(
    bot_id: str,
    source_id: Annotated[str, Form(min_length=1, max_length=120)],
    api_base_url: Annotated[str, Form(min_length=1, max_length=500)],
    site_base: Annotated[str, Form(min_length=1, max_length=500)],
    share_api: Annotated[str, Form(min_length=1, max_length=500)],
    search_ttl: Annotated[str, Form()] = "60",
    code_ttl: Annotated[str, Form()] = "60",
    image_ttl: Annotated[str, Form()] = "300",
    empty_ttl: Annotated[str, Form()] = "10",
    csrf_token: Annotated[str, Form(min_length=1)] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    _: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
        if tenant is None:
            raise HTTPException(status_code=404, detail="bot not found")
    candidate = _source_form(source_id, api_base_url, site_base, share_api, search_ttl, code_ttl, image_ttl, empty_ttl)
    ok, _message = _source_probe(candidate)
    return RedirectResponse(f"/admin/bots/{quote(bot_id, safe='')}?source_test={'ok' if ok else 'failed'}", status_code=303)


@app.post("/api/admin/bots/{bot_id}/source")
async def admin_update_bot_source(
    bot_id: str,
    source_id: Annotated[str, Form(min_length=1, max_length=120)],
    api_base_url: Annotated[str, Form(min_length=1, max_length=500)],
    site_base: Annotated[str, Form(min_length=1, max_length=500)],
    share_api: Annotated[str, Form(min_length=1, max_length=500)],
    search_ttl: Annotated[str, Form()] = "60",
    code_ttl: Annotated[str, Form()] = "60",
    image_ttl: Annotated[str, Form()] = "300",
    empty_ttl: Annotated[str, Form()] = "10",
    csrf_token: Annotated[str, Form(min_length=1)] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    session: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    candidate = _source_form(source_id, api_base_url, site_base, share_api, search_ttl, code_ttl, image_ttl, empty_ttl)
    ok, _message = _source_probe(candidate)
    base = f"/admin/bots/{quote(bot_id, safe='')}"
    if not ok:
        return RedirectResponse(f"{base}?source_test=failed", status_code=303)
    candidate["source_version"] = _source_version(candidate)
    try:
        path = source_config_path(bot_id)
        write_source_config(path, candidate)
    except OSError:
        return RedirectResponse(f"{base}?source_test=failed", status_code=303)
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
        if tenant is None:
            raise HTTPException(status_code=404, detail="bot not found")
        config = _tenant_config(tenant)
        config["property_source"] = candidate
        config["source_last_successful_at"] = datetime.now(timezone.utc).isoformat()
        _save_tenant_config(tenant, config)
        db.add(AdminAudit(owner_id=int(session["owner_id"]), action="bot.source.updated", target=bot_id, detail=f"source={candidate['source_id']} version={candidate['source_version']}"))
    return RedirectResponse(f"{base}?source_test=ok", status_code=303)


@app.get("/api/admin/bots/{bot_id}/cache")
async def admin_bot_cache(bot_id: str, _: dict = Depends(require_superadmin)) -> dict:
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
        if tenant is None:
            raise HTTPException(status_code=404, detail="bot not found")
        return {"bot_id": bot_id, **_cache_view(db, tenant)}


@app.post("/api/admin/bots/{bot_id}/cache/{scope}")
async def admin_clear_bot_cache(
    bot_id: str,
    scope: str,
    csrf_token: Annotated[str, Form(min_length=1)] = "",
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    _: dict = Depends(require_superadmin),
) -> RedirectResponse:
    if not _csrf_ok(csrf_token, csrf_cookie):
        raise HTTPException(status_code=403, detail="invalid csrf token")
    if scope not in {"results", "images", "all"}:
        raise HTTPException(status_code=404, detail="unknown cache scope")
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
        if tenant is None:
            raise HTTPException(status_code=404, detail="bot not found")
    if scope in {"results", "all"}:
        clear_property_cache(bot_id)
    if scope in {"images", "all"}:
        bot_dir = source_config_path(bot_id).parent
        for target in (bot_dir / "property_image_cache.json",):
            try:
                if target.exists():
                    target.unlink()
            except OSError:
                pass
        image_cache_dir = bot_dir / "downloaded_images" / ".cache"
        if image_cache_dir.exists():
            for target in (*image_cache_dir.glob("*.jpg"), *image_cache_dir.glob("*.part")):
                try:
                    target.unlink()
                except OSError:
                    pass
    _write_cache_control(bot_id, scope)
    return RedirectResponse(f"/admin/bots/{quote(bot_id, safe='')}?cache_cleared={scope}", status_code=303)


# Isolated catalog endpoints reuse this application's authorization helpers.
from .catalog_routes import register_catalog_routes
import sys as _catalog_sys
register_catalog_routes(app, _catalog_sys.modules[__name__])

from .golden_routes import register_golden_routes
register_golden_routes(app, _catalog_sys.modules[__name__])

# Independent price-distribution analysis for owners (read-only, management only).
from .price_analysis_routes import register_price_analysis_routes
register_price_analysis_routes(app, _catalog_sys.modules[__name__])

from .analytics_routes import register_analytics_routes
register_analytics_routes(app, _catalog_sys.modules[__name__])

# Phase 5 public publishing is registered separately so its destination and
# delivery models remain isolated from the private reporter routes.
from .publishing_routes import register_publishing_routes
register_publishing_routes(app, _catalog_sys.modules[__name__])

from .panel_link_routes import register_panel_link_routes
register_panel_link_routes(app, _catalog_sys.modules[__name__])

from .management_routes import register_management_routes
register_management_routes(app, _catalog_sys.modules[__name__])

from .miniapp_routes import register_miniapp_routes
register_miniapp_routes(app, _catalog_sys.modules[__name__])

from .platform_miniapp_routes import register_platform_miniapp_routes
register_platform_miniapp_routes(app, _catalog_sys.modules[__name__])

from .share_routes import register_share_routes
register_share_routes(app, _catalog_sys.modules[__name__])

from .property_api_routes import register_property_api_routes
register_property_api_routes(app)

from .org_core_routes import router as org_core_router
app.include_router(org_core_router)
from .dot_console import router as dot_console_router
app.include_router(dot_console_router)
from .org_hierarchy_routes import router as org_hierarchy_router
app.include_router(org_hierarchy_router)
from .dot_operations import router as dot_operations_router
app.include_router(dot_operations_router)
from .dot_operations_bridge import router as dot_operations_bridge_router
app.include_router(dot_operations_bridge_router)
from . import org_executive_routes
app.include_router(org_executive_routes.router)
app.include_router(org_executive_routes.owner_router(_catalog_sys.modules[__name__]))

# Phase D: Divar collector admin panel (isolated collector store; superadmin only).
from .divar_admin_routes import register_divar_admin_routes
register_divar_admin_routes(app, _catalog_sys.modules[__name__])

from ai_chat.web.ai_chat_management import register_ai_chat_management
register_ai_chat_management(app, _catalog_sys.modules[__name__])

from . import central_customer_routes
from .dot_staging_routes import router as dot_staging_router
from .org_tool_gateway import router as org_tool_gateway_router
app.include_router(central_customer_routes.public)
app.include_router(central_customer_routes.internal)
app.include_router(central_customer_routes.owner_router(_catalog_sys.modules[__name__]))
app.include_router(dot_staging_router)
app.include_router(org_tool_gateway_router)
from .customer_relations_portal_routes import router as customer_relations_portal_router
app.include_router(customer_relations_portal_router)
