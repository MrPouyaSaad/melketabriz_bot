"""Dedicated OIDC gate and harmless identity-confirmation page."""
import hashlib
import secrets
import time

from fastapi import APIRouter, Request, Response, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import Column, Integer, MetaData, String, Table, select, update

from core import customer_relations_portal as portal
from core.db import engine

router = APIRouter()
_meta = MetaData()
_sessions = Table("customer_relations_portal_sessions", _meta,
    Column("token_hash", String(64), primary_key=True), Column("issuer", String(512), nullable=False),
    Column("subject", String(255), nullable=False), Column("created_at", Integer, nullable=False),
    Column("expires_at", Integer, nullable=False), Column("revoked_at", Integer))

def _ensure():
    _meta.create_all(engine, tables=[_sessions], checkfirst=True)

def _provider(request):
    injected = getattr(request.app.state, "customer_relations_oidc_provider", None)
    if injected is not None: return injected
    config = portal.oidc_config()
    return portal.KeycloakOIDC(config) if config else None

def _claims_roles(claims):
    return claims.get("realm_access", {}).get("roles", claims.get("roles", []))

def _claims_orgs(claims):
    raw = claims.get("organizations", claims.get("organization", []))
    if isinstance(raw, str): return [raw]
    return raw or []

@router.get("/customer/login", include_in_schema=False)
def login(request: Request):
    provider = _provider(request)
    if provider is None: raise HTTPException(503, "OIDC is not configured")
    state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    response = RedirectResponse(provider.authorization_url(state, nonce), status_code=302)
    secure = request.url.scheme == "https"
    response.set_cookie("cr_oidc_state", state, httponly=True, secure=secure, samesite="lax", max_age=300, path="/customer")
    response.set_cookie("cr_oidc_nonce", nonce, httponly=True, secure=secure, samesite="lax", max_age=300, path="/customer")
    return response

@router.get("/customer/callback", include_in_schema=False)
def callback(request: Request, code: str = "", state: str = ""):
    provider = _provider(request)
    if provider is None: raise HTTPException(503, "OIDC is not configured")
    if not code or not state or not secrets.compare_digest(state, request.cookies.get("cr_oidc_state", "")):
        raise HTTPException(400, "Invalid OIDC state")
    try:
        claims, tokens = provider.exchange(code, request.cookies.get("cr_oidc_nonce", ""))
    except Exception: raise HTTPException(401, "OIDC authentication failed")
    config = portal.oidc_config()
    issuer = config["CR_OIDC_ISSUER"] if config else getattr(provider, "issuer", claims.get("iss", ""))
    subject = config["CR_MANAGER_SUBJECT"] if config else getattr(provider, "subject", "")
    # Explicit test provider declares expected identity; production always uses configured values.
    if not subject and getattr(request.app.state, "customer_relations_oidc_provider", None) is provider:
        subject = getattr(provider, "expected_subject", "")
    if not issuer and getattr(request.app.state, "customer_relations_oidc_provider", None) is provider:
        issuer = getattr(provider, "expected_issuer", "")
    if not portal.authorized({**claims, "roles": _claims_roles(claims), "organizations": _claims_orgs(claims)}, issuer=issuer, subject=subject):
        raise HTTPException(403, "Not authorized")
    now = int(time.time()); raw = secrets.token_urlsafe(32); hashed = hashlib.sha256(raw.encode()).hexdigest()
    _ensure()
    with engine.begin() as conn:
        conn.execute(_sessions.insert().values(token_hash=hashed, issuer=issuer, subject=subject,
            created_at=now, expires_at=now + portal.MAX_SESSION_AGE, revoked_at=None))
    response = RedirectResponse("/customer/review-check", status_code=303)
    response.set_cookie("cr_portal_session", raw, httponly=True, secure=request.url.scheme == "https",
                        samesite="lax", max_age=portal.MAX_SESSION_AGE, path="/customer")
    response.delete_cookie("cr_oidc_state", path="/customer"); response.delete_cookie("cr_oidc_nonce", path="/customer")
    # Access and refresh tokens are deliberately not retained or returned to the browser.
    _ = tokens.get("access_token")
    return response

def _session(request):
    raw = request.cookies.get("cr_portal_session", "")
    if not raw: return None
    _ensure(); hashed = hashlib.sha256(raw.encode()).hexdigest(); now = int(time.time())
    with engine.begin() as conn:
        row = conn.execute(select(_sessions).where(_sessions.c.token_hash == hashed,
            _sessions.c.revoked_at.is_(None), _sessions.c.expires_at > now)).mappings().first()
        if row: conn.execute(update(_sessions).where(_sessions.c.token_hash == hashed).values(expires_at=min(now + 86400, row["created_at"] + portal.MAX_SESSION_AGE)))
    return row

@router.get("/customer/review-check", response_class=HTMLResponse, include_in_schema=False)
def review_check(request: Request):
    if not _session(request): raise HTTPException(401, "Authentication required")
    return HTMLResponse("<!doctype html><html lang='fa' dir='rtl'><meta charset='utf-8'><title>بررسی دسترسی</title><h1>دسترسی مدیر تأیید شد</h1></html>", headers={"Cache-Control": "no-store"})

@router.post("/customer/logout", include_in_schema=False)
def logout(request: Request):
    raw = request.cookies.get("cr_portal_session", "")
    if raw:
        _ensure()
        with engine.begin() as conn: conn.execute(update(_sessions).where(_sessions.c.token_hash == hashlib.sha256(raw.encode()).hexdigest()).values(revoked_at=int(time.time())))
    response = RedirectResponse("/customer/login", status_code=303)
    response.delete_cookie("cr_portal_session", path="/customer")
    return response
