"""Control-center logic for the Advisor24 reporter bots.

Two independent reporters are managed here: the central Advisor24 reporter
(``central``) and the dedicated AI Chat reporter (``ai_chat``).  No bot token
or encryption key is ever returned to callers or written to logs.
"""
from __future__ import annotations

import json
import secrets
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from .app_logging import record_log
from .bale import default_client_factory, verify_token
from .db import session_scope
from .models import (AIChatReporterAdmin, BaleOwnerIdentity, Owner, ReporterAdmin,
                     ReporterBot, ReporterDeliveryLog, ReporterSetting)
from .security import decrypt_ai_chat_reporter_token, decrypt_token

BOT_KEYS = ("central", "ai_chat")
BOT_LABELS = {"central": "بات گزارشگر مرکزی Advisor24", "ai_chat": "بات گزارشگر اختصاصی AI Chat"}
INVITE_TTL_HOURS = 24
HEARTBEAT_SECONDS = 90
REPORT_TYPES = {
    "central": [
        ("visit.request", "درخواست بازدید"),
        ("consultation.request", "درخواست مشاوره"),
        ("ai_chat.lead", "لید AI Chat"),
        ("org.visit.ready", "آمادگی بازدید"),
        ("org.mission.report", "گزارش مأموریت"),
        ("scheduled.report", "گزارش زمان‌بندی‌شده"),
    ],
    "ai_chat": [
        ("ai_chat.visit.ready", "گزارش بازدید AI Chat"),
        ("ai_chat.visit.advisor", "ارسال بازدید به مشاور"),
        ("ai_chat.sale.ready", "گزارش درخواست فروش AI Chat"),
        ("ai_chat.sale.advisor", "ارسال فروش به مشاور"),
        ("scheduled.report", "گزارش زمان‌بندی‌شده"),
    ],
}
_STATUS_LABELS = {
    "pending_connection": "در انتظار اتصال به بات",
    "pending_approval": "در انتظار تأیید سوپرادمین",
    "active": "تأییدشده و فعال",
    "inactive": "غیرفعال",
    "rejected": "ردشده",
    "link_expired": "لینک منقضی‌شده",
}
STATUS_LABELS = dict(_STATUS_LABELS)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def fmt_dt(value: datetime | None) -> str:
    """Format a UTC timestamp in Tehran time for the panel."""
    if value is None:
        return ""
    try:
        tehran = timezone(timedelta(hours=3, minutes=30))
        return aware(value).astimezone(tehran).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return str(value)[:16]


def valid_bot_key(key: str) -> bool:
    return key in BOT_KEYS


def get_reporter(db, key: str) -> ReporterBot | None:
    return db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == key))


def ensure_reporter(db, key: str) -> ReporterBot:
    row = get_reporter(db, key)
    if row is None:
        row = ReporterBot(singleton_key=key, status="inactive", connection_status="not_configured")
        db.add(row)
        db.flush()
    return row


# -- per-report settings -------------------------------------------------

def get_setting(db, reporter_id: int, key: str, default: str = "") -> str:
    try:
        row = db.get(ReporterSetting, (reporter_id, key))
    except Exception:
        return default
    return row.setting_value if row is not None else default


def set_setting(db, reporter_id: int, key: str, value: str) -> None:
    row = db.get(ReporterSetting, (reporter_id, key))
    if row is None:
        db.add(ReporterSetting(reporter_id=reporter_id, setting_key=key, setting_value=str(value)))
    else:
        row.setting_value = str(value)


def report_type_enabled(db, reporter: ReporterBot | None, event_type: str) -> bool:
    if reporter is None:
        return False
    try:
        return get_setting(db, reporter.id, "enabled:" + event_type, "1") != "0"
    except Exception:
        return True


def selected_recipient_ids(db, reporter: ReporterBot | None, event_type: str) -> list[int]:
    if reporter is None:
        return []
    try:
        raw = get_setting(db, reporter.id, "recipients:" + event_type, "")
        value = json.loads(raw) if raw else []
        return [int(item) for item in value if str(item).isdigit()]
    except Exception:
        return []


def setting_recipients(db, reporter: ReporterBot | None, event_type: str) -> list[ReporterAdmin] | None:
    """Active admins for one report type, or None when the table is absent."""
    if reporter is None:
        return []
    try:
        rows = db.scalars(select(ReporterAdmin).where(
            ReporterAdmin.reporter_id == reporter.id,
            ReporterAdmin.status == "approved",
            ReporterAdmin.receive_enabled.is_(True),
            ReporterAdmin.bale_chat_id.is_not(None),
        ).order_by(ReporterAdmin.id)).all()
    except Exception:
        return None
    selected = set(selected_recipient_ids(db, reporter, event_type))
    if selected:
        rows = [row for row in rows if row.id in selected]
    return rows


