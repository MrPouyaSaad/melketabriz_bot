"""Tenant-scoped catalog orchestration; no changes to listing/cache workflows."""
from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError

from .catalog_config import CatalogOptions
from .db import session_scope
from .feature_flags import enabled_for_bot
from .models import AdminAudit, BaleBotIdentity, CatalogSettings, Owner, PropertyCatalog, Tenant
from . import property_selection as selection
from .settings import BASE_DIR

STORAGE = Path(os.getenv("CATALOG_STORAGE_ROOT", str(BASE_DIR / "private_catalogs"))).resolve()
MAX_PROPERTIES = min(1000, max(4, int(os.getenv("CATALOG_MAX_PROPERTIES", "500"))))
MAX_CUSTOMER_PROPERTIES = min(20, max(2, int(os.getenv("CATALOG_CUSTOMER_MAX_PROPERTIES", "12"))))
MAX_PAGES = min(300, max(1, int(os.getenv("CATALOG_MAX_PAGES", "200"))))
MAX_BYTES = min(100, max(1, int(os.getenv("CATALOG_MAX_MB", "40")))) * 1024**2
TIMEOUT = min(180, max(10, int(os.getenv("CATALOG_TIMEOUT_SECONDS", "120"))))
TTL = timedelta(hours=24)
_PROCESS_SLOTS = threading.BoundedSemaphore(2)


class CatalogError(ValueError):
    pass


def now():
    return datetime.now(timezone.utc)


def aware(value):
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def tenant_for(bot_id: str, *, require_feature=True):
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id, Tenant.bot_type == "advisor"))
        if tenant is None:
            raise CatalogError("بات مشاور پیدا نشد")
    if require_feature and not enabled_for_bot(bot_id, "property_pdf"):
        raise CatalogError("کاتالوگ PDF برای این بات غیرفعال است")
    return tenant


def defaults(bot_id: str) -> CatalogOptions:
    tenant = tenant_for(bot_id, require_feature=False)
    config = json.loads(tenant.config_json or "{}")
    with session_scope() as db:
        owner = db.get(Owner, tenant.owner_id) if tenant.owner_id else None
        name = config.get("advisor_name") or (owner.display_name if owner else "") or tenant.display_name
    branding_name = str(name or "").strip()[:100]
    return CatalogOptions(advisor_name=branding_name,
                          business_name=str(config.get("business_name") or "")[:100],
                          phone=str(config.get("advisor_phone") or "")[:40],
                          watermark_enabled=bool(branding_name),
                          watermark_text=branding_name,
                          watermark_opacity=0.06,
                          watermark_position="bottom")


def ensure_settings(bot_id: str) -> None:
    tenant = tenant_for(bot_id, require_feature=False)
    try:
        with session_scope() as db:
            if db.get(CatalogSettings, tenant.id) is None:
                db.add(CatalogSettings(tenant_id=tenant.id,
                                      settings_json=defaults(bot_id).model_dump_json()))
    except IntegrityError:
        pass  # Concurrent first access; the winner created the same row.


def get_settings(bot_id: str) -> dict:
    ensure_settings(bot_id)
    tenant = tenant_for(bot_id, require_feature=False)
    with session_scope() as db:
        row = db.get(CatalogSettings, tenant.id)
        return {"settings": CatalogOptions.model_validate_json(row.settings_json).model_dump(),
                "has_logo": bool(row.logo_png)}


def save_settings(bot_id: str, options: CatalogOptions, actor: int) -> dict:
    tenant = tenant_for(bot_id)
    ensure_settings(bot_id)
    with session_scope() as db:
        row = db.get(CatalogSettings, tenant.id)
        row.settings_json = options.model_dump_json()
        db.add(AdminAudit(owner_id=actor, action="catalog.settings.updated", target=bot_id,
                          detail="tenant PDF settings updated"))
    return get_settings(bot_id)


