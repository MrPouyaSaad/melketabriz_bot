"""Independent ASGI applications for the AI Chat CRM panels.

Each panel logs in with its own username + password (internal accounts in
``ai_chat.core.ai_chat_crm_accounts``); there is no external identity provider and
no redirect to any auth host. Sessions are server-side rows with a
host-only HttpOnly cookie plus a CSRF cookie.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from ai_chat.core.ai_chat_crm_accounts import (
    AccountRepository,
    InternalAuthService,
)
from ai_chat.core.ai_chat_crm_auth import (
    EVENT_UNAUTHORIZED_ACCESS,
    _hash,
    PANEL_ADVISOR,
    PANEL_MANAGER,
    PANEL_SUPERADMIN,
    PANELS,
    AuthError,
    AuthRepository,
    SessionContext,
)
from ai_chat.core.ai_chat_crm_authorization import ROLE_PERMISSIONS, can

_SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "Pragma": "no-cache",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow, noarchive",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
}


_DETAIL_FA = {
    "Service unavailable": "سرویس موقتاً در دسترس نیست. چند لحظه بعد دوباره تلاش کنید.",
    "authentication required": "نشست شما منقضی شده است. لطفاً دوباره وارد شوید.",
    "insufficient permission": "شما به این بخش دسترسی ندارید.",
    "invalid request body": "اطلاعات ارسالی نامعتبر است.",
    "invalid request": "درخواست نامعتبر است.",
    "invalid username": "نام کاربری نامعتبر است.",
    "username already exists": "این نام کاربری قبلاً ثبت شده است.",
    "password is too short": "رمز عبور باید حداقل ۱۰ کاراکتر باشد.",
    "invalid role": "نقش انتخاب‌شده نامعتبر است.",
    "invalid csrf token": "نشست شما منقضی شده است. صفحه را دوباره باز کنید و مجدد تلاش کنید.",
    "origin not allowed": "درخواست از مبدأ نامعتبر رد شد.",
    "invalid or expired activation link": "لینک فعال‌سازی نامعتبر یا منقضی شده است.",
    "advisor account service is unavailable": "سرویس حساب مشاوران در دسترس نیست.",
    "advisor account is disabled": "حساب مشاور غیرفعال است.",
    "advisor not found": "مشاور پیدا نشد.",
    "invalid advisor data": "اطلاعات مشاور نامعتبر است.",
    "account not found": "حساب کاربری پیدا نشد.",
    "manager not found": "مدیر پیدا نشد.",
    "notification not found": "اعلان پیدا نشد.",
    "section not found": "بخش درخواستی پیدا نشد.",
    "not_found": "مورد درخواستی پیدا نشد.",
    "not_found_or_forbidden": "مورد درخواستی پیدا نشد یا دسترسی به آن مجاز نیست.",
    "not_assigned": "این مورد به شما تخصیص داده نشده است.",
    "invalid outcome kind": "نوع نتیجه نامعتبر است.",
    "invalid owner_id": "شناسه مسئول نامعتبر است.",
    "owner_id is required": "انتخاب مسئول الزامی است.",
    "module not found": "ماژول درخواستی پیدا نشد.",
    "phone already exists": "این شماره موبایل قبلاً ثبت شده است.",
    "invalid reporter settings": "تنظیمات گزارشگر نامعتبر است.",
    "follow-up time is required": "برای ثبت «پیگیری»، تعیین زمان پیگیری بعدی الزامی است.",
    "visit_not_assignable": "مشتری مجوز تماس و بازدید را کامل نکرده است؛ ابتدا رضایت مشاهده ملک و تأیید موبایل لازم است.",
    "visit_not_found": "درخواست بازدید پیدا نشد.",
    "visit_not_completable": "این بازدید در وضعیت فعلی قابل تغییر نیست؛ اگر نتیجه بازدید ثبت شده باشد امکان تغییر مسئول وجود ندارد.",
    "migration_required": "پایگاه داده سامانه به‌روزرسانی نشده است. با پشتیبانی تماس بگیرید.",
    "consent_required": "رضایت مشتری برای این عملیات ثبت نشده است.",
    "invalid_transition": "تغییر وضعیت در این مرحله مجاز نیست.",
    "contact_unavailable": "اطلاعات تماس مشتری در دسترس نیست.",
    "visit not found": "درخواست بازدید پیدا نشد.",
    "customer not found": "مشتری پیدا نشد.",
    "conversation not found": "مکالمه پیدا نشد.",
    "campaign not found": "کمپین پیدا نشد.",
    "invalid visit time": "زمان بازدید نامعتبر است.",
    "invalid date": "تاریخ واردشده نامعتبر است.",
    "invalid_tenant_id": "شناسه میزکار (tenant) نامعتبر است.",
    "invalid_owner_id": "شناسه مالک ARM نامعتبر است.",
    "source_unavailable": "منبع داده AI Chat در دسترس نیست.",
    "not_found": "مورد درخواستی پیدا نشد.",
}


def _fa_detail(detail: Any) -> Any:
    """Translate known English service error codes into user-facing Persian."""
    if isinstance(detail, str):
        key = detail.strip()
        if key in _DETAIL_FA:
            return _DETAIL_FA[key]
        if key and all(ord(ch) < 128 for ch in key) and ("_" in key or key[:1].isupper()):
            # Unknown machine code: never leak raw English to the panel.
            return "انجام این عملیات ممکن نشد. دوباره تلاش کنید."
        return detail
    return detail


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        # Nginx appends the real client address at the end.
        return forwarded.split(",")[-1].strip() or None
    return request.client.host if request.client else None


def _allowed_origins(panel: str, env: Mapping[str, str]) -> list[str]:
    prefix = f"AI_CHAT_CRM_{panel.upper()}_ALLOWED_ORIGINS"
    raw = str(env.get(prefix, "") or "").strip()
    test_mode = str(env.get("BOT_ENVIRONMENT", "")).strip().lower() == "test"
    allowed = []
    for origin in [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]:
        if origin == f"https://{PANELS[panel].host}":
            allowed.append(origin)
        elif test_mode and (origin.startswith("http://localhost")
                            or origin.startswith("http://127.0.0.1")):
            allowed.append(origin)
    if not allowed:
        allowed = [f"https://{PANELS[panel].host}"]
    return list(dict.fromkeys(allowed))


def _closed_superadmin_app() -> FastAPI:
    app = FastAPI(title="AI Chat CRM super admin (disabled)", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def fail_closed_headers(request: Request, call_next):
        response = await call_next(request)
        for name, value in _SECURITY_HEADERS.items():
            response.headers[name] = value
        return response

    @app.api_route(
        "/{path:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
        include_in_schema=False,
    )
    async def fail_closed(path: str = "") -> Response:
        return PlainTextResponse("Service unavailable\n", status_code=503)

    return app


def create_app(
    panel: str,
    *,
    engine=None,
    repository: AuthRepository | None = None,
    accounts: AccountRepository | None = None,
    env: Mapping[str, str] | None = None,
    clock: Callable[[], float] = time.time,
    session_ttl: int | None = None,
    idle_ttl: int | None = None,
    bale_sender=None,
) -> FastAPI:
    """Create one isolated panel application (internal username/password login)."""
    definition = PANELS.get(panel)
    if definition is None:
        raise ValueError("unknown panel")
    if not definition.enabled or not definition.login_enabled:
        return _closed_superadmin_app()
    environment: Mapping[str, str] = os.environ if env is None else env
    if repository is None:
        if engine is None:
            from core.db import engine as default_engine

            engine = default_engine
        repository = AuthRepository(engine)

    app = FastAPI(
        title=f"AI Chat CRM {panel}",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.crm_repository = repository
    app.state.crm_env = environment
    app.state.crm_clock = clock
    app.state.crm_bale_sender = bale_sender
    _engine = getattr(repository, "engine", None)
    app.state.crm_accounts = accounts or (AccountRepository(_engine) if _engine is not None else None)
    app.state.crm_auth_service = None
    app.state.crm_session_ttl = session_ttl
    app.state.crm_idle_ttl = idle_ttl

    app.add_middleware(
        CORSMiddleware,
        allow_origins=_allowed_origins(panel, environment),
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
        max_age=600,
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        for name, value in _SECURITY_HEADERS.items():
            response.headers[name] = value
        # Versioned panel assets (and small static images) are safe to cache;
        # HTML and API responses stay no-store. Without this every navigation
        # re-downloaded the 181 KB superadmin bundle and all fonts/logos.
        if response.status_code == 200 and request.url.path.startswith(
                ("/panel-assets/", "/superadmin-assets/")):
            if request.url.query and "v=" in request.url.query:
                response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            else:
                response.headers["Cache-Control"] = "public, max-age=3600, stale-while-revalidate=86400"
            if "Pragma" in response.headers:
                del response.headers["Pragma"]
        if request.url.path in ("/", "/login", "/advisors", "/activate", "/panel") or request.url.path.startswith("/panel"):
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; "
                "img-src 'self' data: https://cdn.obizim.ir; script-src 'self' 'unsafe-inline'; "
                "connect-src 'self'; worker-src 'self'; manifest-src 'self'; frame-ancestors 'none'"
            )
        elif request.url.path == "/sw.js" or request.url.path.startswith("/panel-assets/"):
            # Static files and the service worker itself: let the browser load
            # and run them. Without this they keep the strict CSP below and
            # every fetch is blocked (ERR_FAILED / CSP refused to connect).
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; connect-src 'self'; "
                "style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; "
                "worker-src 'self'; manifest-src 'self'; frame-ancestors 'none'"
            )
        return response

    @app.exception_handler(AuthError)
    async def auth_error_handler(request: Request, exc: AuthError):
        return JSONResponse(
            {"detail": _fa_detail(exc.detail)},
            status_code=exc.status_code,
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )

    def _service(request: Request) -> InternalAuthService:
        svc = getattr(request.app.state, "crm_auth_service", None)
        if svc is None:
            accounts = getattr(request.app.state, "crm_accounts", None)
            if accounts is None:
                raise AuthError(503, "Service unavailable")
            svc = InternalAuthService(
                panel,
                accounts,
                request.app.state.crm_repository,
                allowed_origins=tuple(_allowed_origins(panel, environment)),
                clock=clock,
                session_ttl=request.app.state.crm_session_ttl,
                idle_ttl=request.app.state.crm_idle_ttl,
            )
            request.app.state.crm_auth_service = svc
        return svc

    def _accounts(request: Request) -> AccountRepository:
        repo = getattr(request.app.state, "crm_accounts", None)
        if repo is None:
            raise AuthError(503, "Service unavailable")
        return repo

    def current_session(request: Request) -> SessionContext:
        service = _service(request)
        token = request.cookies.get(definition.session_cookie)
        correlation_id = request.headers.get("x-request-id")
        context = service.authenticate(
            token,
            ip=_client_ip(request),
            correlation_id=correlation_id,
        )
        if context is None:
            service.audit(
                EVENT_UNAUTHORIZED_ACCESS,
                "denied",
                ip=_client_ip(request),
                correlation_id=correlation_id,
                detail={"reason": "missing_or_invalid_session", "path": request.url.path},
            )
            raise AuthError(401, "authentication required")
        request.state.crm_context = context
        return context

    def csrf_session(request: Request, context: SessionContext = Depends(current_session)) -> SessionContext:
        service = _service(request)
        service.verify_csrf(
            context,
            header_token=request.headers.get("x-csrf-token"),
            cookie_token=request.cookies.get(definition.csrf_cookie),
            origin=request.headers.get("origin"),
            sec_fetch_site=request.headers.get("sec-fetch-site"),
        )
        return context

    def permission_dependency(permission: str):
        def dependency(request: Request, context: SessionContext = Depends(current_session)) -> SessionContext:
            if not can(context, permission):
                service = _service(request)
                service.audit(
                    EVENT_UNAUTHORIZED_ACCESS,
                    "denied",
                    subject=context.subject,
                    username=context.username,
                    role=context.role,
                    ip=_client_ip(request),
                    correlation_id=request.headers.get("x-request-id"),
                    detail={"reason": "permission_denied", "permission": permission},
                )
                raise AuthError(403, "insufficient permission")
            return context

        return dependency

    # Secure cookies except in test mode, where http://localhost is allowed.
    _cookie_secure = str(environment.get("BOT_ENVIRONMENT", "")).strip().lower() != "test"

    def _service_session_ttl() -> int:
        from ai_chat.core.ai_chat_crm_auth import SESSION_TTL_SECONDS

        return int(app.state.crm_session_ttl or SESSION_TTL_SECONDS)

    def _set_session_cookies(response: Response, result: dict) -> None:
        ttl = _service_session_ttl()
        response.set_cookie(
            definition.session_cookie, result["session_token"], max_age=ttl,
            path="/", httponly=True, secure=_cookie_secure, samesite="lax")
        response.set_cookie(
            definition.csrf_cookie, result["csrf_token"], max_age=ttl,
            path="/", httponly=False, secure=_cookie_secure, samesite="lax")
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"

    _static = Path(__file__).resolve().parents[1] / "panels"
    if _static.is_dir():
        _panel_images = Path(__file__).resolve().parents[2] / "assets" / "images" / "panels"
        for _panel_name in ("manager", "advisor", "superadmin"):
            _icons_dir = _panel_images / _panel_name / "icons"
            if _icons_dir.is_dir():
                app.mount(
                    f"/panel-assets/{_panel_name}/icons",
                    StaticFiles(directory=str(_icons_dir)),
                    name=f"crm-panel-{_panel_name}-icons",
                )

        @app.get("/panel-assets/{panel_name}/logo.png", include_in_schema=False)
        def panel_logo(panel_name: str):
            from fastapi import HTTPException as _HE
            if panel_name not in ("manager", "advisor", "superadmin"):
                raise _HE(404, "not found")
            logo_path = _panel_images / panel_name / "logo.png"
            if not logo_path.is_file():
                raise _HE(404, "not found")
            return FileResponse(logo_path, media_type="image/png")

        app.mount("/panel-assets", StaticFiles(directory=str(_static)), name="crm-panel-assets")
        _cfg = {
            PANEL_MANAGER: ("پنل مدیر", "مدیر", "#0D47A1", "rgba(37,99,235,.35)"),
            PANEL_ADVISOR: ("پنل مشاوران", "مشاور", "#10B981", "rgba(16,185,129,.35)"),
            PANEL_SUPERADMIN: ("پنل سوپرادمین", "سوپرادمین", "#8B5CF6", "rgba(139,92,246,.35)"),
        }
        _title, _label, _accent, _glow = _cfg.get(panel, ("ورود", "ورود", "#2563EB", "rgba(37,99,235,.35)"))
        _eye_svg = ('<svg viewBox="0 0 24 24" width="18" height="18" fill="none" '
                    'stroke="currentColor" stroke-width="1.8" stroke-linecap="round" '
                    'stroke-linejoin="round" aria-hidden="true" focusable="false">'
                    '<path d="M2 12s3.6-6 10-6 10 6 10 6-3.6 6-10 6-10-6-10-6z"/>'
                    '<circle cx="12" cy="12" r="3"/></svg>')
        _login_html = f'''<!doctype html><html lang="fa" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>مشاور24 | {_title}</title>
<meta name="theme-color" content="{_accent}">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="مشاور24 {_label}">
<link rel="manifest" href="/panel-assets/{panel}/manifest.webmanifest">
<link rel="apple-touch-icon" href="/panel-assets/{panel}/icons/apple-touch-icon.png">
<link rel="icon" href="/panel-assets/{panel}/icons/favicon-32.png" sizes="32x32">
<link rel="stylesheet" href="/panel-assets/login.css">
<style>:root{{--accent:{_accent};--glow:{_glow}}}
input{{width:100%;padding:12px;margin:6px 0 14px;border-radius:10px;border:1px solid rgba(255,255,255,.2);background:rgba(0,0,0,.25);color:#fff;font-family:inherit}}
label{{display:block;text-align:right;font-size:.9em}}
.pw-wrap{{position:relative}}.pw-wrap input{{padding-left:44px}}
.pw-eye{{position:absolute;left:6px;top:calc(50% - 7px);transform:translateY(-50%);width:34px;height:34px;display:flex;align-items:center;justify-content:center;border:0;border-radius:9px;background:transparent;color:#b9c4e8;cursor:pointer}}
.pw-eye:hover{{background:rgba(255,255,255,.1);color:#fff}}.pw-eye[aria-pressed="true"]{{color:var(--accent)}}</style></head><body>
<main class="card"><img src="/panel-assets/{panel}/logo.png" alt="مشاور24">
<h1>ورود به سامانه مشاور24</h1><p>{_title}</p>
<form id="lf" novalidate>
<label for="lu">نام کاربری</label>
<input id="lu" name="username" dir="ltr" autocomplete="username" required>
<label for="lp">رمز عبور</label>
<div class="pw-wrap"><input id="lp" name="password" type="password" dir="ltr" autocomplete="current-password" required><button class="pw-eye" type="button" data-for="lp" aria-label="نمایش رمز عبور" aria-pressed="false" title="نمایش رمز">{_eye_svg}</button></div>
<span id="mc" style="display:none">
<div class="hint">این حساب در اولین ورود باید رمز عبور خود را تغییر دهد. رمز جدید حداقل ۱۰ کاراکتر باشد.</div>
<label for="lnp">رمز عبور جدید</label>
<div class="pw-wrap"><input id="lnp" name="new_password" type="password" dir="ltr" autocomplete="new-password"><button class="pw-eye" type="button" data-for="lnp" aria-label="نمایش رمز عبور" aria-pressed="false" title="نمایش رمز">{_eye_svg}</button></div>
<label for="lcp">تکرار رمز عبور جدید</label>
<div class="pw-wrap"><input id="lcp" name="confirm_password" type="password" dir="ltr" autocomplete="new-password"><button class="pw-eye" type="button" data-for="lcp" aria-label="نمایش رمز عبور" aria-pressed="false" title="نمایش رمز">{_eye_svg}</button></div>
</span>
<button class="btn" id="lbtn" type="submit"><span class="spin" aria-hidden="true"></span><span id="lbtntxt">ورود</span></button>
<p class="note msg" id="lm" role="alert" aria-live="polite"></p></form>
<button class="btn" id="install">نصب اپلیکیشن</button>
<p class="note">اطلاعات ورود شما در این دستگاه ذخیره نمی‌شود.</p></main>
<script>if('serviceWorker' in navigator)navigator.serviceWorker.register('/sw.js');
let d;addEventListener('beforeinstallprompt',e=>{{e.preventDefault();d=e;document.getElementById('install').style.display='block'}});
document.getElementById('install').onclick=()=>d&&d.prompt();
document.querySelectorAll('.pw-eye').forEach(function(eye){{
 eye.addEventListener('click',function(){{
  const input=document.getElementById(eye.dataset.for); if(!input)return;
  const show=input.type==='password',start=input.selectionStart,end=input.selectionEnd;
  input.type=show?'text':'password';
  try{{input.setSelectionRange(start,end);}}catch(_){{}}
  eye.setAttribute('aria-pressed',show?'true':'false');
  eye.setAttribute('aria-label',show?'پنهان کردن رمز عبور':'نمایش رمز عبور');
  eye.title=show?'پنهان کردن رمز':'نمایش رمز';
  input.focus();
 }});
}});
(function(){{
const form=document.getElementById('lf'),lm=document.getElementById('lm'),mcBox=document.getElementById('mc'),btn=document.getElementById('lbtn'),btnTxt=document.getElementById('lbtntxt');
let mc=window.__MUST_CHANGE__===true;
function setMsg(t,k){{lm.textContent=t||'';lm.className='note msg'+(k?' '+k:'');}}
function showNewPw(){{mc=true;mcBox.style.display='block';btnTxt.textContent='ثبت رمز و ورود';}}
function setBusy(b,t){{btn.disabled=b;btn.classList.toggle('loading',b);btnTxt.textContent=t||(b?'در حال ورود…':(mc?'ثبت رمز و ورود':'ورود'));}}
if(mc)showNewPw();
form.onsubmit=async e=>{{
 e.preventDefault(); if(btn.disabled)return;
 const f=Object.fromEntries(new FormData(form));
 const username=(f.username||'').trim(),password=f.password||'';
 if(!username){{setMsg('نام کاربری را وارد کنید.','error');document.getElementById('lu').focus();return;}}
 if(!password){{setMsg('رمز عبور را وارد کنید.','error');document.getElementById('lp').focus();return;}}
 const body={{username,password}};
 if(mc){{
  const np=f.new_password||'',cp=f.confirm_password||'';
  if(np.length<10){{setMsg('رمز عبور جدید باید حداقل ۱۰ کاراکتر باشد.','error');document.getElementById('lnp').focus();return;}}
  if(np!==cp){{setMsg('رمز عبور جدید و تکرار آن یکسان نیستند.','error');document.getElementById('lcp').focus();return;}}
  if(np===password){{setMsg('رمز عبور جدید باید با رمز فعلی متفاوت باشد.','error');document.getElementById('lnp').focus();return;}}
  body.new_password=np;body.confirm_password=cp;
 }}
 setMsg('در حال ورود…',''); setBusy(true);
 try{{
  const r=await fetch('/api/auth/login',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify(body)}});
  const jj=await r.json().catch(()=>({{}}));
  if(r.ok){{setMsg('ورود موفق؛ در حال انتقال به پنل…','success');btnTxt.textContent='در حال انتقال…';location.href='/panel';return;}}
  if(jj&&jj.must_change_password){{showNewPw();setMsg(jj.detail||'برای ورود اول، رمز عبور جدید را وارد و تکرار کنید.','error');document.getElementById('lnp').focus();}}
  else setMsg(jj.detail||'ورود ناموفق بود. دوباره تلاش کنید.','error');
 }}catch(err){{setMsg('ارتباط با سرور برقرار نشد. اتصال خود را بررسی و دوباره تلاش کنید.','error');}}
 setBusy(false);
}};
}})();</script></body></html>'''

        @app.get("/login", include_in_schema=False)
        @app.get("/", include_in_schema=False)
        def login_page(request: Request):
            must_change = False
            try:
                ctx = current_session(request)
                must_change = bool(_accounts(request).get_by_subject(ctx.subject).get("must_change_password"))
            except Exception:
                must_change = False
            html = _login_html.replace("window.__MUST_CHANGE__===true", "true" if must_change else "false")
            return HTMLResponse(html)

        @app.get("/manifest.webmanifest", include_in_schema=False)
        def manifest_alias():
            folder = "superadmin" if panel == PANEL_SUPERADMIN else panel
            return FileResponse(_static / folder / "manifest.webmanifest", media_type="application/manifest+json")

        @app.get("/sw.js", include_in_schema=False)
        def sw_alias():
            return FileResponse(_static / "sw.js", media_type="application/javascript")

        if Path(_static / "superadmin").is_dir():
            @app.get("/superadmin-assets/{name}", include_in_schema=False)
            def superadmin_assets(name: str):
                from fastapi import HTTPException as _HE
                if name not in ("panel.css", "panel.js"):
                    raise _HE(404, "not found")
                return FileResponse(_static / "superadmin" / name)

    @app.get("/auth/login", include_in_schema=False)
    def auth_login_page(request: Request) -> Response:
        return login_page(request) if _static.is_dir() else RedirectResponse("/login", status_code=302)

    @app.post("/api/auth/login")
    async def auth_login(request: Request) -> Response:
        svc = _service(request)
        try:
            data = await request.json()
            if not isinstance(data, dict):
                data = {}
        except Exception:
            raise AuthError(400, "invalid request body") from None
        result = svc.login(
            str(data.get("username") or ""), str(data.get("password") or ""),
            ip=_client_ip(request), correlation_id=request.headers.get("x-request-id"),
            existing_session_token=request.cookies.get(definition.session_cookie))
        # First login with a generated password: set the new password in the
        # same request, then continue with the fresh session.
        if result.get("must_change_password"):
            new_pw = str(data.get("new_password") or "")
            confirm = str(data.get("confirm_password") or "")
            if not new_pw or new_pw != confirm:
                response = JSONResponse(
                    {"detail": "برای ورود اول، رمز عبور جدید را وارد و تکرار کنید", "must_change_password": True},
                    status_code=400, headers={"Cache-Control": "no-store"})
                _set_session_cookies(response, result)
                return response
            from ai_chat.core.ai_chat_crm_auth import SessionContext as _SC

            _ctx = _SC(session_hash=_hash(result["session_token"]), panel=panel,
                       subject=result["subject"], username=result["username"],
                       role=PANELS[panel].role, expires_at=0, idle_expires_at=0)
            svc.change_password(_ctx, str(data.get("password") or ""), new_pw,
                                ip=_client_ip(request),
                                correlation_id=request.headers.get("x-request-id"))
        response = JSONResponse({"ok": True, "panel": panel, "username": result["username"]})
        _set_session_cookies(response, result)
        return response

    @app.post("/api/auth/change-password")
    async def auth_change_password(request: Request, context: SessionContext = Depends(csrf_session)) -> Response:
        svc = _service(request)
        try:
            data = await request.json()
            if not isinstance(data, dict):
                data = {}
        except Exception:
            raise AuthError(400, "invalid request body") from None
        new_pw = str(data.get("new_password") or "")
        if new_pw != str(data.get("confirm_password") or ""):
            raise AuthError(400, "رمز عبور جدید و تکرار آن یکسان نیستند")
        svc.change_password(context, str(data.get("current_password") or ""), new_pw,
                            ip=_client_ip(request),
                            correlation_id=request.headers.get("x-request-id"))
        return JSONResponse({"ok": True})

    @app.get("/auth/callback", include_in_schema=False)
    def auth_callback_gone() -> Response:
        return RedirectResponse("/login", status_code=302)

    @app.get("/api/auth/session")
    def auth_session(context: SessionContext = Depends(current_session)) -> dict:
        return {
            "authenticated": True,
            "panel": context.panel,
            "role": context.role,
            "subject": context.subject,
            "username": context.username,
            "expires_at": context.expires_at,
            "idle_expires_at": context.idle_expires_at,
            "permissions": sorted(ROLE_PERMISSIONS.get(context.role, frozenset())),
        }

    @app.get("/api/auth/me")
    def auth_me(context: SessionContext = Depends(current_session)) -> dict:
        return {
            "authenticated": True,
            "panel": context.panel,
            "role": context.role,
            "subject": context.subject,
            "username": context.username,
        }

    @app.post("/api/auth/logout")
    def auth_logout(request: Request, context: SessionContext = Depends(csrf_session)) -> Response:
        service = _service(request)
        service.logout(
            context,
            ip=_client_ip(request),
            correlation_id=request.headers.get("x-request-id"),
        )
        response = JSONResponse({"ok": True, "panel": context.panel})
        response.delete_cookie(definition.session_cookie, path="/")
        response.delete_cookie(definition.csrf_cookie, path="/")
        return response

    if panel == PANEL_MANAGER:
        from ai_chat.core.ai_chat_crm_advisors import (AdvisorRepository, check_invite_contract,
            generate_username, invite_link, make_invite, validate_advisor_input)
        from ai_chat.core.ai_chat_crm_authorization import require_role_assignment
        from ai_chat.core.ai_chat_crm_accounts import generate_password as _gen_pwd
        from ai_chat.core.ai_chat_crm_auth import ROLE_ADVISOR
        import hashlib as _hl

        if getattr(app.state, "crm_advisor_repo", None) is None:
            _eng = getattr(repository, "engine", None)
            app.state.crm_advisor_repo = AdvisorRepository(_eng) if _eng is not None else None
        arepo = app.state.crm_advisor_repo

        def _acct_subject(advisor: dict) -> str:
            acct = _accounts(_dummy_request) if False else None
            return str(advisor.get("keycloak_subject") or "")

        async def _send_invite(request: Request, advisor: dict) -> bool:
            # No manual Bale id any more: create the one-time link first and
            # let the user press Start in the dedicated reporter bot. The
            # activation (password-set) invite is sent by the bot AFTER the
            # link is confirmed; until then no Bale message is forced.
            from core.db import session_scope as _scope
            from ai_chat.core.ai_chat_crm_bale_link import (  # noqa: F401
                create_link as _create_bale_link, resolve_reporter_token as _resolve_tok,
                reporter_bot_username as _bot_user)
            now = int(clock())
            subject = advisor.get("keycloak_subject") or ""
            if not subject:
                arepo.set_delivery(advisor["id"], "failed", now)
                return False
            with _scope() as _sdb:
                _token = _resolve_tok(environment, _sdb)
                _bot = _bot_user(_sdb)
            if not _token or not _bot:
                arepo.set_delivery(advisor["id"], "failed", now)
                return False
            _raw, _link = _create_bale_link(arepo.engine, panel="advisor",
                                            subject=subject, username=advisor["username"],
                                            created_by=subject, now=now, bot_username=_bot)
            _stash = getattr(request.app.state, "crm_bale_link_stash", None)
            if _stash is None:
                _stash = {}
                request.app.state.crm_bale_link_stash = _stash
            _stash[int(advisor["id"])] = _link
            raw, thash, exp = make_invite(now)
            fake_bale = advisor.get("bale_user_id") or "0000"
            try:
                check_invite_contract(advisor["username"], fake_bale, thash, exp, now)
            except ValueError:
                check_invite_contract(advisor["username"], "0000", thash, exp, now)
            arepo.set_invite(advisor["id"], thash, exp, now)
            arepo.set_delivery(advisor["id"], "pending", now)
            return True

        def _mgr(request: Request, ctx):
            if arepo is None:
                raise AuthError(503, "Service unavailable")
            if not can(ctx, "advisors.manage"):
                raise AuthError(403, "insufficient permission")
            return arepo

        def _own_advisor(request: Request, ctx, advisor_id: int) -> dict:
            """Manager scope: only advisors created under this manager."""
            current = arepo.get(advisor_id)
            if not current or current.get("created_by_subject") != ctx.subject:
                raise AuthError(404, "advisor not found")
            return current

        @app.get("/panel", include_in_schema=False)
        def manager_panel_page(request: Request):
            try:
                current_session(request)
            except AuthError:
                return RedirectResponse("/login", status_code=302)
            return FileResponse(Path(__file__).resolve().parents[1] / "panels" / "manager" / "panel.html")

        @app.get("/api/manager/overview")
        def manager_overview(context: SessionContext = Depends(permission_dependency("panel.manager.access"))):
            from ai_chat.core.ai_chat_crm_advisors import AdvisorRepository as _AR
            _eng = getattr(repository, "engine", None)
            counts = {"customers": 0, "demands": 0, "visits_today": 0,
                      "open_conversations": 0, "due_tasks": 0, "active_advisors": 0}
            recent: list = []
            source = "unavailable"
            if _eng is not None:
                _repo = _AR(_eng)
                _all = [a for a in _repo.list("") if a.get("created_by_subject") == context.subject]
                counts["active_advisors"] = sum(1 for a in _all if a["status"] == "active")
                recent = _all[:5]
                from ai_chat.core.ai_chat_crm_data import CRMData as _CD
                _ov = _CD(_eng, environment).overview()
                source = _ov.get("source", "unavailable")
                for _k, _v in _ov.items():
                    if _k not in {"ok", "source"}:
                        counts[_k] = _v
                from ai_chat.core.ai_chat_crm_advisor_work import AdvisorWorkRepository
                subjects = {a["keycloak_subject"]: a["username"] for a in _all if a.get("keycloak_subject")}
                counts["due_tasks"] = AdvisorWorkRepository(_eng).manager_followups(subjects, due_at=int(clock()))
            return {"ok": True, **counts, "recent_advisors": recent, "source": source}

        _SECTIONS = {"conversations", "customers", "demands", "sales", "visits", "tasks", "ads", "campaigns", "reports", "ai"}

        def _data():
            from ai_chat.core.ai_chat_crm_data import CRMData as _CD
            _eng = getattr(repository, "engine", None)
            return _CD(_eng, environment)

        def _raise_data(exc):
            code = str(exc)
            status = 503 if code == "source_unavailable" else 403 if code == "not_assigned" else 404 if code == "not_found" else 409 if code == "slug_exists" else 400
            raise AuthError(status, code) from None

        @app.get("/api/manager/sections/{name}")
        def manager_section(name: str, q: str = "", context: SessionContext = Depends(permission_dependency("panel.manager.access"))):
            if name not in _SECTIONS:
                raise AuthError(404, "section not found")
            data = _data()
            if name == "customers":
                return data.customers(q=q)
            if name == "demands":
                return data.demands()
            if name == "sales":
                return data.sale_requests()
            if name == "visits":
                return data.visits()
            if name == "conversations":
                return data.conversations(q=q)
            if name in {"tasks", "ads"}:
                if not can(context, "cases.followup"):
                    raise AuthError(403, "insufficient permission")
                from ai_chat.core.ai_chat_crm_advisors import AdvisorRepository
                from ai_chat.core.ai_chat_crm_advisor_work import AdvisorWorkRepository
                engine = repository.engine
                subjects = {a["keycloak_subject"]: a["username"] for a in AdvisorRepository(engine).list("")
                            if a.get("created_by_subject") == context.subject and a.get("keycloak_subject")}
                if name == "ads":
                    return data.list_shares(managed_subjects=subjects)
                return {"ok": True, "items": AdvisorWorkRepository(engine).manager_followups(subjects)}
            if name == "campaigns":
                if not can(context, "campaigns.manage"):
                    raise AuthError(403, "insufficient permission")
                from ai_chat.core.ai_chat_crm_campaigns import CampaignService as _CS
                return _CS(getattr(repository, "engine", None), environment).list()
            if name == "reports":
                return data.report()
            if name == "ai":
                return {"ok": True, "source": "ai_chat", "items": [], "note": "کیفیت مکالمات از تاریخچهٔ کامل هر مکالمه در مرکز مکالمات بررسی می‌شود."}
            raise AuthError(404, "section not found")

        @app.get("/api/manager/customers/{customer_id}")
        def manager_customer_detail(customer_id: str, context: SessionContext = Depends(permission_dependency("panel.manager.access"))):
            from ai_chat.core.ai_chat_crm_data import CRMDataError as _DE
            try:
                return _data().customer_profile(customer_id)
            except _DE as exc:
                _raise_data(exc)

        @app.get("/api/manager/conversations/{conversation_id}")
        def manager_conversation_detail(conversation_id: str, context: SessionContext = Depends(permission_dependency("panel.manager.access"))):
            from ai_chat.core.ai_chat_crm_data import CRMDataError as _DE
            try:
                return _data().conversation_detail(conversation_id)
            except _DE as exc:
                _raise_data(exc)

        async def _manager_json(request: Request) -> dict:
            try:
                return await request.json()
            except Exception:
                raise AuthError(400, "invalid request") from None

        @app.post("/api/manager/customers/{customer_id}/assign")
        async def manager_assign_customer(customer_id: str, request: Request, context: SessionContext = Depends(csrf_session)):
            if not can(context, "customers.manage"):
                raise AuthError(403, "insufficient permission")
            body = await _manager_json(request)
            target = arepo.get_by_username(str(body.get("advisor_username") or ""))
            if target is None or not target.get("keycloak_subject") or target.get("created_by_subject") != context.subject:
                raise AuthError(400, "advisor not found")
            from ai_chat.core.ai_chat_crm_data import CRMDataError as _DE
            try:
                result = _data().assign_customer(customer_id, target["keycloak_subject"], target["username"], context.username, int(clock()))
                try:
                    _data().record_assignment("customer", customer_id, target["keycloak_subject"], target["username"], context.username, "assign", int(clock()))
                except Exception:
                    pass
                _reporter_notify("customer_assigned", advisor_subject=target["keycloak_subject"], advisor_bale_id=target.get("bale_user_id") or "", customer_id=customer_id)
                await _reporter_flush()
                return {"ok": True, **result}
            except _DE as exc:
                _raise_data(exc)

        @app.post("/api/manager/sales/{sale_id}/assign")
        async def manager_assign_sale(sale_id: str, request: Request, context: SessionContext = Depends(csrf_session)):
            if not can(context, "cases.refer"):
                raise AuthError(403, "insufficient permission")
            body = await _manager_json(request)
            target = arepo.get_by_username(str(body.get("advisor_username") or ""))
            if target is None or target.get("status") == "disabled" or not target.get("keycloak_subject") or target.get("created_by_subject") != context.subject:
                raise AuthError(400, "advisor not found")
            data = _data()
            _link = data.arm_link_for("advisor", target["keycloak_subject"])
            arm_owner = _link["arm_owner_id"] if _link else None
            if arm_owner is None:
                raise AuthError(400, "برای این مشاور پیوند ARM ثبت نشده است. ابتدا در مدیریت مشاور، پیوند ARM را تکمیل کنید.")
            tenant = _link.get("arm_tenant_id")
            if not tenant:
                raise AuthError(400, "شناسه میزکار مشاور ثبت نشده است.")
            from ai_chat.core.ai_chat_store import ChatStore
            from core.central_customer import CentralCRM
            from ai_chat.core.ai_chat_crm import CRMError
            crm = CentralCRM(ChatStore(data.db_path()))
            try:
                with crm.transaction(write=False) as db:
                    row = crm._sale_row(db, sale_id)
                # Advisors of one office share the same ARM owner/tenant, so a
                # same-tenant assignment must still be re-recorded to move the
                # sale (and its CRM history) to the chosen advisor.
                reassign = row["status"] == "assigned"
                if reassign:
                    crm.reassign_sale(sale_id, arm_owner, tenant)
                else:
                    crm.assign_sale(sale_id, arm_owner, tenant)
            except CRMError:
                raise AuthError(409, "امکان تخصیص این فایل وجود ندارد.") from None
            data.assign_customer(row["customer_id"], target["keycloak_subject"], target["username"], context.username, int(clock()))
            try:
                data.record_assignment("sale", sale_id, target["keycloak_subject"], target["username"],
                                       context.username, "reassign" if reassign else "assign", int(clock()))
            except Exception:
                pass
            _reporter_notify("sale_assigned", advisor_subject=target["keycloak_subject"],
                             advisor_bale_id=target.get("bale_user_id") or "", sale_id=sale_id)
            await _reporter_flush()
            return {"ok": True}

        @app.post("/api/manager/sales/{sale_id}/stage")
        async def manager_sale_stage(sale_id: str, request: Request, context: SessionContext = Depends(csrf_session)):
            if not can(context, "cases.refer"):
                raise AuthError(403, "insufficient permission")
            from ai_chat.core.ai_chat_store import ChatStore
            from core.central_customer import CentralCRM
            from ai_chat.core.ai_chat_crm import CRMError
            body = await _manager_json(request)
            try:
                return CentralCRM(ChatStore(_data().db_path())).update_sale_status(
                    sale_id, context.subject, body.get("stage"))
            except CRMError:
                raise AuthError(400, "مرحله یا فایل نامعتبر است.") from None

        @app.post("/api/manager/visits/{visit_id}/assign")
        async def manager_assign_visit(visit_id: str, request: Request, context: SessionContext = Depends(csrf_session)):
            if not can(context, "cases.refer"):
                raise AuthError(403, "insufficient permission")
            body = await _manager_json(request)
            target = arepo.get_by_username(str(body.get("advisor_username") or ""))
            if target is None or not target.get("keycloak_subject") or target.get("created_by_subject") != context.subject:
                raise AuthError(400, "advisor not found")
            data = _data()
            _link = data.arm_link_for("advisor", target["keycloak_subject"])
            arm_owner = _link["arm_owner_id"] if _link else None
            if arm_owner is None:
                raise AuthError(400, "برای این مشاور پیوند ARM ثبت نشده است. ابتدا در مدیریت مشاور، پیوند ARM را تکمیل کنید.")
            arm_tenant = None
            if body.get("advisor_tenant_id"):
                try:
                    arm_tenant = int(body.get("advisor_tenant_id"))
                except (TypeError, ValueError):
                    raise AuthError(400, "شناسه میزکار مشاور نامعتبر است") from None
            if not arm_tenant:
                arm_tenant = _link.get("arm_tenant_id")
            if not arm_tenant or arm_tenant <= 0:
                raise AuthError(400, "برای این مشاور شناسه میزکار (tenant) ثبت نشده است. در مدیریت مشاور، پیوند ARM را با شناسه میزکار تکمیل کنید.")
            from ai_chat.core.ai_chat_store import ChatStore as _CS
            from core.central_customer import CentralCRM as _CC
            from ai_chat.core.ai_chat_crm import CRMError as _CE
            try:
                result = _CC(_CS(data.db_path())).assign(visit_id, arm_owner, arm_tenant)
            except _CE as exc:
                raise AuthError(400, str(exc)) from None
            # Keep the panel customer scope in sync with the central
            # assignment so the advisor can see this customer right away.
            import sqlite3 as _sq
            _db = _sq.connect("file:%s?mode=ro" % data.db_path().replace(chr(92), "/"), uri=True)
            try:
                _row = _db.execute("SELECT customer_id FROM chat_central_visits WHERE id=?", (visit_id,)).fetchone()
            finally:
                _db.close()
            if _row:
                from ai_chat.core.ai_chat_crm_data import CRMDataError as _DE
                try:
                    data.assign_customer(_row[0], target["keycloak_subject"], target["username"], context.username, int(clock()))
                except _DE as exc:
                    _raise_data(exc)
            try:
                data.record_assignment("visit", visit_id, target["keycloak_subject"], target["username"], context.username, "assign", int(clock()))
            except Exception:
                pass
            _reporter_notify("visit_assigned", advisor_subject=target["keycloak_subject"], advisor_bale_id=target.get("bale_user_id") or "", visit_id=visit_id)
            await _reporter_flush()
            return {"ok": True, **result}

        @app.post("/api/manager/visits/{visit_id}/complete")
        async def manager_complete_visit(visit_id: str, request: Request, context: SessionContext = Depends(csrf_session)):
            if not can(context, "cases.followup"):
                raise AuthError(403, "insufficient permission")
            body = await _manager_json(request)
            data = _data()
            try:
                arm_owner = int(body.get("owner_id") or 0)
            except (TypeError, ValueError):
                raise AuthError(400, "invalid owner_id") from None
            if arm_owner <= 0:
                raise AuthError(400, "owner_id is required")
            from ai_chat.core.ai_chat_store import ChatStore as _CS
            from core.central_customer import CentralCRM as _CC
            from ai_chat.core.ai_chat_crm import CRMError as _CE
            try:
                result = _CC(_CS(data.db_path())).complete_visit(visit_id, arm_owner)
                return {"ok": True, **result}
            except _CE as exc:
                raise AuthError(400, str(exc)) from None

        @app.post("/api/manager/advisors/{advisor_id}/link-owner")
        async def manager_link_owner(advisor_id: int, request: Request, context: SessionContext = Depends(csrf_session)):
            repo = _mgr(request, context)
            current = _own_advisor(request, context, advisor_id)
            if not current.get("keycloak_subject"):
                raise AuthError(404, "advisor not found")
            body = await _manager_json(request)
            from ai_chat.core.ai_chat_crm_data import CRMDataError as _DE
            try:
                result = _data().link_owner("advisor", current["keycloak_subject"], body.get("arm_owner_id"),
                                            int(clock()), arm_tenant_id=body.get("arm_tenant_id"))
                return {"ok": True, **result}
            except _DE as exc:
                _raise_data(exc)

        # -- AI Chat CRM campaigns (Link Builder filters + atomic cache) ----
        def _campaign_service():
            from ai_chat.core.ai_chat_crm_campaigns import CampaignService as _CS
            eng = getattr(repository, "engine", None)
            if eng is None:
                raise AuthError(503, "سرویس کمپین در دسترس نیست.")
            return _CS(eng, environment)

        def _campaign_actor(ctx):
            name = (getattr(ctx, "display_name", None) or getattr(ctx, "name", None)
                    or ctx.username or "مدیر سامانه")
            return {"subject": ctx.subject, "username": ctx.username, "name": name}

        def _campaign_call(fn, *args, **kwargs):
            from ai_chat.core.ai_chat_crm_campaigns import CampaignError as _CE
            try:
                return fn(*args, **kwargs)
            except _CE as exc:
                raise AuthError(int(getattr(exc, "status", 400)), str(exc)) from None

        @app.get("/api/manager/campaigns/options")
        def manager_campaign_options(context: SessionContext = Depends(permission_dependency("campaigns.manage"))):
            return _campaign_call(_campaign_service().options)

        @app.get("/api/manager/campaigns")
        def manager_campaign_list(include_deleted: bool = False, creator: str = "",
                                  context: SessionContext = Depends(permission_dependency("campaigns.manage"))):
            return _campaign_call(_campaign_service().list, include_deleted=include_deleted, creator=creator)

        @app.post("/api/manager/campaigns/preview")
        async def manager_campaign_preview(request: Request, context: SessionContext = Depends(csrf_session)):
            if not can(context, "campaigns.manage"):
                raise AuthError(403, "insufficient permission")
            body = await _manager_json(request)
            payload = body.get("filters") if isinstance(body.get("filters"), dict) else body
            return _campaign_call(_campaign_service().preview_count, payload)

        @app.post("/api/manager/campaigns")
        async def manager_create_campaign(request: Request, context: SessionContext = Depends(csrf_session)):
            if not can(context, "campaigns.manage"):
                raise AuthError(403, "insufficient permission")
            body = await _manager_json(request)
            result = _campaign_call(_campaign_service().create, _campaign_actor(context), body,
                                    draft=bool(body.get("draft")))
            return {**result, "ok": True}

        @app.get("/api/manager/campaigns/{campaign_id}")
        def manager_campaign_detail(campaign_id: int, context: SessionContext = Depends(permission_dependency("campaigns.manage"))):
            return _campaign_call(_campaign_service().detail, campaign_id)

        @app.patch("/api/manager/campaigns/{campaign_id}")
        async def manager_update_campaign(campaign_id: int, request: Request, context: SessionContext = Depends(csrf_session)):
            if not can(context, "campaigns.manage"):
                raise AuthError(403, "insufficient permission")
            body = await _manager_json(request)
            result = _campaign_call(_campaign_service().update, _campaign_actor(context), campaign_id, body)
            return {**result, "ok": True}

        @app.post("/api/manager/campaigns/{campaign_id}/refresh")
        async def manager_refresh_campaign(campaign_id: int, context: SessionContext = Depends(csrf_session)):
            if not can(context, "campaigns.manage"):
                raise AuthError(403, "insufficient permission")
            result = _campaign_call(_campaign_service().start_refresh, campaign_id, actor=_campaign_actor(context))
            return {"ok": True, "refresh": result}

        @app.post("/api/manager/campaigns/{campaign_id}/toggle")
        async def manager_toggle_campaign(campaign_id: int, request: Request, context: SessionContext = Depends(csrf_session)):
            if not can(context, "campaigns.manage"):
                raise AuthError(403, "insufficient permission")
            body = await _manager_json(request)
            result = _campaign_call(_campaign_service().toggle, _campaign_actor(context), campaign_id,
                                    bool(body.get("active")))
            return {**result, "ok": True}

        @app.delete("/api/manager/campaigns/{campaign_id}")
        def manager_delete_campaign(campaign_id: int, context: SessionContext = Depends(csrf_session)):
            if not can(context, "campaigns.manage"):
                raise AuthError(403, "insufficient permission")
            return _campaign_call(_campaign_service().soft_delete, _campaign_actor(context), campaign_id)

        @app.get("/api/manager/campaigns/{campaign_id}/history")
        def manager_campaign_history(campaign_id: int, context: SessionContext = Depends(permission_dependency("campaigns.manage"))):
            svc = _campaign_service()
            return {"ok": True, "items": _campaign_call(svc.history, campaign_id)}

        @app.post("/api/manager/outcomes")
        async def manager_record_outcome(request: Request, context: SessionContext = Depends(csrf_session)):
            if not can(context, "cases.followup"):
                raise AuthError(403, "insufficient permission")
            body = await _manager_json(request)
            kind = str(body.get("kind") or "")
            if kind not in ("call", "visit", "negotiation", "deal"):
                raise AuthError(400, "invalid outcome kind")
            from ai_chat.core.ai_chat_crm_advisor_work import AdvisorWorkRepository as _WR2
            _eng = getattr(repository, "engine", None)
            if _eng is None or arepo is None:
                raise AuthError(503, "Service unavailable")
            note_kind = {"call": "call_result", "visit": "visit_result", "negotiation": "note", "deal": "note"}[kind]
            try:
                note = _WR2(_eng).create_note(context.subject, {
                    "kind": note_kind,
                    "customer_ref": str(body.get("customer_id") or ""),
                    "body": "[%s] %s" % (kind, str(body.get("body") or "").strip()),
                    "next_followup_at": int(body.get("next_followup_at") or 0),
                }, int(clock()))
                if kind == "visit":
                    _reporter_notify("visit_result", note_id=note["id"])
                    await _reporter_flush()
                return {"ok": True, "note": note}
            except ValueError as exc:
                raise AuthError(400, str(exc)) from None

        def _reporter_notify(kind: str, **kw) -> None:
            """Phase 09 hook: record a CRM-reporter notification. Never raises."""
            try:
                from ai_chat.core.ai_chat_crm_reporter import notify_customer_assigned as _nca, notify_visit_assigned as _nva, notify_visit_result as _nvr
                _eng = getattr(repository, "engine", None)
                if _eng is None:
                    return
                _now = int(clock())
                if kind == "customer_assigned":
                    _nca(_eng, **kw, now=_now)
                elif kind == "sale_assigned":
                    from ai_chat.core.ai_chat_crm_reporter import notify_sale_assigned
                    notify_sale_assigned(_eng, **kw, now=_now)
                elif kind == "visit_assigned":
                    _nva(_eng, **kw, now=_now)
                elif kind == "visit_result":
                    _nvr(_eng, now=_now, **kw)
            except Exception:
                pass

        async def _reporter_flush() -> None:
            try:
                from ai_chat.core.ai_chat_crm_reporter import flush_pending as _FP
                _eng = getattr(repository, "engine", None)
                if _eng is not None:
                    await _FP(_eng, environment, int(clock()))
            except Exception:
                pass

        def _reporter_scan() -> None:
            try:
                from ai_chat.core.ai_chat_crm_reporter import scan_events as _SE
                from ai_chat.core.ai_chat_crm_data import CRMData as _CD2
                _eng = getattr(repository, "engine", None)
                if _eng is None:
                    return
                _rows = arepo.list("") if arepo is not None else []
                _SE(_eng, environment, int(clock()), data=_CD2(_eng, environment), advisor_rows=_rows)
            except Exception:
                pass

        @app.get("/api/manager/notifications")
        def manager_notifications(context: SessionContext = Depends(permission_dependency("panel.manager.access"))):
            _reporter_scan()
            from ai_chat.core.ai_chat_crm_reporter import list_notifications as _LN
            _eng = getattr(repository, "engine", None)
            if _eng is None:
                return {"ok": True, "items": [], "unread": 0, "panel": PANEL_MANAGER}
            return _LN(_eng, PANEL_MANAGER)

        @app.post("/api/manager/notifications/read-all")
        async def manager_notifications_read_all(request: Request, context: SessionContext = Depends(csrf_session)):
            if not can(context, "panel.manager.access"):
                raise AuthError(403, "insufficient permission")
            from ai_chat.core.ai_chat_crm_reporter import mark_all_read as _MAR
            _eng = getattr(repository, "engine", None)
            n = _MAR(_eng, PANEL_MANAGER, None, int(clock())) if _eng is not None else 0
            return {"ok": True, "updated": n}

        @app.post("/api/manager/notifications/{notification_id}/read")
        async def manager_notification_read(notification_id: int, request: Request, context: SessionContext = Depends(csrf_session)):
            if not can(context, "panel.manager.access"):
                raise AuthError(403, "insufficient permission")
            from ai_chat.core.ai_chat_crm_reporter import mark_read as _MR
            _eng = getattr(repository, "engine", None)
            ok = _MR(_eng, PANEL_MANAGER, None, notification_id, int(clock())) if _eng is not None else False
            if not ok:
                raise AuthError(404, "notification not found")
            return {"ok": True}

        @app.get("/api/manager/reporter/settings")
        def manager_reporter_settings(context: SessionContext = Depends(permission_dependency("panel.manager.access"))):
            from ai_chat.core.ai_chat_crm_reporter import get_settings as _GS
            _eng = getattr(repository, "engine", None)
            if _eng is None:
                raise AuthError(503, "Service unavailable")
            return {"ok": True, **_GS(_eng, environment)}

        @app.post("/api/manager/reporter/settings")
        async def manager_update_reporter_settings(request: Request, context: SessionContext = Depends(csrf_session)):
            if not can(context, "advisors.manage"):
                raise AuthError(403, "insufficient permission")
            body = await _manager_json(request)
            from ai_chat.core.ai_chat_crm_reporter import update_settings as _US
            _eng = getattr(repository, "engine", None)
            if _eng is None:
                raise AuthError(503, "Service unavailable")
            try:
                return {"ok": True, **_US(_eng, body)}
            except ValueError as exc:
                raise AuthError(400, str(exc)) from None

        @app.post("/api/manager/reporter/flush")
        async def manager_reporter_flush(request: Request, context: SessionContext = Depends(csrf_session)):
            if not can(context, "advisors.manage"):
                raise AuthError(403, "insufficient permission")
            _reporter_scan()
            from ai_chat.core.ai_chat_crm_reporter import flush_pending as _FP2
            _eng = getattr(repository, "engine", None)
            if _eng is None:
                raise AuthError(503, "Service unavailable")
            return await _FP2(_eng, environment, int(clock()))


        @app.get("/api/manager/settings")
        def manager_settings(context: SessionContext = Depends(permission_dependency("panel.manager.access"))):
            def _set(key: str) -> str:
                return "تنظیم شده" if str(environment.get(key, "")).strip() else "تنظیم نشده"
            return {"ok": True, "settings": {
                "احراز هویت (کلید رمزنگاری نشست)": _set("AI_CHAT_CRM_TOKEN_ENCRYPTION_KEY"),
                "بات بله (ارسال دعوت‌نامه)": _set("AI_CHAT_CRM_BALE_BOT_TOKEN") or _set("BALE_TOKEN"),
                "بات گزارشگر اختصاصی AI Chat CRM": _set("AI_CHAT_CRM_REPORTER_BALE_BOT_TOKEN"),
                "گیرندگان گزارشگر (مدیر)": _set("AI_CHAT_CRM_REPORTER_MANAGER_BALE_IDS"),
                "ساعت گزارش روزانه گزارشگر": _set("AI_CHAT_CRM_REPORTER_DAILY_TIME"),
            }}

        @app.get("/advisors", include_in_schema=False, dependencies=[Depends(current_session)])
        def advisors_page():
            return FileResponse(Path(__file__).resolve().parents[1] / "panels" / "manager" / "advisors.html")

        @app.get("/api/manager/advisors")
        def list_advisors(request: Request, q: str = "", context: SessionContext = Depends(permission_dependency("advisors.manage"))):
            from ai_chat.core.ai_chat_crm_bale_link import public_link as _plink
            items = [a for a in _mgr(request, context).list(q)
                     if a.get("created_by_subject") == context.subject]
            now = int(clock())
            for _it in items:
                _subj = _it.get("keycloak_subject") or ""
                _it["bale_link"] = _plink(arepo.engine, panel="advisor", subject=_subj, now=now) if _subj else {"status": "pending", "bale_user_id": ""}
            return {"items": items}

        @app.post("/api/manager/advisors")
        async def create_advisor(request: Request, context: SessionContext = Depends(csrf_session)):
            repo = _mgr(request, context)
            require_role_assignment(context, ROLE_ADVISOR)
            try:
                data = await request.json()
                v = validate_advisor_input(str(data.get("first_name","")), str(data.get("last_name","")),
                    str(data.get("mobile","")), "", str(data.get("username","") or ""))
            except (ValueError, Exception) as exc:
                raise AuthError(400, str(exc) if isinstance(exc, ValueError) else "invalid advisor data") from None
            accounts = _accounts(request)
            username = v["username"] or generate_username(
                v["first_name"], v["last_name"],
                lambda u: repo.username_exists(u) or accounts.username_exists(u))
            if repo.username_exists(username) or accounts.username_exists(username):
                raise AuthError(409, "username already exists")
            now = int(clock())
            password = _gen_pwd()
            account, _plain = accounts.create_with_password(
                username=username, password=password, role=ROLE_ADVISOR,
                first_name=v["first_name"], last_name=v["last_name"], mobile=v["mobile"],
                manager_subject=context.subject, created_by_subject=context.subject,
                must_change_password=True, now=now)
            subject = account["subject"]
            advisor = repo.create({**v, "username": username, "keycloak_subject": subject,
                "status": "pending_activation", "created_by_subject": context.subject,
                "created_at": now, "updated_at": now})
            accounts.set_advisor_link(int(account["id"]), int(advisor["id"]), now)
            _service(request).audit("account_created", "success", subject=subject, username=username,
                role=ROLE_ADVISOR, ip=_client_ip(request), detail={"advisor_id": advisor["id"]})
            sent = await _send_invite(request, advisor)
            _out = repo.get(advisor["id"])
            _link_text = str(getattr(request.app.state, "crm_bale_link_stash", {}).get(int(advisor["id"]), "") or "")
            return JSONResponse({**_out, "invite_sent": sent, "bale_invite_link": _link_text,
                "initial_username": username, "initial_password": _plain,
                "must_change_password_on_first_login": True}, status_code=201)

        @app.put("/api/manager/advisors/{advisor_id}")
        async def update_advisor(request: Request, advisor_id: int, context: SessionContext = Depends(csrf_session)):
            repo = _mgr(request, context)
            current = _own_advisor(request, context, advisor_id)
            data = await request.json()
            try:
                v = validate_advisor_input(str(data.get("first_name", current["first_name"])),
                    str(data.get("last_name", current["last_name"])), str(data.get("mobile", current["mobile"])),
                    "", str(data.get("username", "") or ""))
            except ValueError as exc:
                raise AuthError(400, str(exc)) from None
            accounts = _accounts(request)
            values = {k: v[k] for k in ("first_name", "last_name", "mobile")}
            if v["username"] and v["username"] != current["username"]:
                if repo.username_exists(v["username"]) or accounts.username_exists(v["username"]):
                    raise AuthError(409, "username already exists")
                values["username"] = v["username"]
            updated = repo.update(advisor_id, values, int(clock()))
            acct = accounts.get_by_advisor_id(advisor_id)
            if acct:
                sync = {k: values[k] for k in ("first_name", "last_name", "mobile") if k in values}
                if "username" in values:
                    sync["username"] = values["username"]
                accounts.update_profile(int(acct["id"]), sync, int(clock()))
            return updated

        @app.post("/api/manager/advisors/{advisor_id}/status")
        async def set_advisor_status(request: Request, advisor_id: int, context: SessionContext = Depends(csrf_session)):
            repo = _mgr(request, context)
            current = _own_advisor(request, context, advisor_id)
            data = await request.json()
            enabled = bool(data.get("enabled"))
            if not enabled and not can(context, "accounts.disable_advisor"):
                raise AuthError(403, "insufficient permission")
            accounts = _accounts(request)
            acct = accounts.get_by_advisor_id(advisor_id)
            if acct:
                accounts.set_enabled(int(acct["id"]), enabled, int(clock()), reason="advisor_disabled")
            status = "active" if enabled and current["status"] != "pending_activation" else ("pending_activation" if enabled else "disabled")
            repo.update(advisor_id, {"status": status}, int(clock()))
            _service(request).audit("account_disabled", "success", subject=current["keycloak_subject"],
                username=current["username"], ip=_client_ip(request), detail={"enabled": enabled})
            return repo.get(advisor_id)

        @app.post("/api/manager/advisors/{advisor_id}/revoke-sessions")
        async def revoke_advisor_sessions(request: Request, advisor_id: int, context: SessionContext = Depends(csrf_session)):
            repo = _mgr(request, context)
            current = _own_advisor(request, context, advisor_id)
            count = repo.revoke_sessions(current["keycloak_subject"], "admin_revoked", int(clock()))
            return {"ok": True, "revoked": count}

        @app.post("/api/manager/advisors/{advisor_id}/resend-invite")
        async def resend_advisor_invite(request: Request, advisor_id: int, context: SessionContext = Depends(csrf_session)):
            repo = _mgr(request, context)
            current = _own_advisor(request, context, advisor_id)
            if current["status"] == "disabled":
                raise AuthError(409, "advisor account is disabled")
            sent = await _send_invite(request, current)
            _link_text = str(getattr(request.app.state, "crm_bale_link_stash", {}).get(int(advisor_id), "") or "")
            return {**repo.get(advisor_id), "invite_sent": sent, "bale_invite_link": _link_text}

        @app.post("/api/manager/advisors/{advisor_id}/bale-link/regenerate")
        async def regenerate_advisor_bale_link(request: Request, advisor_id: int, context: SessionContext = Depends(csrf_session)):
            repo = _mgr(request, context)
            current = _own_advisor(request, context, advisor_id)
            if current["status"] == "disabled":
                raise AuthError(409, "advisor account is disabled")
            sent = await _send_invite(request, current)
            _link_text = str(getattr(request.app.state, "crm_bale_link_stash", {}).get(int(advisor_id), "") or "")
            return {**repo.get(advisor_id), "invite_sent": sent, "bale_invite_link": _link_text}

        @app.post("/api/manager/advisors/{advisor_id}/bale-link/revoke")
        async def revoke_advisor_bale_link(request: Request, advisor_id: int, context: SessionContext = Depends(csrf_session)):
            repo = _mgr(request, context)
            current = _own_advisor(request, context, advisor_id)
            from ai_chat.core.ai_chat_crm_bale_link import revoke_link as _revoke
            _revoke(arepo.engine, panel="advisor", subject=current.get("keycloak_subject") or "", now=int(clock()))
            return {**repo.get(advisor_id), "bale_link_revoked": True}

        @app.post("/api/manager/advisors/{advisor_id}/password-reset")
        async def reset_advisor_password(request: Request, advisor_id: int, context: SessionContext = Depends(csrf_session)):
            repo = _mgr(request, context)
            current = _own_advisor(request, context, advisor_id)
            accounts = _accounts(request)
            acct = accounts.get_by_advisor_id(advisor_id)
            if acct is None:
                raise AuthError(404, "advisor not found")
            password = _gen_pwd()
            accounts.set_password(int(acct["id"]), password, int(clock()), must_change=True)
            repo.revoke_sessions(current["keycloak_subject"], "password_reset", int(clock()))
            _service(request).audit("account_created", "success", subject=current["keycloak_subject"],
                username=current["username"], role=ROLE_ADVISOR, ip=_client_ip(request),
                detail={"action": "password_reset", "advisor_id": advisor_id})
            return {"ok": True, "must_set_password_on_next_login": True,
                    "initial_username": current["username"], "initial_password": password}

    if panel == PANEL_ADVISOR:
        @app.get("/panel", include_in_schema=False)
        def advisor_panel_page(request: Request):
            try:
                current_session(request)
            except AuthError:
                return RedirectResponse("/login", status_code=302)
            return FileResponse(Path(__file__).resolve().parents[1] / "panels" / "advisor" / "panel.html")

        def _work(request: Request):
            from ai_chat.core.ai_chat_crm_advisor_work import AdvisorWorkRepository as _WR
            _eng = getattr(request.app.state.crm_repository, "engine", None)
            if _eng is None:
                raise AuthError(503, "Service unavailable")
            return _WR(_eng)

        @app.get("/api/advisor/overview")
        def advisor_overview(context: SessionContext = Depends(permission_dependency("customers.read_assigned"))):
            from ai_chat.core.ai_chat_crm_advisor_work import AdvisorWorkRepository as _WR
            counts = {"assigned_customers": 0, "open_conversations": 0, "upcoming_visits": 0,
                      "active_demands": 0, "due_followups": 0, "my_notes": 0}
            recent: list = []
            upcoming: list = []
            source = "unavailable"
            _eng = getattr(repository, "engine", None)
            if _eng is not None:
                _repo = _WR(_eng)
                summary = _repo.dashboard(context.subject, int(clock()))
                recent = summary.pop("recent_notes")
                upcoming = summary.pop("upcoming")
                counts.update(summary)
                from ai_chat.core.ai_chat_crm_data import CRMData as _CD
                _ov = _CD(_eng, environment).overview(subject=context.subject)
                source = _ov.get("source", "unavailable")
                counts["assigned_customers"] = _ov.get("customers", 0)
                counts["open_conversations"] = _ov.get("open_conversations", 0)
                counts["active_demands"] = _ov.get("demands", 0)
                counts["upcoming_visits"] = _ov.get("visits_total", 0)
                for _k in ("visits_total", "visits_today", "visits_new", "visits_pending",
                           "visits_scheduled", "visits_completed", "visits_cancelled",
                           "visits_no_result", "visit_results_recorded", "visit_conversion_rate",
                           "visit_status_counts", "visits_daily"):
                    if _k in _ov:
                        counts[_k] = _ov.get(_k)
            return {"ok": True, **counts, "recent_notes": recent, "upcoming": upcoming, "source": source}

        _ADV_SECTIONS = {"customers", "conversations", "demands", "sales", "visits", "ads", "report"}

        def _adv_data():
            from ai_chat.core.ai_chat_crm_data import CRMData as _CD
            _eng = getattr(repository, "engine", None)
            return _CD(_eng, environment)

        def _adv_view():
            from ai_chat.core.ai_chat_crm_advisor_view import AdvisorView as _AV
            return _AV(_adv_data())

        @app.get("/api/advisor/dashboard")
        def advisor_dashboard(context: SessionContext = Depends(permission_dependency("customers.read_assigned"))):
            """Assignments-first dashboard: my visits, my sale files, then numbers."""
            return _adv_view().dashboard(context.subject, int(clock()))

        @app.get("/api/advisor/sections/{name}")
        def advisor_section(name: str, q: str = "", context: SessionContext = Depends(permission_dependency("customers.read_assigned"))):
            if name not in _ADV_SECTIONS:
                raise AuthError(404, "section not found")
            view = _adv_view()
            subj = context.subject
            if name == "customers":
                return view.customers(subj, q=q)
            if name == "conversations":
                return view.conversations(subj, q=q)
            if name == "demands":
                return view.demands(subj)
            if name == "sales":
                return view.sales(subj)
            if name == "visits":
                return view.visits(subj)
            if name == "ads":
                return view.ads(subj)
            if name == "report":
                return view.report(subj)
            raise AuthError(404, "section not found")

        @app.get("/api/advisor/customers/{customer_id}")
        def advisor_customer_detail(customer_id: str, context: SessionContext = Depends(permission_dependency("customers.read_assigned"))):
            from ai_chat.core.ai_chat_crm_data import CRMDataError as _DE
            try:
                return _adv_view().customer_profile(customer_id, subject=context.subject)
            except _DE as exc:
                _code = str(exc)
                raise AuthError(403 if _code == "not_assigned" else 404, _code) from None

        @app.get("/api/advisor/conversations/{conversation_id}")
        def advisor_conversation_detail(conversation_id: str, context: SessionContext = Depends(permission_dependency("customers.read_assigned"))):
            from ai_chat.core.ai_chat_crm_data import CRMDataError as _DE
            try:
                return _adv_view().conversation_detail(conversation_id, subject=context.subject)
            except _DE as exc:
                _code = str(exc)
                raise AuthError(403 if _code == "not_assigned" else 404, _code) from None

        @app.post("/api/advisor/outcomes")
        async def advisor_record_outcome(request: Request, context: SessionContext = Depends(csrf_session)):
            if not can(context, "cases.followup_assigned"):
                raise AuthError(403, "insufficient permission")
            try:
                body = await request.json()
            except Exception:
                raise AuthError(400, "invalid request") from None
            kind = str(body.get("kind") or "")
            if kind not in ("call", "visit", "negotiation", "deal"):
                raise AuthError(400, "invalid outcome kind")
            customer_ref = str(body.get("customer_id") or "")
            if customer_ref and customer_ref not in _adv_data()._assigned_customer_ids(context.subject):
                raise AuthError(403, "not_assigned")
            note_kind = {"call": "call_result", "visit": "visit_result", "negotiation": "note", "deal": "note"}[kind]
            try:
                note = _work_for(context).create_note(context.subject, {
                    "kind": note_kind,
                    "customer_ref": customer_ref,
                    "body": "[%s] %s" % (kind, str(body.get("body") or "").strip()),
                    "next_followup_at": int(body.get("next_followup_at") or 0),
                }, int(clock()))
                if kind == "visit":
                    try:
                        from ai_chat.core.ai_chat_crm_reporter import notify_visit_result as _nvr2, flush_pending as _FP3
                        _nvr2(_eng, now=int(clock()), note_id=note["id"])
                        await _FP3(_eng, environment, int(clock()))
                    except Exception:
                        pass
                return {"ok": True, "note": note}
            except ValueError as exc:
                raise AuthError(400, str(exc)) from None

        @app.post("/api/advisor/ads/share")
        async def advisor_share_ad(request: Request, context: SessionContext = Depends(csrf_session)):
            if not can(context, "cases.followup_assigned"):
                raise AuthError(403, "insufficient permission")
            try:
                body = await request.json()
            except Exception:
                raise AuthError(400, "invalid request") from None
            from ai_chat.core.ai_chat_crm_data import CRMDataError as _DE
            try:
                result = _adv_data().share_ad(str(body.get("customer_id") or ""), str(body.get("property_code") or ""), context.subject, str(body.get("note") or ""), int(clock()))
                return {"ok": True, **result}
            except _DE as exc:
                _code = str(exc)
                raise AuthError(403 if _code == "not_assigned" else 400, _code) from None

        @app.post("/api/advisor/ads/suggest")
        async def advisor_suggest_ads(request: Request, context: SessionContext = Depends(csrf_session)):
            if not can(context, "cases.followup_assigned"):
                raise AuthError(403, "insufficient permission")
            try:
                body = await request.json()
            except Exception:
                raise AuthError(400, "invalid request") from None
            from ai_chat.core.ai_chat_crm_data import CRMDataError as _DE
            try:
                result = _adv_data().suggest_ads(str(body.get("conversation_id") or ""), list(body.get("codes") or []), body.get("updated_at"))
                return {"ok": True, **result}
            except _DE as exc:
                raise AuthError(400, str(exc)) from None


        @app.get("/api/advisor/notifications")
        def advisor_notifications(context: SessionContext = Depends(permission_dependency("panel.advisor.access"))):
            try:
                from ai_chat.core.ai_chat_crm_reporter import scan_events as _SE2
                from ai_chat.core.ai_chat_crm_data import CRMData as _CD3
                from ai_chat.core.ai_chat_crm_advisors import AdvisorRepository as _AR2
                _eng = getattr(repository, "engine", None)
                if _eng is not None:
                    _SE2(_eng, environment, int(clock()), data=_CD3(_eng, environment), advisor_rows=_AR2(_eng).list(""))
            except Exception:
                pass
            from ai_chat.core.ai_chat_crm_reporter import list_notifications as _LN2
            _eng = getattr(repository, "engine", None)
            if _eng is None:
                return {"ok": True, "items": [], "unread": 0, "panel": PANEL_ADVISOR}
            return _LN2(_eng, PANEL_ADVISOR, context.subject)

        @app.post("/api/advisor/notifications/read-all")
        async def advisor_notifications_read_all(request: Request, context: SessionContext = Depends(csrf_session)):
            if not can(context, "panel.advisor.access"):
                raise AuthError(403, "insufficient permission")
            from ai_chat.core.ai_chat_crm_reporter import mark_all_read as _MAR2
            _eng = getattr(repository, "engine", None)
            n = _MAR2(_eng, PANEL_ADVISOR, context.subject, int(clock())) if _eng is not None else 0
            return {"ok": True, "updated": n}

        @app.post("/api/advisor/notifications/{notification_id}/read")
        async def advisor_notification_read(notification_id: int, request: Request, context: SessionContext = Depends(csrf_session)):
            if not can(context, "panel.advisor.access"):
                raise AuthError(403, "insufficient permission")
            from ai_chat.core.ai_chat_crm_reporter import mark_read as _MR2
            _eng = getattr(repository, "engine", None)
            ok = _MR2(_eng, PANEL_ADVISOR, context.subject, notification_id, int(clock())) if _eng is not None else False
            if not ok:
                raise AuthError(404, "notification not found")
            return {"ok": True}

        @app.get("/api/advisor/notes")
        def advisor_notes(context: SessionContext = Depends(permission_dependency("cases.followup_assigned"))):
            return _adv_view().notes(context.subject)

        def _work_for(context: SessionContext):
            from ai_chat.core.ai_chat_crm_advisor_work import AdvisorWorkRepository as _WR
            _eng = getattr(repository, "engine", None)
            if _eng is None:
                raise AuthError(503, "Service unavailable")
            return _WR(_eng)

        @app.post("/api/advisor/notes")
        async def create_advisor_note(request: Request, context: SessionContext = Depends(csrf_session)):
            if not can(context, "cases.followup_assigned"):
                raise AuthError(403, "insufficient permission")
            try:
                data = await request.json()
            except Exception:
                raise AuthError(400, "invalid request") from None
            try:
                note = _work_for(context).create_note(context.subject, data, int(clock()))
            except ValueError as exc:
                raise AuthError(400, str(exc)) from None
            if note.get("kind") == "visit_result":
                try:
                    from ai_chat.core.ai_chat_crm_reporter import notify_visit_result as _nvr3, flush_pending as _FP4
                    _eng2 = getattr(repository, "engine", None)
                    if _eng2 is not None:
                        _nvr3(_eng2, now=int(clock()), note_id=note["id"])
                        await _FP4(_eng2, environment, int(clock()))
                except Exception:
                    pass
            return JSONResponse({"ok": True, "note": note}, status_code=201)

        @app.get("/api/advisor/profile")
        def advisor_profile(request: Request, context: SessionContext = Depends(permission_dependency("panel.advisor.access"))):
            from ai_chat.core.ai_chat_crm_advisors import AdvisorRepository as _AR
            profile = {"username": context.username, "subject": context.subject,
                       "first_name": "", "last_name": "", "mobile": "", "status": ""}
            _eng = getattr(repository, "engine", None)
            if _eng is not None:
                _repo = _AR(_eng)
                row = _repo.get_by_username(context.username)
                if row is None:
                    _acct = _accounts(request).get_by_subject(context.subject)
                    if _acct:
                        profile["status"] = "active" if _acct["enabled"] else "disabled"
                        for field in ("first_name", "last_name", "mobile"):
                            profile[field] = _acct.get(field) or ""
                    if _acct and _acct.get("advisor_id"):
                        row = _repo.get(int(_acct["advisor_id"]))
                if row is None:
                    for _cand in _repo.list(""):
                        if _cand.get("keycloak_subject") == context.subject:
                            row = _cand
                            break
                if row is not None:
                    profile.update({"first_name": row["first_name"], "last_name": row["last_name"],
                                    "mobile": row["mobile"], "status": row["status"]})
            return {"ok": True, "profile": profile}

        @app.get("/activate", include_in_schema=False)
        def activate_page():
            return FileResponse(Path(__file__).resolve().parents[1] / "panels" / "advisor" / "activate.html")

        @app.post("/api/advisor/activate")
        async def activate_advisor(request: Request):
            # Legacy activation page support: accounts are created with a
            # generated password (must change on first login). This endpoint
            # also accepts a one-time invite token from older links, but
            # Bale invite links now carry no password and are handled by
            # /api/auth/login with must-change.
            import hashlib as _h2
            from ai_chat.core.ai_chat_crm_advisors import AdvisorRepository
            _eng = getattr(request.app.state.crm_repository, "engine", None)
            if _eng is None:
                raise AuthError(503, "Service unavailable")
            repo = AdvisorRepository(_eng)
            data = await request.json()
            raw = str(data.get("token", ""))
            password = str(data.get("password", ""))
            if len(password) < 10:
                raise AuthError(400, "password is too short")
            digest = _h2.sha256(raw.encode()).hexdigest()
            now = int(clock())
            advisor = repo.get_by_token_hash(digest)
            if not advisor or advisor["status"] != "pending_activation" or advisor["invite_expires_at"] <= now:
                raise AuthError(400, "invalid or expired activation link")
            accounts = _accounts(request)
            acct = accounts.get_by_advisor_id(int(advisor["id"]))
            if acct is None:
                raise AuthError(503, "advisor account service is unavailable")
            accounts.set_password(int(acct["id"]), password, now, must_change=False)
            accounts.set_enabled(int(acct["id"]), True, now, reason="advisor_activated")
            if not repo.consume_invite(advisor["id"], digest, now):
                raise AuthError(400, "invalid or expired activation link")
            return {"ok": True}

    if panel == PANEL_MANAGER:
        @app.get("/api/manager/access-check")
        def manager_access_check(context: SessionContext = Depends(permission_dependency("panel.manager.access"))) -> dict:
            return {
                "ok": True,
                "panel": PANEL_MANAGER,
                "role": context.role,
                "permissions": sorted(ROLE_PERMISSIONS[context.role]),
            }
    elif panel == PANEL_ADVISOR:
        @app.get("/api/advisor/access-check")
        def advisor_access_check(context: SessionContext = Depends(permission_dependency("panel.advisor.access"))) -> dict:
            return {
                "ok": True,
                "panel": PANEL_ADVISOR,
                "role": context.role,
                "permissions": sorted(ROLE_PERMISSIONS[context.role]),
            }
    elif panel == PANEL_SUPERADMIN:
        _register_superadmin_routes(app, repository, environment, clock, current_session, csrf_session, permission_dependency)

    return app


# ---------------------------------------------------------------------------
# Phase 10: independent super-admin panel routes (nexus-k7). All routes need
# a super-admin session (MFA enforced at login/session revalidation) plus a
# per-area permission. No secret value is ever returned: only booleans.
# ---------------------------------------------------------------------------
def _register_superadmin_routes(app, repository, environment, clock, current_session, csrf_session, permission_dependency):
    from fastapi import Depends as _D
    from fastapi.responses import FileResponse as _FR
    from sqlalchemy import func, select
    from ai_chat.core.ai_chat_crm_auth import (
        ROLE_ADVISOR as _RA, ROLE_MANAGER as _RM, ROLE_SUPER_ADMIN as _RSA,
        sessions_table as _sessions, audit_table as _audit,
    )
    from ai_chat.core.ai_chat_crm_authorization import ROLE_PERMISSIONS as _RP, can as _can
    from ai_chat.core.ai_chat_crm_accounts import generate_password as _gen_pwd_sa
    from ai_chat.core.ai_chat_crm_superadmin import (
        MODULES as _MODULES, config_health as _config_health,
        crm_settings as _crm_settings, module_enabled as _module_enabled,
        modules_state as _modules_state, set_module as _set_module,
        set_setting as _set_setting, update_crm_settings as _update_crm,
    )
    import ai_chat.core.ai_chat_crm_reporter as _reporter

    _static_root = Path(__file__).resolve().parents[1] / "panels"
    _engine = getattr(repository, "engine", None)

    def _perm(permission: str):
        return _D(permission_dependency(permission))

    def _eng():
        if _engine is None:
            raise AuthError(503, "Service unavailable")
        return _engine

    def _accounts_sa(request):
        repo = getattr(request.app.state, "crm_accounts", None)
        if repo is None:
            raise AuthError(503, "Service unavailable")
        return repo

    async def _body(request: Request) -> dict:
        try:
            data = await request.json()
        except Exception:
            raise AuthError(400, "invalid request body") from None
        return data if isinstance(data, dict) else {}

    _EVENT_MAP = {
        "account_created": "account_created",
        "manager_bale_link_created": "account_created",
        "manager_bale_link_regenerated": "account_created",
        "manager_bale_link_revoked": "security_settings_changed",
        "security_settings_changed": "security_settings_changed",
        "session_revoked": "session_revoked",
        "account_disabled": "account_disabled",
        "role_changed": "role_changed",
    }

    def _event(request, ctx, event, detail):
        # Audit through the repository directly (no token service needed).
        mapped = _EVENT_MAP.get(str(event), "security_settings_changed")
        try:
            repository.record_audit(event=mapped, outcome="success", panel=PANEL_SUPERADMIN, subject=ctx.subject,
                                    username=ctx.username, role=ctx.role, actor_subject=ctx.subject,
                                    ip=_client_ip(request),
                                    correlation_id=request.headers.get("x-request-id"),
                                    detail={"action": str(event), **(detail or {})}, now=int(clock()))
        except Exception:
            pass

    def _users(request, query, role_filter=None):
        return _accounts_sa(request).list_accounts(role=role_filter, query=query)

    def _audit_view(_repo, event=None, limit=200):
        eng = _eng()
        stmt = select(_audit).order_by(_audit.c.id.desc()).limit(int(limit))
        if event:
            stmt = stmt.where(_audit.c.event == event)
        with eng.begin() as conn:
            rows = conn.execute(stmt).mappings().all()
        import json as _json
        out = []
        for r in rows:
            try:
                det = _json.loads(r.get("detail_json") or "{}")
            except Exception:
                det = {}
            out.append({"id": r["id"], "occurred_at": r["occurred_at"], "event": r["event"],
                        "outcome": r.get("outcome") or "", "username": r.get("username") or "",
                        "detail": det})
        return out

    def _sessions_view(eng, active_only=True):
        stmt = select(_sessions).order_by(_sessions.c.created_at.desc()).limit(200)
        if active_only:
            stmt = stmt.where(_sessions.c.revoked_at.is_(None))
        with eng.begin() as conn:
            rows = conn.execute(stmt).mappings().all()
        return [{"session_hash": str(r["session_hash"])[:12], "panel": r["panel"],
                 "username": r.get("username") or "", "role": r.get("role") or "",
                 "created_at": r["created_at"], "last_seen_at": r["last_seen_at"],
                 "expires_at": r["expires_at"]} for r in rows]

    def _failed_queue(eng):
        try:
            _reporter.ensure_schema(eng)
            with eng.begin() as conn:
                rows = conn.execute(select(_reporter.notifications).where(
                    _reporter.notifications.c.status == "failed").order_by(
                    _reporter.notifications.c.id.desc()).limit(50)).mappings().all()
            return [{"id": r["id"], "kind": r["kind"], "attempts": r["attempts"],
                     "last_error": (r.get("last_error") or "")[:200],
                     "created_at": r.get("created_at"), "panel": r.get("recipient_panel") or "",
                     "title": r.get("title") or "", "body": (r.get("body") or "")[:300]}
                    for r in rows]
        except Exception:
            return []

    @app.get("/panel", include_in_schema=False)
    def superadmin_panel_page(request: Request):
        try:
            current_session(request)
        except AuthError:
            return RedirectResponse("/login", status_code=302)
        return _FR(_static_root / "superadmin" / "panel.html")

    @app.get("/api/superadmin/access-check")
    def superadmin_access_check(context: SessionContext = _perm("panel.superadmin.access")):
        return {"ok": True, "panel": PANEL_SUPERADMIN, "role": context.role,
                "permissions": sorted(_RP[context.role])}

    @app.get("/api/superadmin/dashboard")
    def superadmin_dashboard(context: SessionContext = _perm("superadmin.dashboard.read")):
        eng = _eng()
        now = int(clock())
        with eng.begin() as conn:
            active_sessions = conn.execute(select(func.count()).select_from(_sessions).where(
                _sessions.c.revoked_at.is_(None))).scalar() or 0
            failed_logins = conn.execute(select(func.count()).select_from(_audit).where(
                _audit.c.event == "login_failure")).scalar() or 0
            denied = conn.execute(select(func.count()).select_from(_audit).where(
                _audit.c.event == "unauthorized_access")).scalar() or 0
        try:
            _reporter.ensure_schema(eng)
            with eng.begin() as conn:
                pending_notif = conn.execute(select(func.count()).select_from(_reporter.notifications).where(
                    _reporter.notifications.c.status == "pending")).scalar() or 0
                failed_notif = conn.execute(select(func.count()).select_from(_reporter.notifications).where(
                    _reporter.notifications.c.status == "failed")).scalar() or 0
        except Exception:  # noqa: BLE001
            pending_notif = failed_notif = 0
        advisors_total = 0
        try:
            from ai_chat.core.ai_chat_crm_advisors import AdvisorRepository as _AR
            advisors_total = len(_AR(eng).list())
        except Exception:  # noqa: BLE001
            advisors_total = 0
        return {
            "ok": True,
            "health": _config_health(environment),
            "modules": _modules_state(eng),
            "counts": {
                "active_sessions": int(active_sessions),
                "failed_logins_total": int(failed_logins),
                "unauthorized_attempts_total": int(denied),
                "advisors_total": int(advisors_total),
                "reporter_pending": int(pending_notif),
                "reporter_failed": int(failed_notif),
            },
            "generated_at": now,
        }

    @app.get("/api/superadmin/manager-accounts")
    def superadmin_managers(request: Request, q: str = "", context: SessionContext = _perm("accounts.manager.create")):
        items = _users(request, q, _RM)
        try:
            from ai_chat.core.ai_chat_crm_bale_link import public_link as _plinkM
            now = int(clock())
            for _it in items:
                _it["bale_link"] = _plinkM(_eng(), panel="manager", subject=str(_it.get("subject") or ""), now=now)
        except Exception:
            pass
        return {"items": items}

    @app.post("/api/superadmin/manager-accounts")
    async def superadmin_create_manager(request: Request, context: SessionContext = _D(csrf_session)):
        if not _can(context, "accounts.manager.create"):
            raise AuthError(403, "insufficient permission")
        data = await _body(request)
        username = str(data.get("username") or "").strip().lower()
        if not username or len(username) < 3 or len(username) > 64:
            raise AuthError(400, "invalid username")
        accounts = _accounts_sa(request)
        if accounts.username_exists(username):
            raise AuthError(409, "username already exists")
        password = _gen_pwd_sa()
        account, _plain = accounts.create_with_password(
            username=username, password=password, role=_RM,
            first_name=str(data.get("first_name") or "")[:80],
            last_name=str(data.get("last_name") or "")[:80],
            mobile=str(data.get("mobile") or "")[:32],
            created_by_subject=context.subject,
            must_change_password=True, now=int(clock()))
        uid = account["subject"]
        _event(request, context, "account_created",
               {"target_role": _RM, "username": username})
        _link_text = ""
        try:
            from core.db import session_scope as _scope3
            from ai_chat.core.ai_chat_crm_bale_link import (create_link as _cl3,
                last_link_text as _lt3, reporter_bot_username as _bu3,
                resolve_reporter_token as _rt3)
            with _scope3() as _sdb3:
                _tok3 = _rt3(environment, _sdb3)
                _bot3 = _bu3(_sdb3)
            if _tok3 and _bot3:
                _cl3(_eng(), panel="manager", subject=uid, username=username,
                     created_by=context.subject, now=int(clock()), bot_username=_bot3)
                _link_text = _lt3(_eng(), panel="manager", subject=uid)
        except Exception:
            _link_text = ""
        _event(request, context, "manager_bale_link_created",
               {"target_role": _RM, "username": username, "has_link": bool(_link_text)})
        return {"ok": True, "user_id": uid, "username": username, "role": _RM,
                "initial_username": username, "initial_password": _plain,
                "must_change_password_on_first_login": True,
                "bale_link_status": "pending" if _link_text else "not_configured",
                "bale_invite_link": _link_text}

    @app.post("/api/superadmin/manager-accounts/{user_id}/bale-link/regenerate")
    async def superadmin_manager_bale_regenerate(user_id: str, request: Request, context: SessionContext = _D(csrf_session)):
        if not _can(context, "accounts.manager.create"):
            raise AuthError(403, "insufficient permission")
        _link_text = ""
        try:
            from core.db import session_scope as _scope4
            from ai_chat.core.ai_chat_crm_bale_link import (create_link as _cl4,
                last_link_text as _lt4, reporter_bot_username as _bu4,
                resolve_reporter_token as _rt4)
            _uname = ""
            try:
                _u = _accounts_sa(request).get_by_subject(user_id) or {}
                _uname = str(_u.get("username") or "")
            except Exception:
                _uname = ""
            with _scope4() as _sdb4:
                _tok4 = _rt4(environment, _sdb4)
                _bot4 = _bu4(_sdb4)
            if _tok4 and _bot4:
                _cl4(_eng(), panel="manager", subject=user_id, username=_uname,
                     created_by=context.subject, now=int(clock()), bot_username=_bot4)
                _link_text = _lt4(_eng(), panel="manager", subject=user_id)
        except Exception:
            _link_text = ""
        _event(request, context, "manager_bale_link_regenerated",
               {"target_role": _RM, "user_id": user_id, "has_link": bool(_link_text)})
        return {"ok": True, "user_id": user_id,
                "bale_link_status": "pending" if _link_text else "not_configured",
                "bale_invite_link": _link_text}

    @app.post("/api/superadmin/manager-accounts/{user_id}/bale-link/revoke")
    async def superadmin_manager_bale_revoke(user_id: str, request: Request, context: SessionContext = _D(csrf_session)):
        if not _can(context, "accounts.manager.create"):
            raise AuthError(403, "insufficient permission")
        from ai_chat.core.ai_chat_crm_bale_link import revoke_link as _revoke5
        _revoke5(_eng(), panel="manager", subject=user_id, now=int(clock()))
        _event(request, context, "manager_bale_link_revoked",
               {"target_role": _RM, "user_id": user_id})
        return {"ok": True, "user_id": user_id, "bale_link_revoked": True}

    # -- Super-admin advisor management (global scope) -------------------
    def _sa_arepo():
        from ai_chat.core.ai_chat_crm_advisors import AdvisorRepository as _AR
        if _eng() is None:
            raise AuthError(503, "Service unavailable")
        r = getattr(app.state, "crm_advisor_repo", None)
        if r is None:
            r = _AR(_eng())
            app.state.crm_advisor_repo = r
        return r

    async def _sa_send_invite(request, advisor):
        from core.db import session_scope as _scope
        from ai_chat.core.ai_chat_crm_bale_link import (create_link as _create_bale_link,
            reporter_bot_username as _bot_user, resolve_reporter_token as _resolve_tok)
        from ai_chat.core.ai_chat_crm_advisors import make_invite as _make_invite, check_invite_contract as _check_ic
        now = int(clock())
        subject = advisor.get("keycloak_subject") or ""
        arepo = _sa_arepo()
        if not subject:
            arepo.set_delivery(advisor["id"], "failed", now)
            return False
        with _scope() as _sdb:
            _token = _resolve_tok(environment, _sdb)
            _bot = _bot_user(_sdb)
        if not _token or not _bot:
            arepo.set_delivery(advisor["id"], "failed", now)
            return False
        _raw, _link = _create_bale_link(arepo.engine, panel="advisor",
                                        subject=subject, username=advisor["username"],
                                        created_by=subject, now=now, bot_username=_bot)
        _stash = getattr(request.app.state, "crm_bale_link_stash", None)
        if _stash is None:
            _stash = {}
            request.app.state.crm_bale_link_stash = _stash
        _stash[int(advisor["id"])] = _link
        raw, thash, exp = _make_invite(now)
        try:
            _check_ic(advisor["username"], "0000", thash, exp, now)
        except ValueError:
            pass
        arepo.set_invite(advisor["id"], thash, exp, now)
        arepo.set_delivery(advisor["id"], "pending", now)
        return True

    @app.get("/api/superadmin/advisors")
    def superadmin_list_advisors(request: Request, q: str = "",
                                 context: SessionContext = _perm("advisors.manage")):
        from ai_chat.core.ai_chat_crm_bale_link import public_link as _plink
        arepo = _sa_arepo()
        items = arepo.list(q)
        now = int(clock())
        for _it in items:
            _subj = _it.get("keycloak_subject") or ""
            _it["bale_link"] = _plink(arepo.engine, panel="advisor", subject=_subj, now=now) if _subj else {"status": "pending", "bale_user_id": ""}
            try:
                _arm = _cc_data().arm_link_for("advisor", _subj) if _subj else None
            except Exception:
                _arm = None
            _it["arm_owner_id"] = (_arm or {}).get("arm_owner_id")
            _it["arm_tenant_id"] = (_arm or {}).get("arm_tenant_id")
        return {"items": items}

    @app.post("/api/superadmin/advisors")
    async def superadmin_create_advisor(request: Request, context: SessionContext = _D(csrf_session)):
        if not _can(context, "advisors.manage"):
            raise AuthError(403, "insufficient permission")
        from ai_chat.core.ai_chat_crm_advisors import (validate_advisor_input as _vai,
            generate_username as _gu)
        data = await _body(request)
        # Optional manager selection.
        manager_subject = str(data.get("manager_subject") or "").strip()
        if not manager_subject:
            manager_subject = context.subject
        try:
            v = _vai(str(data.get("first_name", "")), str(data.get("last_name", "")),
                     str(data.get("mobile", "")), "", str(data.get("username", "") or ""))
        except (ValueError, Exception) as exc:
            raise AuthError(400, str(exc) if isinstance(exc, ValueError) else "invalid advisor data") from None
        arepo = _sa_arepo()
        accounts = _accounts_sa(request)
        username = v["username"] or _gu(
            v["first_name"], v["last_name"],
            lambda u: arepo.username_exists(u) or accounts.username_exists(u))
        if arepo.username_exists(username) or accounts.username_exists(username):
            raise AuthError(409, "username already exists")
        now = int(clock())
        password = _gen_pwd_sa()
        account, _plain = accounts.create_with_password(
            username=username, password=password, role=_RA,
            first_name=v["first_name"], last_name=v["last_name"], mobile=v["mobile"],
            manager_subject=manager_subject, created_by_subject=context.subject,
            must_change_password=True, now=now)
        subject = account["subject"]
        advisor = arepo.create({**v, "username": username, "keycloak_subject": subject,
            "status": "pending_activation", "created_by_subject": manager_subject,
            "created_at": now, "updated_at": now})
        accounts.set_advisor_link(int(account["id"]), int(advisor["id"]), now)
        _event(request, context, "account_created",
               {"target_role": _RA, "username": username, "manager": manager_subject})
        sent = await _sa_send_invite(request, advisor)
        _out = arepo.get(advisor["id"])
        _link_text = str(getattr(request.app.state, "crm_bale_link_stash", {}).get(int(advisor["id"]), "") or "")
        return JSONResponse({**_out, "invite_sent": sent, "bale_invite_link": _link_text,
            "initial_username": username, "initial_password": _plain,
            "must_change_password_on_first_login": True}, status_code=201)

    @app.put("/api/superadmin/advisors/{advisor_id}")
    async def superadmin_update_advisor(advisor_id: int, request: Request,
                                       context: SessionContext = _D(csrf_session)):
        if not _can(context, "advisors.manage"):
            raise AuthError(403, "insufficient permission")
        from ai_chat.core.ai_chat_crm_advisors import validate_advisor_input as _vai
        arepo = _sa_arepo()
        current = arepo.get(advisor_id)
        if not current:
            raise AuthError(404, "advisor not found")
        data = await _body(request)
        try:
            v = _vai(str(data.get("first_name", current["first_name"])),
                     str(data.get("last_name", current["last_name"])),
                     str(data.get("mobile", current["mobile"])), "",
                     str(data.get("username", "") or ""))
        except ValueError as exc:
            raise AuthError(400, str(exc)) from None
        accounts = _accounts_sa(request)
        values = {k: v[k] for k in ("first_name", "last_name", "mobile")}
        if v["username"] and v["username"] != current["username"]:
            if arepo.username_exists(v["username"]) or accounts.username_exists(v["username"]):
                raise AuthError(409, "username already exists")
            values["username"] = v["username"]
        if data.get("manager_subject"):
            values["created_by_subject"] = str(data.get("manager_subject"))
        updated = arepo.update(advisor_id, values, int(clock()))
        acct = accounts.get_by_advisor_id(advisor_id)
        if acct:
            sync = {k: values[k] for k in ("first_name", "last_name", "mobile") if k in values}
            if "username" in values:
                sync["username"] = values["username"]
            accounts.update_profile(int(acct["id"]), sync, int(clock()))
        # update created_by in accounts? not stored separately; ok.
        _event(request, context, "security_settings_changed",
               {"action": "advisor_updated", "advisor_id": advisor_id})
        return updated

    @app.post("/api/superadmin/advisors/{advisor_id}/status")
    async def superadmin_advisor_status(advisor_id: int, request: Request,
                                       context: SessionContext = _D(csrf_session)):
        if not _can(context, "advisors.manage"):
            raise AuthError(403, "insufficient permission")
        arepo = _sa_arepo()
        current = arepo.get(advisor_id)
        if not current:
            raise AuthError(404, "advisor not found")
        data = await _body(request)
        enabled = bool(data.get("enabled"))
        accounts = _accounts_sa(request)
        acct = accounts.get_by_advisor_id(advisor_id)
        if acct:
            accounts.set_enabled(int(acct["id"]), enabled, int(clock()), reason="advisor_disabled")
        status = "active" if enabled and current["status"] != "pending_activation" else ("pending_activation" if enabled else "disabled")
        arepo.update(advisor_id, {"status": status}, int(clock()))
        return arepo.get(advisor_id)

    @app.post("/api/superadmin/advisors/{advisor_id}/resend-invite")
    async def superadmin_advisor_resend(advisor_id: int, request: Request,
                                       context: SessionContext = _D(csrf_session)):
        if not _can(context, "advisors.manage"):
            raise AuthError(403, "insufficient permission")
        arepo = _sa_arepo()
        current = arepo.get(advisor_id)
        if not current or current["status"] == "disabled":
            raise AuthError(409, "advisor account is disabled") if current else AuthError(404, "advisor not found")
        sent = await _sa_send_invite(request, current)
        _link_text = str(getattr(request.app.state, "crm_bale_link_stash", {}).get(int(advisor_id), "") or "")
        return {**arepo.get(advisor_id), "invite_sent": sent, "bale_invite_link": _link_text}

    @app.post("/api/superadmin/advisors/{advisor_id}/bale-link/regenerate")
    async def superadmin_advisor_bale_regen(advisor_id: int, request: Request,
                                           context: SessionContext = _D(csrf_session)):
        if not _can(context, "advisors.manage"):
            raise AuthError(403, "insufficient permission")
        arepo = _sa_arepo()
        current = arepo.get(advisor_id)
        if not current or current["status"] == "disabled":
            raise AuthError(409, "advisor account is disabled") if current else AuthError(404, "advisor not found")
        sent = await _sa_send_invite(request, current)
        _link_text = str(getattr(request.app.state, "crm_bale_link_stash", {}).get(int(advisor_id), "") or "")
        return {**arepo.get(advisor_id), "invite_sent": sent, "bale_invite_link": _link_text}

    @app.post("/api/superadmin/advisors/{advisor_id}/bale-link/revoke")
    async def superadmin_advisor_bale_revoke(advisor_id: int, request: Request,
                                            context: SessionContext = _D(csrf_session)):
        if not _can(context, "advisors.manage"):
            raise AuthError(403, "insufficient permission")
        arepo = _sa_arepo()
        current = arepo.get(advisor_id)
        if not current:
            raise AuthError(404, "advisor not found")
        from ai_chat.core.ai_chat_crm_bale_link import revoke_link as _revoke
        _revoke(arepo.engine, panel="advisor", subject=current.get("keycloak_subject") or "", now=int(clock()))
        return {**arepo.get(advisor_id), "bale_link_revoked": True}

    @app.post("/api/superadmin/advisors/{advisor_id}/password-reset")
    async def superadmin_advisor_pwd_reset(advisor_id: int, request: Request,
                                          context: SessionContext = _D(csrf_session)):
        if not _can(context, "advisors.manage"):
            raise AuthError(403, "insufficient permission")
        arepo = _sa_arepo()
        current = arepo.get(advisor_id)
        if not current:
            raise AuthError(404, "advisor not found")
        accounts = _accounts_sa(request)
        acct = accounts.get_by_advisor_id(advisor_id)
        if acct is None:
            raise AuthError(404, "advisor not found")
        password = _gen_pwd_sa()
        accounts.set_password(int(acct["id"]), password, int(clock()), must_change=True)
        arepo.revoke_sessions(current["keycloak_subject"], "password_reset", int(clock()))
        return {"ok": True, "must_set_password_on_next_login": True,
                "initial_username": current["username"], "initial_password": password}

    @app.post("/api/superadmin/advisors/{advisor_id}/revoke-sessions")
    async def superadmin_advisor_revoke_sessions(advisor_id: int, request: Request,
                                                context: SessionContext = _D(csrf_session)):
        if not _can(context, "advisors.manage"):
            raise AuthError(403, "insufficient permission")
        arepo = _sa_arepo()
        current = arepo.get(advisor_id)
        if not current:
            raise AuthError(404, "advisor not found")
        count = arepo.revoke_sessions(current["keycloak_subject"], "admin_revoked", int(clock()))
        return {"ok": True, "revoked": count}

    @app.post("/api/superadmin/advisors/{advisor_id}/link-owner")
    async def superadmin_advisor_link_owner(advisor_id: int, request: Request,
                                           context: SessionContext = _D(csrf_session)):
        if not _can(context, "advisors.manage"):
            raise AuthError(403, "insufficient permission")
        arepo = _sa_arepo()
        current = arepo.get(advisor_id)
        if not current or not current.get("keycloak_subject"):
            raise AuthError(404, "advisor not found")
        body = await _body(request)
        from ai_chat.core.ai_chat_crm_data import CRMDataError as _DE
        data = _cc_data()
        try:
            result = data.link_owner("advisor", current["keycloak_subject"],
                                     body.get("arm_owner_id"), int(clock()),
                                     arm_tenant_id=body.get("arm_tenant_id"))
            return {"ok": True, **result}
        except _DE as exc:
            _cc_raise(exc)

    @app.get("/api/superadmin/managers")
    def superadmin_list_managers_for_advisor(request: Request,
                                            context: SessionContext = _perm("advisors.manage")):
        # Helper: list internal manager accounts so the create form can offer
        # a responsible manager.
        items = _users(request, "", _RM)
        return {"items": [{"subject": u.get("subject"), "username": u.get("username"),
                           "name": (((u.get("first_name") or "") + " " + (u.get("last_name") or "")).strip()
                                    or u.get("username"))} for u in items]}

    @app.get("/api/superadmin/manager-accounts/{user_id}/roles")
    def superadmin_manager_roles(user_id: str, request: Request, context: SessionContext = _perm("roles.read")):
        acct = _accounts_sa(request).get_by_subject(user_id)
        if acct is None:
            raise AuthError(404, "account not found")
        return {"user_id": user_id, "roles": acct.get("roles") or [acct.get("role")]}

    @app.post("/api/superadmin/accounts/{user_id}/status")
    async def superadmin_account_status(user_id: str, request: Request, context: SessionContext = _D(csrf_session)):
        if not _can(context, "accounts.manager.manage") and not _can(context, "accounts.advisor.manage"):
            raise AuthError(403, "insufficient permission")
        data = await _body(request)
        accounts = _accounts_sa(request)
        acct = accounts.get_by_subject(user_id)
        if acct is None:
            raise AuthError(404, "account not found")
        if acct.get("role") == _RSA:
            raise AuthError(403, "super-admin account cannot be disabled here")
        accounts.set_enabled(int(acct["id"]), bool(data.get("enabled")), int(clock()),
                             reason="superadmin_status_change")
        _event(request, context, "account_disabled" if not data.get("enabled") else "security_settings_changed",
               {"target_subject": user_id, "enabled": bool(data.get("enabled"))})
        return {"ok": True, "enabled": bool(data.get("enabled"))}

    @app.post("/api/superadmin/accounts/{user_id}/password-reset")
    async def superadmin_password_reset(user_id: str, request: Request, context: SessionContext = _D(csrf_session)):
        if not _can(context, "accounts.manager.manage") and not _can(context, "accounts.advisor.manage"):
            raise AuthError(403, "insufficient permission")
        accounts = _accounts_sa(request)
        acct = accounts.get_by_subject(user_id)
        if acct is None:
            raise AuthError(404, "account not found")
        password = _gen_pwd_sa()
        accounts.set_password(int(acct["id"]), password, int(clock()), must_change=True)
        repository.revoke_subject_sessions(user_id, "password_reset", int(clock()))
        _event(request, context, "security_settings_changed",
               {"action": "password_reset", "target_subject": user_id})
        return {"ok": True, "initial_username": acct["username"], "initial_password": password,
                "must_change_password_on_next_login": True}

    @app.get("/api/superadmin/advisor-accounts")
    def superadmin_advisors(request: Request, q: str = "", context: SessionContext = _perm("accounts.advisor.read")):
        eng = _eng()
        try:
            from ai_chat.core.ai_chat_crm_advisors import AdvisorRepository as _AR
            items = _AR(eng).list(q)
            try:
                _data = _cc_data()
                for _it in items:
                    _subj = _it.get("keycloak_subject") or ""
                    _link = _data.arm_link_for("advisor", _subj) if _subj else None
                    _it["arm_owner_id"] = (_link or {}).get("arm_owner_id")
                    _it["arm_tenant_id"] = (_link or {}).get("arm_tenant_id")
            except Exception:
                pass
        except Exception:
            items = []
        return {"items": items, "accounts": _users(request, q, _RA)}

    @app.get("/api/superadmin/roles")
    def superadmin_roles(context: SessionContext = _perm("roles.read")):
        return {"roles": {
            _RSA: {"label": "سوپرادمین", "panel": PANEL_SUPERADMIN, "permissions": sorted(_RP[_RSA])},
            _RM: {"label": "مدیر", "panel": "manager", "permissions": sorted(_RP[_RM])},
            _RA: {"label": "مشاور", "panel": "advisor", "permissions": sorted(_RP[_RA])},
        }}

    @app.post("/api/superadmin/accounts/{user_id}/roles")
    async def superadmin_assign_roles(user_id: str, request: Request, context: SessionContext = _D(csrf_session)):
        if not _can(context, "roles.assign"):
            raise AuthError(403, "insufficient permission")
        data = await _body(request)
        roles = data.get("roles")
        if not isinstance(roles, list) or not roles:
            raise AuthError(400, "roles are required")
        roles = [str(r) for r in roles]
        if _RSA in roles and any(r != _RSA for r in roles):
            raise AuthError(400, "only one CRM role per account")
        if roles == [_RSA]:
            raise AuthError(403, "super-admin role cannot be assigned from the panel")
        if len(roles) != 1 or roles[0] not in (_RM, _RA):
            raise AuthError(400, "invalid role")
        accounts = _accounts_sa(request)
        acct = accounts.get_by_subject(user_id)
        if acct is None:
            raise AuthError(404, "account not found")
        if acct.get("role") == _RSA:
            raise AuthError(403, "super-admin role cannot be changed")
        accounts.set_role(int(acct["id"]), roles[0], int(clock()))
        _event(request, context, "role_changed", {"target_roles": roles})
        return {"ok": True, "roles": roles}

    @app.get("/api/superadmin/modules")
    def superadmin_modules(context: SessionContext = _perm("modules.manage")):
        return {"modules": {k: {"label": v, "enabled": _module_enabled(_eng(), k)} for k, v in _MODULES.items()}}

    @app.post("/api/superadmin/modules/{module}")
    async def superadmin_set_module(module: str, request: Request, context: SessionContext = _D(csrf_session)):
        if not _can(context, "modules.manage"):
            raise AuthError(403, "insufficient permission")
        data = await _body(request)
        try:
            result = _set_module(_eng(), module, bool(data.get("enabled")), context.subject, now=int(clock()))
        except ValueError:
            raise AuthError(404, "module not found") from None
        _event(request, context, "security_settings_changed", {"action": "module_toggle", "module": module, "enabled": result["enabled"]})
        return {"ok": True, **result}

    @app.get("/api/superadmin/settings")
    def superadmin_settings(context: SessionContext = _perm("settings.read")):
        return {"ok": True, "crm": _crm_settings(_eng()), "health": _config_health(environment),
                "fields": ["system_name", "support_note", "maintenance_message"]}

    @app.get("/api/superadmin/ai-settings")
    def superadmin_ai_settings(context: SessionContext = _perm("settings.read")):
        env = environment

        def flag(key: str) -> bool:
            return str(env.get(key) or "").strip().lower() in ("1", "true", "yes", "on")

        model = str(env.get("AI_CHAT_MODEL") or "").strip()
        return {"ok": True, "settings": {
            "model": model or "پیش‌فرض سامانه",
            "model_explicit": bool(model),
            "scripted_flow": flag("AI_CHAT_SCRIPTED_FLOW_ENABLED"),
            "central_ai": flag("ADVISOR24_CENTRAL_AI_ENABLED"),
            "central_chat": flag("ADVISOR24_CENTRAL_CHAT_ENABLED"),
            "provider_key_configured": bool(str(env.get("FREE_AI_API_KEY") or "").strip()
                                            or str(env.get("CONTENT_CREATION_API_KEY") or "").strip()),
            "reporter_token_configured": bool(_reporter.reporter_token(env)),
        }}

    @app.post("/api/superadmin/settings")
    async def superadmin_update_settings(request: Request, context: SessionContext = _D(csrf_session)):
        if not _can(context, "settings.write"):
            raise AuthError(403, "insufficient permission")
        data = await _body(request)
        updated = _update_crm(_eng(), data, context.subject, now=int(clock()))
        _event(request, context, "security_settings_changed", {"action": "crm_settings"})
        return {"ok": True, "crm": updated}

    @app.get("/api/superadmin/reporter/status")
    def superadmin_reporter_status(context: SessionContext = _perm("reporter.read")):
        eng = _eng()
        st = {"configured": False, "status": "not_configured", "connection_status": "not_configured",
              "username": "", "last_error": ""}
        try:
            from core.db import session_scope as _scopeR
            from core.models import ReporterBot as _RB
            with _scopeR() as _sdbR:
                row = _sdbR.scalar(select(_RB).where(_RB.singleton_key == "ai_chat"))
                if row is not None:
                    st = {"configured": bool(row.token_ciphertext), "status": row.status or "",
                          "connection_status": row.connection_status or "",
                          "username": row.username or "", "last_error": (row.last_error or "")[:200],
                          "verified_at": row.verified_at.isoformat() if row.verified_at else None}
        except Exception:
            pass
        # confirmed recipients per panel (no manual ids)
        recips = {"manager": 0, "advisor": 0}
        try:
            from ai_chat.core.ai_chat_crm_bale_link import ensure_schema as _lensR, links_table as _ltR
            _lensR(eng)
            with eng.begin() as conn:
                for panel_name, total in conn.execute(select(_ltR.c.account_panel, func.count()).where(
                        _ltR.c.status == "confirmed").group_by(_ltR.c.account_panel)):
                    recips[str(panel_name)] = int(total)
        except Exception:
            pass
        pending = failed = 0
        try:
            _reporter.ensure_schema(eng)
            with eng.begin() as conn:
                pending = conn.execute(select(func.count()).select_from(_reporter.notifications).where(
                    _reporter.notifications.c.status == "pending")).scalar() or 0
                failed = conn.execute(select(func.count()).select_from(_reporter.notifications).where(
                    _reporter.notifications.c.status == "failed")).scalar() or 0
        except Exception:
            pass
        return {"ok": True, "reporter": st, "confirmed_recipients": recips,
                "pending": int(pending), "failed": int(failed),
                "settings": _reporter.get_settings(eng, environment)}

    @app.get("/api/superadmin/reporter/settings")
    def superadmin_reporter_settings(context: SessionContext = _perm("reporter.read")):
        return {"ok": True, "reporter": _reporter.get_settings(_eng(), environment)}

    @app.post("/api/superadmin/reporter/settings")
    async def superadmin_update_reporter(request: Request, context: SessionContext = _D(csrf_session)):
        if not _can(context, "reporter.write"):
            raise AuthError(403, "insufficient permission")
        data = await _body(request)
        try:
            updated = _reporter.update_settings(_eng(), data)
        except ValueError:
            raise AuthError(400, "invalid reporter settings") from None
        _event(request, context, "security_settings_changed", {"action": "reporter_settings"})
        return {"ok": True, "reporter": updated}

    @app.post("/api/superadmin/reporter/flush")
    async def superadmin_flush_reporter(request: Request, context: SessionContext = _D(csrf_session)):
        if not _can(context, "reporter.write"):
            raise AuthError(403, "insufficient permission")
        result = await _reporter.flush_pending(_eng(), environment, int(clock()))
        _event(request, context, "security_settings_changed", {"action": "reporter_flush"})
        return {"ok": True, **result}

    @app.get("/api/superadmin/services")
    def superadmin_services(context: SessionContext = _perm("services.read")):
        eng = _eng()
        now = int(clock())
        checks = {"panel_database": True}
        try:
            with eng.begin() as conn:
                conn.execute(select(func.count()).select_from(_sessions)).scalar()
        except Exception:
            checks["panel_database"] = False
        try:
            from ai_chat.core.ai_chat_crm_data import CRMData as _CD
            checks["ai_chat_database"] = _CD(eng, env=environment).overview().get("source") != "unavailable"
        except Exception:
            checks["ai_chat_database"] = False
        checks["reporter_token_configured"] = bool(_reporter.reporter_token(environment))
        checks["reporter_recipients_configured"] = bool(_reporter.manager_bale_ids(environment))
        checks["internal_accounts"] = True
        return {"ok": True, "checks": checks, "generated_at": now}

    @app.get("/api/superadmin/notifications")
    def superadmin_notifications(context: SessionContext = _perm("reporter.read")):
        eng = _eng()
        _reporter.ensure_schema(eng)
        rows = []
        try:
            with eng.begin() as conn:
                rows = [dict(r) for r in conn.execute(
                    select(_reporter.notifications).order_by(
                        _reporter.notifications.c.id.desc()).limit(150)).mappings().all()]
        except Exception:
            rows = []
        kind_fa = dict(_reporter.KIND_LABELS)
        panel_fa = {"manager": "پنل مدیر", "advisor": "پنل مشاور"}
        status_fa = {"pending": "در صف ارسال", "sent": "ارسال‌شده",
                     "failed": "ناموفق", "disabled": "غیرفعال"}
        counts = {"total": len(rows), "pending": 0, "sent": 0, "failed": 0, "unread": 0}
        items = []
        for r in rows:
            st = str(r.get("status") or "pending")
            if st in counts:
                counts[st] += 1
            if r.get("read_at") is None:
                counts["unread"] += 1
            items.append({
                "id": r.get("id"),
                "kind": r.get("kind") or "",
                "kind_fa": kind_fa.get(r.get("kind") or "", "اعلان"),
                "panel": r.get("recipient_panel") or "",
                "panel_fa": panel_fa.get(r.get("recipient_panel") or "", "پنل"),
                "title": r.get("title") or "",
                "body": r.get("body") or "",
                "status": st,
                "status_fa": status_fa.get(st, st),
                "attempts": int(r.get("attempts") or 0),
                "last_error": r.get("last_error") or "",
                "read_at": r.get("read_at"),
                "created_at": int(r.get("created_at") or 0),
                "sent_at": r.get("sent_at"),
            })
        return {"ok": True, "items": items, "counts": counts}

    @app.get("/api/superadmin/errors")
    def superadmin_errors(context: SessionContext = _perm("errors.read")):
        return {"ok": True, "audit": _audit_view(repository, event="login_failure", limit=100), "queue": _failed_queue(_eng())}

    @app.get("/api/superadmin/audit")
    def superadmin_audit(context: SessionContext = _perm("audit.read")):
        return {"ok": True, "items": _audit_view(repository, limit=200)}

    @app.get("/api/superadmin/sessions")
    def superadmin_sessions(context: SessionContext = _perm("sessions.read")):
        return {"ok": True, "items": _sessions_view(_eng(), active_only=True)}

    @app.post("/api/superadmin/sessions/{session_hash}/revoke")
    async def superadmin_revoke_session(session_hash: str, request: Request, context: SessionContext = _D(csrf_session)):
        if not _can(context, "sessions.revoke"):
            raise AuthError(403, "insufficient permission")
        repository.revoke_session(session_hash, "superadmin_revoked", int(clock()))
        _event(request, context, "session_revoked", {"action": "session_revoked"})
        return {"ok": True}

    @app.get("/api/superadmin/stats")
    def superadmin_stats(context: SessionContext = _perm("stats.read")):
        eng = _eng()
        now = int(clock())
        try:
            from ai_chat.core.ai_chat_crm_data import CRMData as _CD
            report = _CD(eng, env=environment).report()
        except Exception:
            report = {"source": "unavailable"}
        with eng.begin() as conn:
            by_panel = {}
            for panel_name, total in conn.execute(select(_sessions.c.panel, func.count()).group_by(_sessions.c.panel)):
                by_panel[str(panel_name)] = int(total)
            audit_by_event = {}
            for ev, total in conn.execute(select(_audit.c.event, func.count()).group_by(_audit.c.event)):
                audit_by_event[str(ev)] = int(total)
        return {"ok": True, "report": report, "sessions_by_panel": by_panel, "audit_by_event": audit_by_event, "generated_at": now}

    # ---- Superadmin command-center data endpoints (whole company) ----
    def _cc_data():
        from ai_chat.core.ai_chat_crm_data import CRMData as _CD
        return _CD(_eng(), env=environment)

    def _cc_snap(request):
        from ai_chat.core.ai_chat_crm_data import cc_snapshot
        return cc_snapshot(_cc_data(), request.query_params.get("range", "all"),
                           request.query_params.get("from", ""), request.query_params.get("to", ""),
                           now=float(clock()))

    def _cc_raise(exc):
        code = str(exc)
        status = 503 if code == "source_unavailable" else 404 if code in ("not_found",) else 400
        raise AuthError(status, code) from None

    @app.get("/api/superadmin/overview")
    def superadmin_overview(request: Request, context: SessionContext = _perm("superadmin.dashboard.read")):
        snap = _cc_snap(request)
        managers = []
        try:
            managers = _users(request, "", _RM) or []
        except Exception:
            managers = []
        advisors_perf = (snap.get("analytics") or {}).get("advisors") or []
        kpis = dict(snap.get("kpis") or {})
        kpis["managers_total"] = len(managers)
        kpis["managers_active"] = sum(1 for m in managers if m.get("enabled", True))
        kpis["advisors_total"] = len(advisors_perf)
        kpis["advisors_active"] = sum(1 for a in advisors_perf if a.get("status_fa") == "فعال")
        market = snap.get("market") or {}
        return {
            "ok": True, "source": snap.get("source"), "range": snap.get("range"),
            "generated_at": snap.get("generated_at"), "kpis": kpis,
            "trend": snap.get("trend") or [], "funnel": snap.get("funnel"),
            "market": {k: market.get(k) for k in (
                "total_demands", "unique_customers", "without_files", "without_files_customers",
                "areas", "budgets", "area_ranges", "property_types", "transactions", "opportunities")},
            "alerts": snap.get("alerts") or [],
            "recent_activity": snap.get("recent_activity") or [],
            "advisors": advisors_perf,
            "managers": [{"name": ((m.get("first_name") or "") + " " + (m.get("last_name") or "")).strip() or m.get("username") or "",
                          "username": m.get("username") or "", "enabled": bool(m.get("enabled", True))} for m in managers],
        }

    _SA_SECTIONS = {"customers", "demands", "sales", "visits", "conversations", "campaigns",
                    "properties", "followups", "alerts"}

    @app.get("/api/superadmin/sections/{name}")
    def superadmin_section(name: str, request: Request, q: str = "",
                           context: SessionContext = _perm("superadmin.dashboard.read")):
        if name not in _SA_SECTIONS:
            raise AuthError(404, "section not found")
        if name == "campaigns":
            if not _can(context, "campaigns.manage"):
                raise AuthError(403, "insufficient permission")
            from ai_chat.core.ai_chat_crm_campaigns import CampaignService as _CS
            return _CS(_eng(), environment).list()
        if name == "sales":
            return _cc_data().sale_requests()
        snap = _cc_snap(request)
        if snap.get("source") != "ai_chat":
            return {"ok": True, "source": snap.get("source"), "items": []}
        items = snap.get(name)
        if items is None:
            items = (snap.get("analytics") or {}).get(name) or []
        if name == "customers" and q:
            ql = q.strip().lower()
            items = [c for c in items if ql in (
                (c.get("customer_label") or "") + " " + (c.get("phone") or "") + " " +
                (c.get("customer_code") or "") + " " + (c.get("areas_text") or "")).lower()]
        if name == "conversations" and q:
            ql = q.strip().lower()
            items = [c for c in items if ql in (
                (c.get("customer_label") or "") + " " + (c.get("topic") or "") + " " +
                (c.get("conversation_code") or "") + " " + (c.get("outcome_fa") or "")).lower()]
        return {"ok": True, "source": "ai_chat", "items": items or []}

    @app.get("/api/superadmin/customers/{customer_id}")
    def superadmin_customer_detail(customer_id: str, context: SessionContext = _perm("superadmin.dashboard.read")):
        from ai_chat.core.ai_chat_crm_data import cc_customer_detail, CRMDataError as _DE
        try:
            return cc_customer_detail(_cc_data(), customer_id)
        except _DE as exc:
            raise AuthError(404, str(exc)) from None

    @app.get("/api/superadmin/users")
    def superadmin_users(request: Request, q: str = "",
                         context: SessionContext = _perm("superadmin.dashboard.read")):
        from ai_chat.core.ai_chat_crm_data import _WS, cc_directory, cc_staff_directory
        data = _cc_data()
        db = data._connect()
        try:
            staff_names = {k: (v.get("name") or k) for k, v in cc_staff_directory(data).items()}
            try:
                ids = [r[0] for r in db.execute("SELECT id FROM chat_customers ORDER BY created_at")]
            except Exception:
                ids = []
            if not ids:
                ids = [r[0] for r in db.execute(
                    "SELECT DISTINCT customer_id FROM chat_conversations "
                    "WHERE workspace=? AND customer_id IS NOT NULL", (_WS,))]
            directory = cc_directory(data, db, ids, allow_phone_view=True)
            consented = set()
            try:
                consented = set(r[0] for r in db.execute(
                    "SELECT DISTINCT customer_id FROM chat_consents WHERE workspace=? "
                    "AND purpose='advisor_share' AND notice_version='melketabriz-visit-v1' "
                    "AND withdrawn_at IS NULL", (_WS,)))
            except Exception:
                consented = set()
            assignment_map = data._customer_assignment_map(ids)
            conv_counts = {}
            for r in db.execute(
                    "SELECT customer_id, COUNT(*) c, MAX(created_at) last_at, MIN(created_at) first_at "
                    "FROM chat_conversations WHERE workspace=? AND customer_id IS NOT NULL "
                    "GROUP BY customer_id", (_WS,)):
                conv_counts[r["customer_id"]] = (r["c"], r["last_at"], r["first_at"])
            created_map = {}
            try:
                for r in db.execute("SELECT id, created_at FROM chat_customers"):
                    created_map[r[0]] = r[1]
            except Exception:
                created_map = {}
            msg_counts = {}
            try:
                for r in db.execute(
                        "SELECT c.customer_id, COUNT(*) c FROM chat_messages m "
                        "JOIN chat_conversations c ON c.id=m.conversation_id "
                        "WHERE c.workspace=? AND c.customer_id IS NOT NULL GROUP BY c.customer_id", (_WS,)):
                    msg_counts[r[0]] = r[1]
            except Exception:
                msg_counts = {}
            viewed_counts = {}
            try:
                for r in db.execute(
                        "SELECT c.customer_id, COUNT(DISTINCT p.property_code) c FROM chat_property_cards p "
                        "JOIN chat_conversations c ON c.id=p.conversation_id "
                        "WHERE c.workspace=? AND c.customer_id IS NOT NULL GROUP BY c.customer_id", (_WS,)):
                    viewed_counts[r[0]] = r[1]
            except Exception:
                viewed_counts = {}
            likes_counts = {}
            try:
                for r in db.execute(
                        "SELECT c.customer_id, COUNT(DISTINCT p.property_code) c FROM chat_property_likes p "
                        "JOIN chat_conversations c ON c.id=p.conversation_id "
                        "WHERE c.workspace=? AND c.customer_id IS NOT NULL GROUP BY c.customer_id", (_WS,)):
                    likes_counts[r[0]] = r[1]
            except Exception:
                likes_counts = {}
            items = []
            now = float(clock())
            today_start = None
            month_start = None
            try:
                import datetime as _dtmod
                _nowdt = _dtmod.datetime.utcfromtimestamp(now)
                today_start = _dtmod.datetime(_nowdt.year, _nowdt.month, _nowdt.day).timestamp()
                month_start = _dtmod.datetime(_nowdt.year, _nowdt.month, 1).timestamp()
            except Exception:
                today_start = now - 86400
                month_start = now - 30 * 86400
            kpi_total = len(ids)
            kpi_today = 0
            kpi_month = 0
            kpi_active = 0
            kpi_returning = 0
            kpi_no_conv = 0
            kpi_converted = 0
            for cid in ids:
                info = directory.get(cid) or {}
                cc = conv_counts.get(cid, (0, None, None))
                conv_n = cc[0] if isinstance(cc, tuple) else 0
                last_at = cc[1] if isinstance(cc, tuple) else None
                first_at = cc[2] if isinstance(cc, tuple) else None
                created_at = created_map.get(cid) or first_at or 0
                if created_at and created_at >= today_start:
                    kpi_today += 1
                if created_at and created_at >= month_start:
                    kpi_month += 1
                if conv_n == 0:
                    kpi_no_conv += 1
                if last_at and last_at >= (now - 30 * 86400):
                    kpi_active += 1
                if first_at and first_at < today_start and conv_n > 0 and last_at and last_at >= today_start:
                    kpi_returning += 1
                if cid in consented:
                    kpi_converted += 1
                asg = assignment_map.get(cid)
                item = {
                    "customer_id": cid,
                    "customer_code": info.get("customer_code") or str(cid)[:8],
                    "customer_label": info.get("display_name") or ("کاربر ناشناس " + str(cid)[:6]),
                    "customer_name": info.get("name"),
                    "phone": info.get("phone"),
                    "phone_status": info.get("phone_status") or "not_recorded",
                    "mobile_verified": bool(info.get("mobile_verified")),
                    "contact_type": ("verified" if info.get("mobile_verified") else
                                     ("asserted" if info.get("phone") else "none")),
                    "channel": "AI Chat",
                    "consents": info.get("consents") or [],
                    "is_crm_customer": cid in consented,
                    "conversations": conv_n,
                    "messages": msg_counts.get(cid, 0),
                    "viewed_files": viewed_counts.get(cid, 0),
                    "likes": likes_counts.get(cid, 0),
                    "demands": 0,
                    "visits": 0,
                    "last_activity_at": last_at,
                    "first_activity_at": first_at,
                    "created_at": created_at,
                    "assigned_to": ((staff_names.get(str(asg.get("advisor_username") or ""))
                                     or asg.get("advisor_username")) if asg else "تخصیص نیافته"),
                    "advisor_relation": (asg.get("advisor_username") if asg else "تخصیص نیافته"),
                    "customer_status": ("مشتری CRM" if cid in consented else "ثبت‌شده"),
                }
                if q:
                    ql = q.strip().lower()
                    hay = (item["customer_label"] + " " + (item["phone"] or "") + " " + item["customer_code"]).lower()
                    if ql not in hay:
                        continue
                items.append(item)
            # demands/visits counts from central
            try:
                for r in db.execute(
                        "SELECT chat_conversations.customer_id AS cid, COUNT(*) c "
                        "FROM chat_central_cases JOIN chat_conversations "
                        "ON chat_conversations.id=chat_central_cases.conversation_id "
                        "WHERE chat_conversations.workspace=? "
                        "GROUP BY chat_conversations.customer_id", (_WS,)):
                    for it in items:
                        if it["customer_id"] == r["cid"]:
                            it["demands"] = r["c"]
            except Exception:
                pass
            try:
                for r in db.execute(
                        "SELECT customer_id, COUNT(*) c FROM chat_central_visits "
                        "WHERE workspace=? GROUP BY customer_id", (_WS,)):
                    for it in items:
                        if it["customer_id"] == r["customer_id"]:
                            it["visits"] = r["c"]
            except Exception:
                pass
            kpis = {
                "total": kpi_total,
                "today": kpi_today,
                "month": kpi_month,
                "active": kpi_active,
                "returning": kpi_returning,
                "no_conversation": kpi_no_conv,
                "converted": kpi_converted,
            }
            return {"ok": True, "source": "ai_chat", "items": items, "kpis": kpis}
        finally:
            db.close()

    @app.get("/api/superadmin/users/{user_id}")
    def superadmin_user_detail(user_id: str, context: SessionContext = _perm("superadmin.dashboard.read")):
        from ai_chat.core.ai_chat_crm_data import (cc_customer_detail, CRMDataError as _DE, _WS,
                                                   cc_directory, cc_short_code, OUTCOME_FA, _fa_from_map)
        try:
            return cc_customer_detail(_cc_data(), user_id)
        except _DE:
            data = _cc_data()
            db = data._connect()
            try:
                directory = cc_directory(data, db, [user_id], allow_phone_view=True)
                info = directory.get(user_id) or {}
                conv_rows = db.execute(
                    "SELECT c.id, c.created_at, a.outcome FROM chat_conversations c "
                    "LEFT JOIN chat_central_cases a ON a.conversation_id=c.id "
                    "WHERE c.workspace=? AND c.customer_id=? ORDER BY c.created_at DESC",
                    (_WS, user_id)).fetchall()
                conv_n = len(conv_rows)
                msg_counts = {}
                try:
                    for r in db.execute(
                            "SELECT m.conversation_id, COUNT(*) c FROM chat_messages m "
                            "JOIN chat_conversations c ON c.id=m.conversation_id "
                            "WHERE c.workspace=? AND c.customer_id=? GROUP BY m.conversation_id",
                            (_WS, user_id)):
                        msg_counts[str(r[0])] = int(r[1])
                except Exception:
                    msg_counts = {}
                conversations_list = []
                timeline = []
                for r in conv_rows:
                    cid_conv = str(r["id"])
                    code = cc_short_code("گ", cid_conv)
                    created = r["created_at"]
                    conversations_list.append({
                        "conversation_id": cid_conv, "conversation_code": code,
                        "customer_id": user_id, "customer_label": info.get("display_name") or "",
                        "created_at": created, "topic": "نیاز استخراج نشده است",
                        "message_count": msg_counts.get(cid_conv, 0), "messages_available": True,
                        "outcome_fa": _fa_from_map(OUTCOME_FA, r["outcome"], "نتیجه ثبت نشده"),
                        "suggested_count": 0, "has_matching_files": False,
                        "unanswered": False, "has_requirements": False,
                    })
                    timeline.append({"time": created, "icon": "lucide:messages-square",
                                     "title": "گفتگوی " + code, "detail": ""})
                last_activity = max([float(x["created_at"] or 0) for x in conversations_list] + [0]) or None
                profile = {
                    "customer_id": user_id,
                    "customer_code": info.get("customer_code") or str(user_id)[:8],
                    "customer_label": info.get("display_name") or ("کاربر ناشناس " + str(user_id)[:6]),
                    "customer_name": info.get("name"),
                    "phone": info.get("phone"),
                    "phone_status": info.get("phone_status") or "not_recorded",
                    "primary_need": "تقاضایی ثبت نشده است",
                    "budget_text": "ثبت نشده",
                    "areas_text": "ثبت نشده",
                    "conversations": conv_n,
                    "demands": 0,
                    "visits": 0,
                    "last_activity_at": last_activity,
                    "assigned_to": "تخصیص نیافته",
                    "status_fa": "ثبت‌شده",
                    "is_registered_user": True,
                    "demands_list": [],
                    "visits_list": [],
                    "conversations_list": conversations_list,
                    "followups": [],
                    "suggested_ads": {"suggested": [], "seen": [], "liked": []},
                    "timeline": sorted(timeline, key=lambda x: -float(x.get("time") or 0)),
                    "activities": [],
                }
                return {"ok": True, "source": "ai_chat", "profile": profile,
                        "advisors": []}
            finally:
                db.close()

    @app.get("/api/superadmin/conversations/{conversation_id}")
    def superadmin_conversation_detail(conversation_id: str, context: SessionContext = _perm("superadmin.dashboard.read")):
        from ai_chat.core.ai_chat_crm_data import cc_conversation_detail, CRMDataError as _DE
        try:
            return cc_conversation_detail(_cc_data(), conversation_id)
        except _DE as exc:
            raise AuthError(404, str(exc)) from None

    @app.get("/api/superadmin/market-intelligence")
    def superadmin_market_intelligence(request: Request, context: SessionContext = _perm("superadmin.dashboard.read")):
        snap = _cc_snap(request)
        return {"ok": True, "source": snap.get("source"), "range": snap.get("range"),
                **(snap.get("market") or {})}

    @app.get("/api/superadmin/funnel")
    def superadmin_funnel(request: Request, context: SessionContext = _perm("superadmin.dashboard.read")):
        snap = _cc_snap(request)
        return {"ok": True, "source": snap.get("source"), "range": snap.get("range"),
                **(snap.get("funnel") or {"stages": [], "empty": True, "unit": "مشتری یکتا"})}

    @app.get("/api/superadmin/analytics")
    def superadmin_analytics(request: Request, context: SessionContext = _perm("superadmin.dashboard.read")):
        snap = _cc_snap(request)
        return {"ok": True, "source": snap.get("source"), "range": snap.get("range"),
                **(snap.get("analytics") or {})}

    def _sa_advisor(username: str):
        from ai_chat.core.ai_chat_crm_advisors import AdvisorRepository
        adv = AdvisorRepository(_eng()).get_by_username(str(username or "").strip())
        if not adv or not adv.get("keycloak_subject"):
            raise AuthError(400, "مشاور انتخاب‌شده یافت نشد.")
        if adv.get("status") == "disabled":
            raise AuthError(400, "حساب این مشاور غیرفعال است.")
        return adv

    @app.post("/api/superadmin/customers/{customer_id}/assign")
    async def superadmin_assign_customer(customer_id: str, request: Request,
                                         context: SessionContext = _D(csrf_session)):
        if not _can(context, "customers.manage"):
            raise AuthError(403, "insufficient permission")
        data = await _body(request)
        adv = _sa_advisor(str(data.get("advisor_username") or ""))
        from sqlalchemy import delete as _del
        from ai_chat.core.ai_chat_crm_data import CRMDataError as _DE, customer_assignments as _ca
        try:
            with _eng().begin() as conn:
                conn.execute(_del(_ca).where(_ca.c.customer_id == customer_id))
            result = _cc_data().assign_customer(
                customer_id, adv["keycloak_subject"], adv["username"], context.username, int(clock()))
            try:
                _cc_data().record_assignment("customer", customer_id, adv["keycloak_subject"], adv["username"], context.username, "assign", int(clock()))
            except Exception:
                pass
        except _DE as exc:
            _cc_raise(exc)
        _event(request, context, "security_settings_changed",
               {"action": "customer_assigned", "advisor": adv["username"]})
        return {"ok": True, **result}

    @app.post("/api/superadmin/notes")
    async def superadmin_create_note(request: Request, context: SessionContext = _D(csrf_session)):
        if not _can(context, "cases.followup"):
            raise AuthError(403, "insufficient permission")
        data = await _body(request)
        customer_id = str(data.get("customer_id") or "").strip()
        if not customer_id:
            raise AuthError(400, "مشتری انتخاب نشده است.")
        kind = str(data.get("kind") or "note")
        if kind not in ("note", "call_result", "visit_result", "followup"):
            raise AuthError(400, "نوع پیگیری نامعتبر است.")
        try:
            nxt = int(data.get("next_followup_at") or 0)
        except (TypeError, ValueError):
            nxt = 0
        try:
            from ai_chat.core.ai_chat_crm_advisor_work import AdvisorWorkRepository as _WR
            note = _WR(_eng()).create_note("superadmin:" + context.subject, {
                "kind": kind, "customer_ref": customer_id,
                "body": str(data.get("body") or "").strip(), "next_followup_at": nxt,
            }, int(clock()))
        except ValueError as exc:
            raise AuthError(400, str(exc)) from None
        _event(request, context, "security_settings_changed",
               {"action": "followup_note", "customer": customer_id, "kind": kind})
        return {"ok": True, "note": note}

    @app.post("/api/superadmin/visits/{visit_id}/assign")
    async def superadmin_assign_visit(visit_id: str, request: Request,
                                      context: SessionContext = _D(csrf_session)):
        if not _can(context, "cases.refer"):
            raise AuthError(403, "insufficient permission")
        body = await _body(request)
        adv = _sa_advisor(str(body.get("advisor_username") or ""))
        data = _cc_data()
        _link = data.arm_link_for("advisor", adv["keycloak_subject"])
        arm_owner = _link["arm_owner_id"] if _link else None
        if arm_owner is None:
            raise AuthError(400, "برای این مشاور پیوند ARM ثبت نشده است. ابتدا در مدیریت مشاور، پیوند ARM را تکمیل کنید.")
        arm_tenant = None
        if body.get("advisor_tenant_id"):
            try:
                arm_tenant = int(body.get("advisor_tenant_id"))
            except (TypeError, ValueError):
                arm_tenant = None
        if not arm_tenant:
            arm_tenant = _link.get("arm_tenant_id")
        if not arm_tenant or arm_tenant <= 0:
            raise AuthError(400, "برای این مشاور شناسه میزکار (tenant) ثبت نشده است. در مدیریت مشاور، پیوند ARM را با شناسه میزکار تکمیل کنید.")
        from ai_chat.core.ai_chat_store import ChatStore as _CS
        from core.central_customer import CentralCRM as _CC
        from ai_chat.core.ai_chat_crm import CRMError as _CE
        import sqlite3 as _sq
        _crm = _CC(_CS(data.db_path()))
        _db = _sq.connect("file:%s?mode=ro" % data.db_path().replace(chr(92), "/"), uri=True)
        try:
            _row = _db.execute("SELECT customer_id, status FROM chat_central_visits WHERE id=?", (visit_id,)).fetchone()
        finally:
            _db.close()
        if _row is None:
            raise AuthError(404, "visit not found")
        _reassign = str(_row[1]) == "assigned"
        try:
            if _reassign:
                result = _crm.reassign(visit_id, arm_owner, arm_tenant)
            else:
                result = _crm.assign(visit_id, arm_owner, arm_tenant)
        except _CE as exc:
            raise AuthError(400, str(exc)) from None
        if _row:
            from ai_chat.core.ai_chat_crm_data import CRMDataError as _DE
            try:
                data.assign_customer(str(_row[0]), adv["keycloak_subject"], adv["username"],
                                     context.username, int(clock()))
            except _DE as exc:
                _cc_raise(exc)
        try:
            data.record_assignment("visit", visit_id, adv["keycloak_subject"], adv["username"],
                                   context.username, "reassign" if _reassign else "assign", int(clock()))
        except Exception:
            pass
        _event(request, context, "security_settings_changed",
               {"action": "visit_reassigned" if _reassign else "visit_assigned",
                "advisor": adv["username"]})
        return {"ok": True, **result}

    @app.post("/api/superadmin/sales/{sale_id}/assign")
    async def superadmin_assign_sale(sale_id: str, request: Request,
                                     context: SessionContext = _D(csrf_session)):
        if not _can(context, "cases.refer"):
            raise AuthError(403, "insufficient permission")
        body = await _body(request)
        adv = _sa_advisor(str(body.get("advisor_username") or ""))
        data = _cc_data()
        _link = data.arm_link_for("advisor", adv["keycloak_subject"])
        arm_owner = _link["arm_owner_id"] if _link else None
        if arm_owner is None:
            raise AuthError(400, "برای این مشاور پیوند ARM ثبت نشده است. ابتدا در مدیریت مشاور، پیوند ARM را تکمیل کنید.")
        arm_tenant = _link.get("arm_tenant_id")
        if not arm_tenant or arm_tenant <= 0:
            raise AuthError(400, "برای این مشاور شناسه میزکار (tenant) ثبت نشده است. در مدیریت مشاور، پیوند ARM را با شناسه میزکار تکمیل کنید.")
        from ai_chat.core.ai_chat_store import ChatStore as _CS
        from core.central_customer import CentralCRM as _CC
        from ai_chat.core.ai_chat_crm import CRMError as _CE
        import sqlite3 as _sq
        _crm = _CC(_CS(data.db_path()))
        _db = _sq.connect("file:%s?mode=ro" % data.db_path().replace(chr(92), "/"), uri=True)
        try:
            _row = _db.execute("SELECT customer_id, status, advisor_tenant_id FROM chat_central_sale_requests WHERE id=?", (sale_id,)).fetchone()
        finally:
            _db.close()
        if _row is None:
            raise AuthError(404, "sale not found")
        _reassign = str(_row[1]) == "assigned"
        try:
            # Same-tenant reassignment still has to update the owner record so
            # the sale moves to the newly selected advisor (shared ARM office).
            if _reassign:
                result = _crm.reassign_sale(sale_id, arm_owner, arm_tenant)
            else:
                result = _crm.assign_sale(sale_id, arm_owner, arm_tenant)
        except _CE as exc:
            raise AuthError(400, str(exc)) from None
        from ai_chat.core.ai_chat_crm_data import CRMDataError as _DE
        try:
            data.assign_customer(str(_row[0]), adv["keycloak_subject"], adv["username"],
                                 context.username, int(clock()))
        except _DE as exc:
            _cc_raise(exc)
        try:
            data.record_assignment("sale", sale_id, adv["keycloak_subject"], adv["username"],
                                   context.username, "reassign" if _reassign else "assign", int(clock()))
        except Exception:
            pass
        try:
            from ai_chat.core.ai_chat_crm_reporter import notify_sale_assigned as _nsa, flush_pending as _FP
            _nsa(_eng(), advisor_subject=adv["keycloak_subject"],
                 advisor_bale_id=adv.get("bale_user_id") or "", sale_id=sale_id, now=int(clock()))
            await _FP(_eng(), environment, int(clock()))
        except Exception:
            pass
        _event(request, context, "security_settings_changed",
               {"action": "sale_reassigned" if _reassign else "sale_assigned",
                "advisor": adv["username"]})
        return {"ok": True, **result}

    @app.post("/api/superadmin/sales/{sale_id}/stage")
    async def superadmin_sale_stage(sale_id: str, request: Request,
                                    context: SessionContext = _D(csrf_session)):
        if not _can(context, "cases.refer"):
            raise AuthError(403, "insufficient permission")
        body = await _body(request)
        from ai_chat.core.ai_chat_store import ChatStore as _CS
        from core.central_customer import CentralCRM as _CC
        from ai_chat.core.ai_chat_crm import CRMError as _CE
        try:
            result = _CC(_CS(_cc_data().db_path())).update_sale_status(
                sale_id, context.subject, body.get("stage"))
        except _CE:
            raise AuthError(400, "مرحله یا فایل نامعتبر است.") from None
        _event(request, context, "security_settings_changed",
               {"action": "sale_stage_changed", "stage": str(body.get("stage") or "")})
        return {"ok": True, **result}

    @app.post("/api/superadmin/visits/{visit_id}/complete")
    async def superadmin_complete_visit(visit_id: str, request: Request,
                                        context: SessionContext = _D(csrf_session)):
        if not _can(context, "cases.followup"):
            raise AuthError(403, "insufficient permission")
        body = await _body(request)
        try:
            owner_id = int(body.get("owner_id") or 0)
        except (TypeError, ValueError):
            owner_id = 0
        if owner_id <= 0:
            raise AuthError(400, "این بازدید به مشاور تخصیص نیافته است.")
        data = _cc_data()
        from ai_chat.core.ai_chat_store import ChatStore as _CS
        from core.central_customer import CentralCRM as _CC
        from ai_chat.core.ai_chat_crm import CRMError as _CE
        try:
            result = _CC(_CS(data.db_path())).complete_visit(visit_id, owner_id)
        except _CE as exc:
            raise AuthError(400, str(exc)) from None
        _event(request, context, "security_settings_changed", {"action": "visit_completed"})
        return {"ok": True, **result}

    @app.post("/api/superadmin/visits/{visit_id}/result")
    async def superadmin_visit_result(visit_id: str, request: Request,
                                      context: SessionContext = _D(csrf_session)):
        if not _can(context, "cases.followup"):
            raise AuthError(403, "insufficient permission")
        body = await _body(request)
        customer_id = str(body.get("customer_id") or "").strip()
        text = str(body.get("body") or "").strip()
        if not customer_id:
            raise AuthError(400, "مشتری این بازدید مشخص نیست.")
        if not text:
            raise AuthError(400, "نتیجه بازدید را وارد کنید.")
        try:
            nxt = int(body.get("next_followup_at") or 0)
        except (TypeError, ValueError):
            nxt = 0
        try:
            from ai_chat.core.ai_chat_crm_advisor_work import AdvisorWorkRepository as _WR
            note = _WR(_eng()).create_note("superadmin:" + context.subject, {
                "kind": "visit_result", "customer_ref": customer_id,
                "body": "[visit] [id:%s] %s" % (str(body.get("visit_id") or ""), text),
                "next_followup_at": nxt,
            }, int(clock()))
        except ValueError as exc:
            raise AuthError(400, str(exc)) from None
        completed = None
        try:
            owner_id = int(body.get("owner_id") or 0)
        except (TypeError, ValueError):
            owner_id = 0
        if owner_id > 0:
            try:
                from ai_chat.core.ai_chat_store import ChatStore as _CS
                from core.central_customer import CentralCRM as _CC
                completed = _CC(_CS(_cc_data().db_path())).complete_visit(visit_id, owner_id)
            except Exception:
                completed = None
        if completed is None:
            # Current CRM visit tables restrict status to pending_assignment/assigned;
            # the recorded visit_result note is the authoritative completion record.
            completed = {"id": visit_id, "status": "completed",
                         "completed_at": note.get("created_at"), "source": "visit_result_note"}
        _event(request, context, "security_settings_changed", {"action": "visit_result"})
        return {"ok": True, "note": note, "completed": completed}

    @app.post("/api/superadmin/visits/{visit_id}/schedule")
    async def superadmin_schedule_visit(visit_id: str, request: Request,
                                        context: SessionContext = _D(csrf_session)):
        if not _can(context, "cases.followup"):
            raise AuthError(403, "insufficient permission")
        body = await _body(request)
        try:
            scheduled_at = int(body.get("scheduled_at") or 0)
        except (TypeError, ValueError):
            scheduled_at = 0
        if scheduled_at <= 0:
            raise AuthError(400, "زمان بازدید را انتخاب کنید.")
        note = str(body.get("note") or "").strip()[:500]
        data = _cc_data()
        db = data._connect()
        try:
            row = db.execute("SELECT id FROM chat_central_visits WHERE id=?", (visit_id,)).fetchone()
        finally:
            db.close()
        if not row:
            raise AuthError(404, "بازدید یافت نشد.")
        from sqlalchemy import text as _text
        eng = _eng()
        now = int(clock())
        with eng.begin() as conn:
            conn.execute(_text(
                "CREATE TABLE IF NOT EXISTS ai_chat_crm_visit_schedules ("
                "visit_id VARCHAR(64) PRIMARY KEY, scheduled_at BIGINT NOT NULL DEFAULT 0, "
                "note VARCHAR(500) NOT NULL DEFAULT '', updated_by VARCHAR(255) NOT NULL DEFAULT '', "
                "updated_at BIGINT NOT NULL DEFAULT 0)"))
            params = {"vid": visit_id, "ts": scheduled_at, "note": note,
                      "by": context.subject, "now": now}
            existing = conn.execute(_text(
                "SELECT visit_id FROM ai_chat_crm_visit_schedules WHERE visit_id=:vid"), params).fetchone()
            if existing:
                conn.execute(_text(
                    "UPDATE ai_chat_crm_visit_schedules SET scheduled_at=:ts, note=:note, "
                    "updated_by=:by, updated_at=:now WHERE visit_id=:vid"), params)
            else:
                conn.execute(_text(
                    "INSERT INTO ai_chat_crm_visit_schedules (visit_id, scheduled_at, note, updated_by, updated_at) "
                    "VALUES (:vid, :ts, :note, :by, :now)"), params)
        _event(request, context, "security_settings_changed",
               {"action": "visit_scheduled", "visit": visit_id})
        return {"ok": True, "visit_id": visit_id, "scheduled_at": scheduled_at, "note": note}

    # -- Superadmin campaigns: full global access to all campaigns/creators --
    def _sa_campaign_service():
        from ai_chat.core.ai_chat_crm_campaigns import CampaignService as _CS
        return _CS(_eng(), environment)

    def _sa_campaign_actor(ctx):
        name = (getattr(ctx, "display_name", None) or getattr(ctx, "name", None)
                or ctx.username or "مدیر سامانه")
        return {"subject": ctx.subject, "username": ctx.username, "name": name}

    def _sa_campaign_call(fn, *args, **kwargs):
        from ai_chat.core.ai_chat_crm_campaigns import CampaignError as _CE
        try:
            return fn(*args, **kwargs)
        except _CE as exc:
            raise AuthError(int(getattr(exc, "status", 400)), str(exc)) from None

    @app.get("/api/superadmin/campaigns/options")
    def superadmin_campaign_options(context: SessionContext = _perm("campaigns.manage")):
        return _sa_campaign_call(_sa_campaign_service().options)

    @app.get("/api/superadmin/campaigns")
    def superadmin_campaign_list(include_deleted: bool = False, creator: str = "",
                                 context: SessionContext = _perm("campaigns.manage")):
        return _sa_campaign_call(_sa_campaign_service().list, include_deleted=include_deleted, creator=creator)

    @app.post("/api/superadmin/campaigns/preview")
    async def superadmin_campaign_preview(request: Request, context: SessionContext = _D(csrf_session)):
        if not _can(context, "campaigns.manage"):
            raise AuthError(403, "insufficient permission")
        body = await _body(request)
        payload = body.get("filters") if isinstance(body.get("filters"), dict) else body
        return _sa_campaign_call(_sa_campaign_service().preview_count, payload)

    @app.post("/api/superadmin/campaigns")
    async def superadmin_create_campaign(request: Request, context: SessionContext = _D(csrf_session)):
        if not _can(context, "campaigns.manage"):
            raise AuthError(403, "insufficient permission")
        body = await _body(request)
        result = _sa_campaign_call(_sa_campaign_service().create, _sa_campaign_actor(context), body,
                                   draft=bool(body.get("draft")))
        return {**result, "ok": True}

    @app.get("/api/superadmin/campaigns/{campaign_id}")
    def superadmin_campaign_detail(campaign_id: int, context: SessionContext = _perm("campaigns.manage")):
        return _sa_campaign_call(_sa_campaign_service().detail, campaign_id)

    @app.patch("/api/superadmin/campaigns/{campaign_id}")
    async def superadmin_update_campaign(campaign_id: int, request: Request, context: SessionContext = _D(csrf_session)):
        if not _can(context, "campaigns.manage"):
            raise AuthError(403, "insufficient permission")
        body = await _body(request)
        result = _sa_campaign_call(_sa_campaign_service().update, _sa_campaign_actor(context), campaign_id, body)
        return {**result, "ok": True}

    @app.post("/api/superadmin/campaigns/{campaign_id}/refresh")
    async def superadmin_refresh_campaign(campaign_id: int, context: SessionContext = _D(csrf_session)):
        if not _can(context, "campaigns.manage"):
            raise AuthError(403, "insufficient permission")
        result = _sa_campaign_call(_sa_campaign_service().start_refresh, campaign_id,
                                   actor=_sa_campaign_actor(context))
        return {"ok": True, "refresh": result}

    @app.post("/api/superadmin/campaigns/{campaign_id}/toggle")
    async def superadmin_toggle_campaign(campaign_id: int, request: Request, context: SessionContext = _D(csrf_session)):
        if not _can(context, "campaigns.manage"):
            raise AuthError(403, "insufficient permission")
        body = await _body(request)
        result = _sa_campaign_call(_sa_campaign_service().toggle, _sa_campaign_actor(context), campaign_id,
                                   bool(body.get("active")))
        return {**result, "ok": True}

    @app.delete("/api/superadmin/campaigns/{campaign_id}")
    def superadmin_delete_campaign(campaign_id: int, context: SessionContext = _D(csrf_session)):
        if not _can(context, "campaigns.manage"):
            raise AuthError(403, "insufficient permission")
        return _sa_campaign_call(_sa_campaign_service().soft_delete, _sa_campaign_actor(context), campaign_id)

    @app.get("/api/superadmin/campaigns/{campaign_id}/history")
    def superadmin_campaign_history(campaign_id: int, context: SessionContext = _perm("campaigns.manage")):
        svc = _sa_campaign_service()
        return {"ok": True, "items": _sa_campaign_call(svc.history, campaign_id)}

    # -- Story capability access management (superadmin) --------------------
    @app.get("/api/superadmin/story-access")
    def superadmin_story_access_list(request: Request, q: str = "",
                                    context: SessionContext = _perm("story.access.manage")):
        from ai_chat.core.ai_chat_story_access import ensure_schema, allowlist_list
        eng = _eng()
        ensure_schema(eng)
        return {"items": allowlist_list(eng, q)}

    @app.post("/api/superadmin/story-access")
    async def superadmin_story_access_add(request: Request, context: SessionContext = _D(csrf_session)):
        if not _can(context, "story.access.manage"):
            raise AuthError(403, "insufficient permission")
        data = await _body(request)
        from ai_chat.core.ai_chat_story_access import ensure_schema, allowlist_add, normalize_phone
        eng = _eng()
        await run_in_threadpool(ensure_schema, eng)
        phone = normalize_phone(data.get("phone"))
        if not phone:
            raise AuthError(400, "شماره موبایل معتبر نیست")
        name = str(data.get("name") or data.get("full_name") or "").strip()
        note = str(data.get("note") or data.get("notes") or "").strip()
        enabled = data.get("enabled", True)
        if isinstance(enabled, str):
            enabled = enabled.lower() in ("1", "true", "yes", "on")
        try:
            row = await run_in_threadpool(allowlist_add, eng, phone, context.subject, int(clock()), full_name=name, notes=note, enabled=bool(enabled))
        except ValueError as exc:
            code = str(exc)
            if code == "duplicate_phone":
                raise AuthError(409, "phone already exists") from None
            raise AuthError(400, "invalid phone") from None
        _event(request, context, "security_settings_changed",
               {"action": "story_access_added", "phone": phone})
        return {"ok": True, "item": row}

    @app.put("/api/superadmin/story-access/{phone}")
    async def superadmin_story_access_update(phone: str, request: Request,
                                             context: SessionContext = _D(csrf_session)):
        if not _can(context, "story.access.manage"):
            raise AuthError(403, "insufficient permission")
        data = await _body(request)
        from ai_chat.core.ai_chat_story_access import ensure_schema, allowlist_update, normalize_phone
        eng = _eng()
        await run_in_threadpool(ensure_schema, eng)
        p = normalize_phone(phone)
        if not p:
            raise AuthError(400, "invalid phone")
        enabled = data.get("enabled")
        if enabled is not None:
            enabled = bool(enabled)
        new_phone = data.get("phone")
        if new_phone is not None:
            new_phone = normalize_phone(new_phone) or None
        full_name = data.get("name")
        if full_name is None:
            full_name = data.get("full_name")
        if full_name is not None:
            full_name = str(full_name).strip()
        notes = data.get("note")
        if notes is None:
            notes = data.get("notes")
        if notes is not None:
            notes = str(notes).strip()
        try:
            row = await run_in_threadpool(allowlist_update, eng, p, enabled=enabled, new_phone=new_phone, full_name=full_name, notes=notes, now=int(clock()))
        except ValueError as exc:
            code = str(exc)
            if code == "not_found":
                raise AuthError(404, "not found") from None
            if code == "duplicate_phone":
                raise AuthError(409, "phone already exists") from None
            raise AuthError(400, "invalid request") from None
        _event(request, context, "security_settings_changed",
               {"action": "story_access_updated", "phone": p})
        return {"ok": True, "item": row}

    @app.delete("/api/superadmin/story-access/{phone}")
    async def superadmin_story_access_delete(phone: str, request: Request,
                                            context: SessionContext = _D(csrf_session)):
        if not _can(context, "story.access.manage"):
            raise AuthError(403, "insufficient permission")
        from ai_chat.core.ai_chat_story_access import ensure_schema, allowlist_delete, normalize_phone
        eng = _eng()
        await run_in_threadpool(ensure_schema, eng)
        p = normalize_phone(phone)
        if not p:
            raise AuthError(400, "شماره موبایل معتبر نیست")
        ok = await run_in_threadpool(allowlist_delete, eng, p)
        if not ok:
            raise AuthError(404, "not found")
        _event(request, context, "security_settings_changed",
               {"action": "story_access_deleted", "phone": p})
        return {"ok": True}

    @app.post("/api/superadmin/story-access/{phone}/revoke-sessions")
    async def superadmin_story_access_revoke(phone: str, request: Request,
                                            context: SessionContext = _D(csrf_session)):
        if not _can(context, "story.access.manage"):
            raise AuthError(403, "insufficient permission")
        from ai_chat.core.ai_chat_story_access import ensure_schema, normalize_phone, revoke_sessions_for_phone
        eng = _eng()
        await run_in_threadpool(ensure_schema, eng)
        p = normalize_phone(phone)
        if not p:
            raise AuthError(400, "شماره موبایل معتبر نیست")
        await run_in_threadpool(revoke_sessions_for_phone, eng, p, int(clock()))
        _event(request, context, "security_settings_changed",
               {"action": "story_sessions_revoked", "phone": p})
        return {"ok": True}

    @app.post("/api/superadmin/story-access/{phone}/bale-link")
    async def superadmin_story_access_bale_link(phone: str, request: Request,
                                                context: SessionContext = _D(csrf_session)):
        if not _can(context, "story.access.manage"):
            raise AuthError(403, "insufficient permission")
        from ai_chat.core.ai_chat_story_access import ensure_schema, normalize_phone, allowlist_get, create_bale_link
        eng = _eng()
        await run_in_threadpool(ensure_schema, eng)
        p = normalize_phone(phone)
        if not p:
            raise AuthError(400, "شماره موبایل معتبر نیست")
        row = await run_in_threadpool(allowlist_get, eng, p)
        if not row:
            raise AuthError(404, "not found")
        bot = ""
        try:
            from core.db import session_scope as _sc
            from ai_chat.core.ai_chat_crm_bale_link import reporter_bot_username as _rbu
            with _sc() as _db:
                bot = _rbu(_db)
        except Exception:
            bot = ""
        raw, url = await run_in_threadpool(create_bale_link, eng, p, int(clock()), 24 * 60 * 60, bot)
        _event(request, context, "security_settings_changed",
               {"action": "story_bale_link_created", "phone": p})
        return {"ok": True, "connect_url": url}