def allowed_admin_bale_ids(db, reporter: ReporterBot | None, event_type: str) -> set[str] | None:
    """Return a destination filter only when the superadmin narrowed recipients."""
    selected = set(selected_recipient_ids(db, reporter, event_type))
    if not selected or reporter is None:
        return None
    try:
        rows = db.scalars(select(ReporterAdmin).where(
            ReporterAdmin.reporter_id == reporter.id,
            ReporterAdmin.id.in_(selected),
        )).all()
        return {str(row.bale_user_id or "") for row in rows if row.bale_user_id}
    except Exception:
        return None


def report_settings_view(db, reporter: ReporterBot | None) -> dict:
    if reporter is None:
        return {"types": [], "schedule_enabled": False, "schedule_time": "08:00"}
    types = []
    for event_key, label in REPORT_TYPES.get(reporter.singleton_key, []):
        types.append({
            "event_key": event_key,
            "label": label,
            "enabled": get_setting(db, reporter.id, "enabled:" + event_key, "1") != "0",
            "recipient_ids": selected_recipient_ids(db, reporter, event_key),
        })
    return {
        "types": types,
        "schedule_enabled": get_setting(db, reporter.id, "schedule_enabled", "0") == "1",
        "schedule_time": get_setting(db, reporter.id, "schedule_time", "08:00") or "08:00",
    }


# -- legacy data reconciliation -----------------------------------------

def _sync_ai_chat_legacy(db, reporter: ReporterBot, row: ReporterAdmin, active: bool) -> None:
    if not row.bale_user_id:
        return
    legacy = db.scalar(select(AIChatReporterAdmin).where(
        AIChatReporterAdmin.reporter_id == reporter.id,
        AIChatReporterAdmin.bale_user_id == row.bale_user_id,
    ))
    if active:
        if legacy is None:
            legacy = AIChatReporterAdmin(
                reporter_id=reporter.id, owner_id=row.owner_id or 1,
                organization_id=row.organization_id or "melketabriz",
                bale_user_id=row.bale_user_id, bale_chat_id=row.bale_chat_id,
                status="verified",
            )
            db.add(legacy)
        else:
            legacy.bale_chat_id = row.bale_chat_id
            legacy.status = "verified"
            if not legacy.owner_id and row.owner_id:
                legacy.owner_id = row.owner_id
    elif legacy is not None:
        legacy.status = "disabled"


def _sync_central_legacy(db, reporter: ReporterBot, row: ReporterAdmin, active: bool) -> None:
    if not row.bale_user_id:
        return
    identities = db.scalars(select(BaleOwnerIdentity).where(
        BaleOwnerIdentity.bale_user_id == row.bale_user_id,
        BaleOwnerIdentity.status == "verified",
    )).all()
    for identity in identities:
        if active:
            identity.reporter_chat_id = row.bale_chat_id or identity.reporter_chat_id
            identity.reporter_bot_id = str(reporter.bale_bot_id or "")
            identity.reporter_enabled = True
        else:
            identity.reporter_enabled = False


def sync_legacy(db, reporter: ReporterBot, row: ReporterAdmin, active: bool) -> None:
    if reporter.singleton_key == "ai_chat":
        _sync_ai_chat_legacy(db, reporter, row, active)
    else:
        _sync_central_legacy(db, reporter, row, active)