def save_logo(bot_id: str, content: bytes | None, actor: int):
    from .catalog_media import raster_bytes
    tenant = tenant_for(bot_id)
    encoded = base64.b64encode(raster_bytes(content, logo=True)).decode("ascii") if content else ""
    ensure_settings(bot_id)
    with session_scope() as db:
        db.get(CatalogSettings, tenant.id).logo_png = encoded
        db.add(AdminAudit(owner_id=actor, action="catalog.logo.updated", target=bot_id,
                          detail="normalized private raster logo"))


def file_path(catalog_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", catalog_id):
        raise CatalogError("شناسه کاتالوگ نامعتبر است")
    return STORAGE / f"{catalog_id}.pdf"


def get_catalog(bot_id: str, catalog_id: str, actor_key: str | None = None):
    tenant = tenant_for(bot_id)
    file_path(catalog_id)
    with session_scope() as db:
        row = db.get(PropertyCatalog, catalog_id)
        if row is None or row.tenant_id != tenant.id or (actor_key and row.actor_key != actor_key):
            raise CatalogError("کاتالوگ پیدا نشد")
        if aware(row.expires_at) <= now():
            raise CatalogError("کاتالوگ منقضی شده؛ دوباره تولید کنید")
        return row


def cleanup_expired(tenant_id: int):
    with session_scope() as db:
        expired = db.scalars(select(PropertyCatalog).where(
            PropertyCatalog.tenant_id == tenant_id, PropertyCatalog.expires_at <= now())).all()
        for row in expired:
            file_path(row.id).unlink(missing_ok=True)
            db.delete(row)


def acquire(bot_id: str, actor_key: str, *, generation=False) -> str:
    tenant = tenant_for(bot_id)
    ensure_settings(bot_id)
    cleanup_expired(tenant.id)
    token = secrets.token_hex(24)
    with session_scope() as db:
        count = db.scalar(select(func.count()).select_from(PropertyCatalog).where(
            PropertyCatalog.tenant_id == tenant.id, PropertyCatalog.actor_key == actor_key,
            PropertyCatalog.created_at >= now() - timedelta(hours=1))) or 0
        if count >= (5 if actor_key.startswith("bale:") else 30):
            raise CatalogError("سقف تولید ساعتی پر شده؛ بعداً دوباره تلاش کنید")
        tenant_count = db.scalar(select(func.count()).select_from(PropertyCatalog).where(
            PropertyCatalog.tenant_id == tenant.id)) or 0
        if tenant_count >= 100:
            raise CatalogError("ظرفیت فایل‌های ۲۴ ساعت اخیر این بات پر شده است")
        changed = db.execute(update(CatalogSettings).where(
            CatalogSettings.tenant_id == tenant.id,
            or_(CatalogSettings.lease_until.is_(None), CatalogSettings.lease_until <= now()),
            or_(CatalogSettings.next_generation_at.is_(None), CatalogSettings.next_generation_at <= now()) if generation else True,
        ).values(lease_token=token, lease_until=now() + timedelta(seconds=TIMEOUT + 60),
                 **({"next_generation_at": now() + timedelta(seconds=10)} if generation else {}))).rowcount
        if changed != 1:
            raise CatalogError("درخواست دیگری در حال پردازش است؛ کمی بعد تلاش کنید")
    return token


def release(bot_id: str, token: str):
    tenant = tenant_for(bot_id, require_feature=False)
    with session_scope() as db:
        db.execute(update(CatalogSettings).where(CatalogSettings.tenant_id == tenant.id,
                   CatalogSettings.lease_token == token).values(lease_token=None, lease_until=None))


def _run_selection(request: dict) -> dict:
    # This child is a finite task, not a bot worker. Killing it on timeout
    # also stops pending API calls and avoids orphaned background threads.
    with tempfile.TemporaryDirectory(prefix="advisor24-selection-") as temporary:
        request_file, result_file = Path(temporary) / "request.json", Path(temporary) / "result.json"
        request_file.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
        try:
            _run_child("core.catalog_select", request_file, result_file)
        except (subprocess.SubprocessError, OSError):
            raise CatalogError("دریافت آگهی‌ها انجام نشد یا مهلت پردازش پایان یافت؛ دوباره تلاش کنید") from None
        if not result_file.is_file() or result_file.stat().st_size > 2 * 1024**2:
            raise CatalogError("پاسخ آگهی‌ها بیش از حد بزرگ است")
        return json.loads(result_file.read_text(encoding="utf-8"))


def _run_child(module: str, request: Path, output: Path):
    if not _PROCESS_SLOTS.acquire(blocking=False):
        raise CatalogError("ظرفیت پردازش مشغول است؛ کمی بعد تلاش کنید")
    try:
        subprocess.run([sys.executable, "-m", module, str(request), str(output)],
                       cwd=BASE_DIR, timeout=TIMEOUT, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    finally:
        _PROCESS_SLOTS.release()


def select_properties(bot_id: str, actor_key: str, *, codes=None, filters=None,
                      page=1, page_size=24, saved_link=None) -> dict:
    tenant = tenant_for(bot_id)
    limit = MAX_CUSTOMER_PROPERTIES if actor_key.startswith("bale:") else MAX_PROPERTIES
    page_size = min(int(page_size), 100)
    if page_size < 1:
        raise CatalogError("اندازه صفحه نامعتبر است")
    if codes is not None and len(selection.link_cache._normalized_codes(codes)) > limit:
        raise CatalogError(f"هر کاتالوگ حداکثر {limit} آگهی دارد؛ کدها را در چند کاتالوگ تقسیم کنید")
    token = acquire(bot_id, actor_key)
    try:
        payload = _run_selection({"bot_id": bot_id, "codes": codes, "filters": filters,
                                  "saved_link": saved_link, "page": page, "page_size": page_size})
        # Large raw descriptions/URLs cannot inflate persisted selections.
        for prop in payload["properties"]:
            for key, value in tuple(prop.items()):
                if isinstance(value, str):
                    prop[key] = value[:2000]
        return payload
    finally:
        release(bot_id, token)


def create_draft(bot_id: str, actor_key: str, selection_payload: dict) -> str:
    tenant = tenant_for(bot_id)
    if selection_payload.get("bot_id") != bot_id:
        raise CatalogError("انتخاب متعلق به این بات نیست")
    catalog_id = secrets.token_hex(16)
    with session_scope() as db:
        db.add(PropertyCatalog(id=catalog_id, tenant_id=tenant.id, actor_key=actor_key,
              selection_json=json.dumps(selection_payload, ensure_ascii=False), expires_at=now() + TTL))
    return catalog_id


def generate(bot_id: str, draft_id: str, ordered_codes: list[str], actor_key: str,
             *, options: CatalogOptions | None = None, acknowledge_missing=False) -> PropertyCatalog:
    draft = get_catalog(bot_id, draft_id, actor_key)
    payload = json.loads(draft.selection_json)
    if any(issue.get("reason") != "invalid_code" for issue in payload.get("errors", [])):
        raise CatalogError("دریافت کامل آگهی‌ها ناموفق بود؛ انتخاب را دوباره دریافت کنید")
    if (payload.get("missing_codes") or payload.get("invalid_codes")) and not acknowledge_missing:
        raise CatalogError("ابتدا کدهای ناموجود یا نامعتبر را تأیید کنید")
    by_code = {prop["code"]: prop for prop in payload["properties"]}
    limit = MAX_CUSTOMER_PROPERTIES if actor_key.startswith("bale:") else MAX_PROPERTIES
    if (not isinstance(ordered_codes, list) or not ordered_codes or len(ordered_codes) > limit
            or any(not isinstance(code, str) for code in ordered_codes)
            or len(set(ordered_codes)) != len(ordered_codes)):
        raise CatalogError("تعداد یا ترتیب کدهای انتخابی نامعتبر است")
    if any(code not in by_code for code in ordered_codes):
        raise CatalogError("کد انتخابی در پیش‌نمایش تأییدشده وجود ندارد")
    options = options or CatalogOptions.model_validate(get_settings(bot_id)["settings"])
    pages = math.ceil(len(ordered_codes) / options.cards_per_page)
    if pages > MAX_PAGES:
        raise CatalogError("تعداد صفحات بیش از حد مجاز است؛ تعداد کارت در صفحه را افزایش دهید")
    token = acquire(bot_id, actor_key, generation=True)
    catalog_id = secrets.token_hex(16)
    output = file_path(catalog_id)
    try:
        tenant = tenant_for(bot_id)
        with session_scope() as db:
            identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id))
            username = identity.username.lstrip("@") if identity and re.fullmatch(r"@?[A-Za-z0-9_]+", identity.username) else ""
            logo = db.get(CatalogSettings, tenant.id).logo_png
        source = selection.link_cache._source(bot_id)
        safe_source = {key: source.get(key) for key in ("source_id", "source_version", "site_base", "api_base_url", "image_ttl_seconds")}
        render_payload = {"properties": [by_code[code] for code in ordered_codes],
                          "settings": options.model_dump(), "logo": logo, "source": safe_source,
                          "cache_key": bot_id if re.fullmatch(r"[A-Za-z0-9_-]+", bot_id) else hashlib.sha256(bot_id.encode()).hexdigest(),
                          "bot_username": "@" + username if username else "",
                          "bot_link": "https://ble.ir/" + username if username else ""}
        STORAGE.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Directory is not mounted by FastAPI; UUID is not an authorization mechanism.
        with tempfile.TemporaryDirectory(prefix="render-", dir=STORAGE) as temporary:
            request_file = Path(temporary) / "input.json"
            temporary_pdf = Path(temporary) / "catalog.pdf"
            request_file.write_text(json.dumps(render_payload, ensure_ascii=False), encoding="utf-8")
            try:
                _run_child("core.catalog_render", request_file, temporary_pdf)
            except subprocess.CalledProcessError:
                if (Path(temporary) / "layout_error").exists():
                    raise CatalogError("چیدمان صفحه برای اطلاعات این آگهی‌ها خوانا نیست؛ سطر/ستون کمتر یا تراکم خلاصه را انتخاب کنید") from None
                raise CatalogError("تولید PDF انجام نشد؛ دوباره تلاش کنید") from None
            except (subprocess.SubprocessError, OSError):
                raise CatalogError("تولید PDF انجام نشد یا مهلت پردازش پایان یافت") from None
            if not temporary_pdf.exists() or not 1000 <= temporary_pdf.stat().st_size <= MAX_BYTES:
                raise CatalogError("اندازه PDF خارج از محدوده مجاز است")
            tenant_for(bot_id)  # A feature revoked during generation cannot publish.
            with session_scope() as db:
                lease = db.get(CatalogSettings, tenant.id)
                if lease.lease_token != token or aware(lease.lease_until) <= now():
                    raise CatalogError("مهلت تولید منقضی شد؛ دوباره تلاش کنید")
            os.replace(temporary_pdf, output)
        with session_scope() as db:
            row = PropertyCatalog(id=catalog_id, tenant_id=tenant.id, actor_key=actor_key,
                  selection_json=json.dumps({**payload, "properties": render_payload["properties"]}, ensure_ascii=False),
                  settings_json=options.model_dump_json(), status="ready", page_count=pages,
                  byte_count=output.stat().st_size, expires_at=now() + TTL)
            db.add(row)
            if actor_key.startswith("owner:"):
                db.add(AdminAudit(owner_id=int(actor_key.split(":")[1]), action="catalog.generated",
                                 target=bot_id, detail=f"properties={len(ordered_codes)};pages={pages}"))
        return row
    except Exception:
        output.unlink(missing_ok=True)
        raise
    finally:
        release(bot_id, token)