def ensure_reporter_admins(db) -> None:
    """Import existing verified admins once; never approve an unapproved admin."""
    for key in BOT_KEYS:
        reporter = get_reporter(db, key)
        if reporter is None:
            continue
        existing_ids = set(db.scalars(select(ReporterAdmin.bale_user_id).where(
            ReporterAdmin.reporter_id == reporter.id,
            ReporterAdmin.bale_user_id.is_not(None),
        )).all())
        if key == "ai_chat":
            legacy_rows = db.scalars(select(AIChatReporterAdmin).where(
                AIChatReporterAdmin.reporter_id == reporter.id).order_by(AIChatReporterAdmin.id)).all()
            for legacy in legacy_rows:
                if not legacy.bale_user_id or legacy.bale_user_id in existing_ids:
                    continue
                owner = db.get(Owner, legacy.owner_id) if legacy.owner_id else None
                name = (owner.display_name or owner.username) if owner else f"ادمین {legacy.bale_user_id}"
                status = {"verified": "approved", "pending": "pending_approval",
                          "disabled": "inactive", "rejected": "rejected"}.get(legacy.status, "pending_approval")
                now = utcnow()
                row = ReporterAdmin(
                    reporter_id=reporter.id, owner_id=legacy.owner_id,
                    organization_id=legacy.organization_id or "melketabriz",
                    display_name=name[:200], bale_user_id=str(legacy.bale_user_id),
                    bale_chat_id=legacy.bale_chat_id, status=status,
                    receive_enabled=bool(status == "approved"),
                    connected_at=legacy.created_at, created_at=legacy.created_at or now,
                )
                if status == "approved":
                    row.approved_at = legacy.updated_at or now
                    row.last_success_at = None
                    row.receive_enabled = True
                if status == "rejected":
                    row.rejected_at = legacy.updated_at or now
                db.add(row)
                existing_ids.add(str(legacy.bale_user_id))
        else:
            bot_id = str(reporter.bale_bot_id or "")
            if not bot_id:
                continue
            identities = db.scalars(select(BaleOwnerIdentity).where(
                BaleOwnerIdentity.bale_user_id.is_not(None),
                BaleOwnerIdentity.status == "verified",
            ).order_by(BaleOwnerIdentity.id)).all()
            for identity in identities:
                if str(identity.bale_user_id) in existing_ids:
                    continue
                subscribed = bool(identity.reporter_bot_id == bot_id and identity.reporter_chat_id)
                if not subscribed:
                    continue
                owner = db.get(Owner, identity.owner_id) if identity.owner_id else None
                name = (owner.display_name or owner.username) if owner else f"ادمین {identity.bale_user_id}"
                row = ReporterAdmin(
                    reporter_id=reporter.id, owner_id=identity.owner_id,
                    organization_id="melketabriz", display_name=name[:200],
                    bale_user_id=str(identity.bale_user_id),
                    bale_chat_id=identity.reporter_chat_id,
                    status="approved", receive_enabled=bool(identity.reporter_enabled),
                    connected_at=identity.verified_at, approved_at=identity.verified_at,
                )
                db.add(row)
                existing_ids.add(str(identity.bale_user_id))
        db.flush()


# -- admin views / invite workflow --------------------------------------

def admin_status(row: ReporterAdmin, now: datetime | None = None) -> tuple[str, str]:
    now = now or utcnow()
    if row.status == "approved":
        return ("active", STATUS_LABELS["active"]) if row.receive_enabled else ("inactive", STATUS_LABELS["inactive"])
    if row.status == "pending_connection":
        expiry = aware(row.invite_expires_at)
        if expiry and expiry <= now:
            return ("link_expired", STATUS_LABELS["link_expired"])
        return ("pending_connection", STATUS_LABELS["pending_connection"])
    if row.status == "pending_approval":
        return ("pending_approval", STATUS_LABELS["pending_approval"])
    if row.status == "rejected":
        return ("rejected", STATUS_LABELS["rejected"])
    if row.status == "inactive":
        return ("inactive", STATUS_LABELS["inactive"])
    return (row.status, STATUS_LABELS.get(row.status, row.status))


def build_invite_link(reporter: ReporterBot, token: str | None) -> str:
    username = str(reporter.username or "").strip().lstrip("@")
    if not token or not username:
        return ""
    return f"https://ble.ir/{username}?start=rpadm_{token}"


def admin_view(row: ReporterAdmin, reporter: ReporterBot, now: datetime | None = None) -> dict:
    code, label = admin_status(row, now)
    invite_active = row.status == "pending_connection" and code != "link_expired" and bool(row.invite_token)
    return {
        "id": row.id, "display_name": row.display_name or "—",
        "bale_user_id": row.bale_user_id or "",
        "bale_chat_id": row.bale_chat_id or "",
        "connected_at": fmt_dt(row.connected_at),
        "status": row.status, "status_code": code, "status_label": label,
        "approved": row.status == "approved",
        "pending_approval": row.status == "pending_approval",
        "can_test": bool(row.bale_chat_id and row.status in {"approved", "pending_approval"}),
        "can_receive_toggle": row.status == "approved",
        "receive_enabled": bool(row.receive_enabled),
        "receive_label": "دریافت فعال" if row.status == "approved" and row.receive_enabled else ("غیرفعال" if row.status == "approved" else "—"),
        "last_success_at": fmt_dt(row.last_success_at),
        "last_error": row.last_error or "",
        "invite_link": build_invite_link(reporter, row.invite_token) if invite_active else "",
        "invite_expires_at": fmt_dt(row.invite_expires_at) if row.status == "pending_connection" else "",
        "created_at": fmt_dt(row.created_at),
    }


def admin_views(db, reporter: ReporterBot | None, now: datetime | None = None) -> list[dict]:
    if reporter is None:
        return []
    rows = db.scalars(select(ReporterAdmin).where(
        ReporterAdmin.reporter_id == reporter.id).order_by(ReporterAdmin.id.desc())).all()
    return [admin_view(row, reporter, now) for row in rows]


def create_invite(db, reporter: ReporterBot, display_name: str, owner_id: int | None) -> ReporterAdmin:
    token = secrets.token_urlsafe(24)
    now = utcnow()
    row = ReporterAdmin(
        reporter_id=reporter.id, owner_id=owner_id, organization_id="melketabriz",
        display_name=(display_name or "").strip()[:200] or "ادمین",
        status="pending_connection", receive_enabled=True,
        invite_token=token, invite_created_at=now,
        invite_expires_at=now + timedelta(hours=INVITE_TTL_HOURS),
    )
    db.add(row)
    db.flush()
    return row


def regenerate_invite(db, reporter: ReporterBot, row: ReporterAdmin) -> ReporterAdmin:
    if row.bale_user_id:
        sync_legacy(db, reporter, row, False)
    row.invite_token = secrets.token_urlsafe(24)
    row.invite_created_at = utcnow()
    row.invite_expires_at = utcnow() + timedelta(hours=INVITE_TTL_HOURS)
    row.bale_user_id = None
    row.bale_chat_id = None
    row.status = "pending_connection"
    row.receive_enabled = True
    row.connected_at = None
    row.approved_at = None
    row.rejected_at = None
    row.last_error = None
    db.flush()
    return row


def redeem_invite(db, expected_reporter_id: str, raw_token: str, bale_user_id: str,
                  bale_chat_id: str) -> dict:
    reporter = db.scalar(select(ReporterBot).where(
        ReporterBot.bale_bot_id == str(expected_reporter_id)))
    if reporter is None:
        return {"status": "reporter_mismatch"}
    raw_token = str(raw_token or "").strip()
    if not raw_token:
        return {"status": "invalid"}
    row = db.scalar(select(ReporterAdmin).where(
        ReporterAdmin.reporter_id == reporter.id,
        ReporterAdmin.invite_token == raw_token,
    ))
    if row is None:
        return {"status": "invalid"}
    now = utcnow()
    if row.status == "pending_approval":
        return {"status": "already_used"}
    if row.status == "rejected":
        return {"status": "invalid"}
    if row.status != "pending_connection":
        return {"status": "invalid"}
    if aware(row.invite_expires_at) and aware(row.invite_expires_at) <= now:
        return {"status": "expired"}
    duplicate = db.scalar(select(ReporterAdmin.id).where(
        ReporterAdmin.reporter_id == reporter.id,
        ReporterAdmin.bale_user_id == str(bale_user_id),
        ReporterAdmin.id != row.id,
    ))
    if duplicate:
        return {"status": "duplicate"}
    row.bale_user_id = str(bale_user_id)
    row.bale_chat_id = str(bale_chat_id)
    row.status = "pending_approval"
    row.connected_at = now
    row.invite_token = None
    row.invite_expires_at = None
    row.last_error = None
    db.flush()
    return {"status": "pending_approval", "admin_id": row.id, "reporter_key": reporter.singleton_key,
            "display_name": row.display_name}


def approve_admin(db, reporter: ReporterBot, row: ReporterAdmin, actor_id: int | None) -> None:
    now = utcnow()
    row.status = "approved"
    row.receive_enabled = True
    row.approved_at = now
    row.approved_by = actor_id
    row.rejected_at = None
    row.last_error = None
    row.invite_token = None
    row.invite_expires_at = None
    sync_legacy(db, reporter, row, True)


def reject_admin(db, reporter: ReporterBot, row: ReporterAdmin) -> None:
    row.status = "rejected"
    row.receive_enabled = False
    row.rejected_at = utcnow()
    row.invite_token = None
    row.invite_expires_at = None
    sync_legacy(db, reporter, row, False)


def toggle_receive(db, reporter: ReporterBot, row: ReporterAdmin) -> None:
    row.receive_enabled = not bool(row.receive_enabled)
    if row.status == "approved":
        sync_legacy(db, reporter, row, bool(row.receive_enabled))


def revoke_admin(db, reporter: ReporterBot, row: ReporterAdmin) -> None:
    row.status = "inactive"
    row.receive_enabled = False
    sync_legacy(db, reporter, row, False)


def delete_admin(db, reporter: ReporterBot, row: ReporterAdmin) -> None:
    sync_legacy(db, reporter, row, False)
    db.delete(row)


# -- status views --------------------------------------------------------

def bot_status_view(db, reporter: ReporterBot | None, key: str, now: datetime | None = None) -> dict:
    now = now or utcnow()
    if reporter is None:
        return {
            "key": key, "label": BOT_LABELS[key], "configured": False, "display_name": "",
            "username": "", "bale_bot_id": "", "token_status": "not_configured",
            "token_label": "ثبت نشده", "connection_status": "not_configured",
            "connection_label": "اتصال برقرار نیست", "service_code": "inactive",
            "service_label": "غیرفعال", "sending_enabled": False,
            "sending_label": "غیرفعال", "approved_count": 0, "pending_count": 0,
            "last_contact_at": "", "last_error": "", "status": "inactive",
            "verified_at": "", "last_delivery_at": "", "last_delivery_status": "never",
            "known_test_fixture": False,
        }
    try:
        admins = db.scalars(select(ReporterAdmin).where(
            ReporterAdmin.reporter_id == reporter.id)).all()
    except Exception:
        admins = []
    approved = sum(1 for row in admins if row.status == "approved")
    pending = sum(1 for row in admins if row.status == "pending_approval")
    configured = bool(reporter.token_ciphertext)
    verified = reporter.connection_status == "verified"
    if not configured:
        token_label = "ثبت نشده"
    elif verified:
        token_label = "ثبت‌شده و معتبر"
    else:
        token_label = "نیازمند بررسی"
    if verified:
        connection_label = "متصل به بله"
    elif configured:
        connection_label = "بررسی نشده یا خطا"
    else:
        connection_label = "نامشخص"
    heartbeat = aware(reporter.worker_heartbeat_at)
    service_alive = bool(heartbeat and (now - heartbeat).total_seconds() <= HEARTBEAT_SECONDS)
    if service_alive:
        service_code, service_label = "active", "سرویس فعال است"
    elif reporter.status == "active":
        service_code, service_label = "stale", "سرویس پاسخ نمی‌دهد"
    else:
        service_code, service_label = "inactive", "غیرفعال"
    last_contact = reporter.last_contact_at or reporter.verified_at
    last_delivery = reporter.last_delivery_at or None
    if last_delivery and (last_contact is None or aware(last_delivery) > aware(last_contact)):
        last_contact = last_delivery
    return {
        "key": key, "label": BOT_LABELS[key], "configured": configured,
        "display_name": reporter.display_name or "", "username": reporter.username or "",
        "bale_bot_id": reporter.bale_bot_id or "",
        "token_status": "verified" if configured and verified else ("configured" if configured else "not_configured"),
        "token_label": token_label,
        "connection_status": reporter.connection_status or "not_configured",
        "connection_label": connection_label,
        "service_code": service_code, "service_label": service_label,
        "sending_enabled": reporter.status == "active",
        "sending_label": "فعال" if reporter.status == "active" else "غیرفعال",
        "approved_count": approved, "pending_count": pending,
        "last_contact_at": fmt_dt(last_contact), "last_error": reporter.last_error or "",
        "status": reporter.status or "inactive",
        "verified_at": fmt_dt(reporter.verified_at),
        "last_delivery_at": fmt_dt(last_delivery),
        "last_delivery_status": reporter.last_delivery_status or "never",
        "known_test_fixture": bool(reporter.bale_bot_id == "reporter-bale-id" and reporter.username == "central_reporter"),
    }


def delivery_log_view(row: ReporterDeliveryLog) -> dict:
    return {
        "id": row.id, "event_type": row.event_type, "status": row.status,
        "error": row.error or "", "attempts": row.attempts or 0,
        "created_at": fmt_dt(row.created_at),
        "delivered_at": fmt_dt(row.delivered_at) or "—",
        "can_retry": row.status == "failed" and bool(row.payload_text),
    }


# -- network actions -----------------------------------------------------

def decrypt_reporter_token(reporter: ReporterBot) -> str:
    if not reporter.token_ciphertext:
        raise RuntimeError("token_missing")
    if reporter.singleton_key == "ai_chat":
        return decrypt_ai_chat_reporter_token(reporter.token_ciphertext)
    return decrypt_token(reporter.token_ciphertext)


async def _send_text(reporter: ReporterBot, chat_id: str, text: str) -> tuple[bool, str]:
    try:
        token = decrypt_reporter_token(reporter)
    except Exception:
        return False, "token_unavailable"
    client = None
    try:
        client = default_client_factory(token)
        await client.send_message(str(chat_id), text)
        return True, ""
    except Exception as exc:
        return False, type(exc).__name__[:80]
    finally:
        if client is not None:
            try:
                await client.aclose()
            except Exception:
                pass


async def check_connection(reporter_key: str) -> dict:
    with session_scope() as db:
        reporter = get_reporter(db, reporter_key)
        if reporter is None or not reporter.token_ciphertext:
            return {"ok": False, "code": "not_configured"}
        try:
            token = decrypt_reporter_token(reporter)
        except Exception:
            reporter.connection_status = "error"
            reporter.last_error = "encryption_unavailable"
            return {"ok": False, "code": "encryption_unavailable"}
        stored_id = str(reporter.bale_bot_id or "")
    verification = await verify_token(token, require_bot=True)
    with session_scope() as db:
        reporter = get_reporter(db, reporter_key)
        if reporter is None:
            return {"ok": False, "code": "not_configured"}
        now = utcnow()
        if not verification.ok:
            reporter.connection_status = "error"
            reporter.last_error = verification.code
            record_log(level="WARNING", category="reporter.control", bot_id="__reporter__",
                       message=f"{reporter_key} connection check failed: {verification.code}")
            return {"ok": False, "code": verification.code}
        if stored_id and verification.bale_bot_id != stored_id:
            reporter.connection_status = "error"
            reporter.last_error = "identity_mismatch"
            return {"ok": False, "code": "identity_mismatch"}
        reporter.connection_status = "verified"
        reporter.username = verification.username
        reporter.display_name = verification.display_name
        reporter.verified_at = now
        reporter.last_contact_at = now
        reporter.last_error = ""
    return {"ok": True, "code": "verified"}


async def send_test_message(reporter_key: str, admin_id: int | None = None) -> dict:
    with session_scope() as db:
        reporter = get_reporter(db, reporter_key)
        if reporter is None or not reporter.token_ciphertext:
            return {"ok": False, "code": "not_configured", "sent": 0}
        query = select(ReporterAdmin).where(
            ReporterAdmin.reporter_id == reporter.id,
            ReporterAdmin.bale_chat_id.is_not(None),
        )
        if admin_id is not None:
            query = query.where(ReporterAdmin.id == admin_id)
        else:
            query = query.where(ReporterAdmin.status == "approved",
                                ReporterAdmin.receive_enabled.is_(True))
        rows = db.scalars(query.order_by(ReporterAdmin.id)).all()
        targets = [(row.id, str(row.bale_chat_id), str(row.bale_user_id or "")) for row in rows]
        if not targets:
            return {"ok": False, "code": "no_admin", "sent": 0}
    text = "✅ پیام آزمایشی از مرکز کنترل گزارشگر Advisor24\nاین پیام برای بررسی مسیر ارسال بات گزارشگر است."
    sent = 0
    each_failed = False
    for target_id, chat_id, _user_id in targets:
        with session_scope() as db:
            reporter = get_reporter(db, reporter_key)
        if reporter is None:
            continue
        ok, error = await _send_text(reporter, chat_id, text)
        now = utcnow()
        with session_scope() as db:
            reporter = get_reporter(db, reporter_key)
            admin = db.get(ReporterAdmin, target_id)
            if reporter is None:
                continue
            if ok:
                sent += 1
                if admin:
                    admin.last_success_at = now
                    admin.last_error = None
                reporter.last_delivery_at = now
                reporter.last_delivery_status = "delivered"
                reporter.last_contact_at = now
                reporter.last_error = ""
                status, err = "delivered", None
            else:
                each_failed = True
                if admin:
                    admin.last_error = error
                reporter.last_delivery_status = "failed"
                reporter.last_error = error
                status, err = "failed", error
            db.add(ReporterDeliveryLog(
                reporter_id=reporter.id, tenant_id=None, bale_owner_id=_user_id or None,
                event_type="reporter.test", status=status, error=err,
                idempotency_key=f"reporter-test:{reporter_key}:{target_id}:{int(time.time() * 1000)}:{secrets.token_hex(3)}",
                payload_text=text, attempts=1, delivered_at=now if ok else None,
            ))
    if sent:
        return {"ok": True, "code": "test_sent", "sent": sent}
    return {"ok": False, "code": "test_failed" if each_failed else "no_admin", "sent": 0}


async def notify_admin_approved(reporter_key: str, admin_id: int) -> bool:
    with session_scope() as db:
        reporter = get_reporter(db, reporter_key)
        admin = db.get(ReporterAdmin, admin_id)
        if reporter is None or admin is None or not admin.bale_chat_id:
            return False
        chat_id = str(admin.bale_chat_id)
    text = ("✅ دسترسی شما به گزارش‌های Advisor24 تأیید شد.\n"
            f"بات گزارشگر: {BOT_LABELS[reporter_key]}\nاز این پس گزارش‌ها برای شما ارسال می‌شود.")
    ok, error = await _send_text(reporter, chat_id, text)
    with session_scope() as db:
        admin = db.get(ReporterAdmin, admin_id)
        if admin:
            admin.last_error = None if ok else error
    return ok


def _summary_text(db, reporter: ReporterBot, event_type: str, custom_text: str = "") -> str:
    if custom_text and custom_text.strip():
        return custom_text.strip()[:3500]
    since = utcnow() - timedelta(hours=24)
    delivered = db.scalar(select(func.count()).select_from(ReporterDeliveryLog).where(
        ReporterDeliveryLog.reporter_id == reporter.id,
        ReporterDeliveryLog.status == "delivered",
        ReporterDeliveryLog.created_at >= since,
    )) or 0
    failed = db.scalar(select(func.count()).select_from(ReporterDeliveryLog).where(
        ReporterDeliveryLog.reporter_id == reporter.id,
        ReporterDeliveryLog.status == "failed",
        ReporterDeliveryLog.created_at >= since,
    )) or 0
    labels = dict(REPORT_TYPES.get(reporter.singleton_key, []))
    label = labels.get(event_type, "گزارش دستی")
    return (f"📊 {label} — {BOT_LABELS[reporter.singleton_key]}\n"
            f"ارسال موفق ۲۴ ساعت گذشته: {delivered}\n"
            f"ارسال ناموفق ۲۴ ساعت گذشته: {failed}")


async def send_manual_report(reporter_key: str, event_type: str, admin_ids: list[int] | None = None,
                             custom_text: str = "") -> dict:
    with session_scope() as db:
        reporter = get_reporter(db, reporter_key)
        if reporter is None or not reporter.token_ciphertext:
            return {"ok": False, "code": "not_configured", "sent": 0}
        if reporter.status != "active" or reporter.connection_status != "verified":
            return {"ok": False, "code": "reporter_inactive", "sent": 0}
        if not report_type_enabled(db, reporter, event_type):
            return {"ok": False, "code": "report_disabled", "sent": 0}
        recipients = setting_recipients(db, reporter, event_type) or []
        if admin_ids:
            wanted = set(admin_ids)
            recipients = [row for row in recipients if row.id in wanted]
        targets = [(row.id, str(row.bale_chat_id), str(row.bale_user_id or ""))
                   for row in recipients if row.bale_chat_id]
        if not targets:
            return {"ok": False, "code": "no_admin", "sent": 0}
        text = _summary_text(db, reporter, event_type, custom_text)
    sent = 0
    for target_id, chat_id, user_id in targets:
        with session_scope() as db:
            reporter = get_reporter(db, reporter_key)
        if reporter is None:
            continue
        ok, error = await _send_text(reporter, chat_id, text)
        now = utcnow()
        with session_scope() as db:
            reporter = get_reporter(db, reporter_key)
            admin = db.get(ReporterAdmin, target_id)
            if reporter is None:
                continue
            if ok:
                sent += 1
                if admin:
                    admin.last_success_at = now
                    admin.last_error = None
                reporter.last_delivery_at = now
                reporter.last_delivery_status = "delivered"
                reporter.last_contact_at = now
                reporter.last_error = ""
            else:
                if admin:
                    admin.last_error = error
                reporter.last_delivery_status = "failed"
                reporter.last_error = error
            db.add(ReporterDeliveryLog(
                reporter_id=reporter.id, tenant_id=None, bale_owner_id=user_id or None,
                event_type=event_type, status="delivered" if ok else "failed",
                error=None if ok else error,
                idempotency_key=f"manual:{reporter_key}:{target_id}:{int(time.time() * 1000)}:{secrets.token_hex(3)}",
                payload_text=text, attempts=1, delivered_at=now if ok else None,
            ))
    return {"ok": sent > 0, "code": "report_sent" if sent else "report_failed", "sent": sent}


async def retry_delivery(reporter_key: str, log_id: int) -> bool:
    with session_scope() as db:
        reporter = get_reporter(db, reporter_key)
        log = db.get(ReporterDeliveryLog, log_id)
        if reporter is None or log is None or log.reporter_id != reporter.id:
            return False
        if log.status != "failed" or not log.payload_text:
            return False
        targets = []
        if log.bale_owner_id:
            admins = db.scalars(select(ReporterAdmin).where(
                ReporterAdmin.reporter_id == reporter.id,
                ReporterAdmin.bale_user_id == log.bale_owner_id,
                ReporterAdmin.status == "approved",
                ReporterAdmin.receive_enabled.is_(True),
                ReporterAdmin.bale_chat_id.is_not(None),
            )).all()
            targets = [(row.id, str(row.bale_chat_id)) for row in admins]
        if not targets:
            admin = db.scalar(select(ReporterAdmin).where(
                ReporterAdmin.reporter_id == reporter.id,
                ReporterAdmin.bale_user_id == log.bale_owner_id,
                ReporterAdmin.bale_chat_id.is_not(None),
            ))
            if admin:
                targets = [(admin.id, str(admin.bale_chat_id))]
        if not targets:
            return False
        payload, event_type, owner_id = log.payload_text, log.event_type, log.bale_owner_id
        token_ok = bool(reporter.token_ciphertext)
    if not token_ok:
        return False
    ok = False
    for admin_id, chat_id in targets:
        with session_scope() as db:
            reporter = get_reporter(db, reporter_key)
        if reporter is None:
            continue
        sent, error = await _send_text(reporter, chat_id, payload)
        now = utcnow()
        with session_scope() as db:
            reporter = get_reporter(db, reporter_key)
            log = db.get(ReporterDeliveryLog, log_id)
            admin = db.get(ReporterAdmin, admin_id)
            if log is None or reporter is None:
                continue
            log.attempts = (log.attempts or 0) + 1
            if sent:
                log.status, log.error, log.delivered_at = "delivered", None, now
                if admin:
                    admin.last_success_at = now
                    admin.last_error = None
                reporter.last_delivery_at = now
                reporter.last_delivery_status = "delivered"
                reporter.last_contact_at = now
                reporter.last_error = ""
                ok = True
            else:
                log.error = error
                if admin:
                    admin.last_error = error
                reporter.last_delivery_status = "failed"
                reporter.last_error = error
        if sent:
            ok = True
            break
    return ok


# -- worker support ------------------------------------------------------

def heartbeat(reporter_key: str) -> None:
    try:
        with session_scope() as db:
            reporter = get_reporter(db, reporter_key)
            if reporter is not None:
                reporter.worker_heartbeat_at = utcnow()
    except Exception:
        pass


def _tehran_now() -> datetime:
    return datetime.now(timezone(timedelta(hours=3, minutes=30)))


async def maybe_send_scheduled_report(reporter_key: str) -> None:
    try:
        now = _tehran_now()
        today = now.strftime("%Y-%m-%d")
        due = False
        with session_scope() as db:
            reporter = get_reporter(db, reporter_key)
            if reporter is None or reporter.status != "active" or reporter.connection_status != "verified":
                return
            if get_setting(db, reporter.id, "schedule_enabled", "0") != "1":
                return
            if not report_type_enabled(db, reporter, "scheduled.report"):
                return
            if get_setting(db, reporter.id, "last_schedule_date", "") == today:
                return
            hhmm = get_setting(db, reporter.id, "schedule_time", "08:00") or "08:00"
            try:
                hour, minute = (int(part) for part in hhmm.split(":")[:2])
            except Exception:
                hour, minute = 8, 0
            if (now.hour, now.minute) < (hour, minute):
                return
            set_setting(db, reporter.id, "last_schedule_date", today)
            due = True
        if due:
            await send_manual_report(reporter_key, "scheduled.report")
    except Exception as exc:
        record_log(level="WARNING", category="reporter.schedule", bot_id="__reporter__",
                   message=f"scheduled report skipped: {type(exc).__name__}")
