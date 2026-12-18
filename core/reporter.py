"""Central reporter delivery, kept separate from customer bot runtime."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone, timedelta
import os
import hashlib

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .bale import default_client_factory
from .db import session_scope
from .app_logging import record_log
from .models import (AIChatAdvisor, AIChatReporterAdmin, AdminAudit, BaleOwnerIdentity, Owner, ReporterBot,
                     ReporterDeliveryLog, ReporterRecipient,
                     ReporterRecipientDelivery, Tenant)
from .security import decrypt_ai_chat_reporter_token, decrypt_token


ACTIVE_ADVISOR_STATUSES = {"active", "connection_verified", "running"}
VERIFIED_OWNER_METHODS = {"superadmin_mapping", "admin_mapping"}
REPORTER_EVENT_CATEGORIES = {
    "ai_chat.lead": "ai_chat_lead",
    "org.mission.report": "org_mission_report",
    "org.visit.ready": "org_visit_ready",
    "visit.request": "visit_request",
    "consultation.request": "consultation_request",
}
OWNER_CONNECTED_MESSAGE = (
    "✅ به مشاور ۲۴ خوش آمدید!\n\n"
    "حساب شما به‌عنوان مدیر بات شناسایی و\n"
    "با موفقیت به مرکز گزارش‌ها متصل شد.\n\n"
    "از این پس، اعلان‌ها و درخواست‌های مربوط\n"
    "به بات‌های شما به‌صورت خودکار از همین‌جا\n"
    "ارسال می‌شوند. 🤝"
)
OWNER_UNVERIFIED_MESSAGE = (
    "هویت مدیر بات شما هنوز در پنل مدیریت مشاور ۲۴ تأیید نشده است. "
    "برای فعال‌کردن اعلان‌ها، ابتدا هویت خود را در پنل Advisor24 تأیید کنید."
)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def reporter_view(row: ReporterBot | None) -> dict:
    if row is None:
        return {
            "configured": False, "known_test_fixture": False, "test_transport": os.getenv("ADVISOR24_TEST_TRANSPORT") == "1", "connection_status": "not_configured", "status": "inactive",
            "username": "", "display_name": "", "last_delivery_status": "never",
            "last_delivery_at": None, "last_error": "", "recent_logs": [], "bale_bot_id": "", "verified_at": None,
        }
    return {
        "configured": bool(row.token_ciphertext),
        # Exact identifiers from scripts/smoke_reporter_bot.py, not a heuristic.
        "known_test_fixture": row.bale_bot_id == "reporter-bale-id" and row.username == "central_reporter",
        "test_transport": os.getenv("ADVISOR24_TEST_TRANSPORT") == "1",
        "connection_status": row.connection_status,
        "status": row.status,
        "username": row.username or "",
        "display_name": row.display_name or "",
        "bale_bot_id": row.bale_bot_id or "",
        "verified_at": row.verified_at.isoformat() if row.verified_at else None,
        "last_delivery_status": row.last_delivery_status or "never",
        "last_delivery_at": row.last_delivery_at.isoformat() if row.last_delivery_at else None,
        "last_error": row.last_error or "",
    }


def reporter_is_active() -> bool:
    """Return whether central delivery is configured, without exposing secrets."""
    with session_scope() as db:
        row = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
        return bool(row and row.status == "active" and row.token_ciphertext and row.connection_status == "verified")


async def deliver_runtime_report(*, event_type: str, text: str,
                                 idempotency_key: str | None = None) -> bool:
    """Deliver an event for the bot process' tenant, never through its own token."""
    if event_type not in REPORTER_EVENT_CATEGORIES:
        record_log(
            level="INFO", category="reporter.delivery",
            bot_id="__reporter__", message="non-allowlisted event blocked",
        )
        return False
    bot_id = str(os.getenv("BOT_RUNTIME_ID", "")).strip()
    if not bot_id:
        return False
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
        tenant_id = tenant.id if tenant else None
        source_name = (tenant.display_name or bot_id) if tenant else bot_id
    if tenant_id is None:
        return False
    text = _with_source_name(text, source_name, bot_id)
    return await deliver_report(tenant_id=tenant_id, event_type=event_type,
                                text=text, idempotency_key=idempotency_key)


def _with_source_name(text: str, name: str, bot_id: str) -> str:
    if text.startswith("🤖 بات منبع:"):
        return text
    return f"🤖 بات منبع: {name} ({bot_id})\n{text}"


def _valid_owner_identity(db, identity: BaleOwnerIdentity, reporter_id: str,
                          *, require_active_source: bool = True) -> tuple[Owner, Tenant] | None:
    if (identity.status != "verified"
            or identity.verification_method not in VERIFIED_OWNER_METHODS
            or identity.verified_by is None
            or not identity.bale_user_id):
        return None
    source_tenant = db.get(Tenant, identity.tenant_id)
    owner = db.get(Owner, identity.owner_id) if identity.owner_id else None
    if (not source_tenant or source_tenant.bot_type != "advisor"
            or (require_active_source and source_tenant.status not in ACTIVE_ADVISOR_STATUSES)
            or not owner or not owner.is_active or owner.role != "owner"
            or source_tenant.owner_id != owner.id):
        return None
    if reporter_id and identity.reporter_bot_id and identity.reporter_bot_id != reporter_id:
        return None
    return owner, source_tenant


def _owner_advisor_bots(db, owner_id: int) -> list[Tenant]:
    return db.scalars(select(Tenant).where(
        Tenant.owner_id == owner_id,
        Tenant.bot_type == "advisor",
        Tenant.status.in_(ACTIVE_ADVISOR_STATUSES),
    ).order_by(Tenant.display_name, Tenant.bot_id)).all()


def reporter_owner_command(*, bale_user_id: object, bale_chat_id: object,
                           command: str, chat_type: str,
                           expected_reporter_id: str | None = None) -> dict:
    """Subscribe or unsubscribe a verified owner using the authenticated update."""
    user_id = str(bale_user_id or "").strip()
    chat_id = str(bale_chat_id or "").strip()
    if not user_id or not chat_id or chat_type != "private":
        return {"status": "invalid_update", "message": OWNER_UNVERIFIED_MESSAGE, "bots": []}
    if command not in {"start", "stop"}:
        return {"status": "unsupported", "message": "", "bots": []}
    with session_scope() as db:
        reporter = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
        reporter_id = str(reporter.bale_bot_id or "") if reporter else ""
        if expected_reporter_id is not None and reporter_id != str(expected_reporter_id):
            return {"status": "reporter_mismatch", "message": "هویت بات گزارشگر تأیید نشد.", "bots": []}
        identity = db.scalar(select(BaleOwnerIdentity).where(
            BaleOwnerIdentity.bale_user_id == user_id,
            BaleOwnerIdentity.status == "verified",
        ))
        if command == "start" and (
            not reporter or reporter.status != "active" or reporter.connection_status != "verified"
            or not reporter.token_ciphertext or not reporter_id
        ):
            return {
                "status": "reporter_unavailable",
                "message": "بات گزارشگر فعلاً آماده نیست. لطفاً بعداً دوباره تلاش کنید.",
                "bots": [],
            }
        identity_reporter_id = (identity.reporter_bot_id or reporter_id) if command == "stop" else ""
        verified = _valid_owner_identity(
            db, identity, identity_reporter_id, require_active_source=command != "stop",
        ) if identity else None
        if not verified:
            return {"status": "unverified", "message": OWNER_UNVERIFIED_MESSAGE, "bots": []}
        owner, _ = verified
        bots = _owner_advisor_bots(db, owner.id)
        if not bots and command != "stop":
            return {"status": "unverified", "message": OWNER_UNVERIFIED_MESSAGE, "bots": []}
        owner_identities = db.scalars(select(BaleOwnerIdentity).where(
            BaleOwnerIdentity.owner_id == owner.id,
            BaleOwnerIdentity.status == "verified",
        )).all()
        if command == "stop":
            for item in owner_identities:
                item.reporter_enabled = False
            db.add(AdminAudit(owner_id=owner.id, action="reporter.owner_notifications_stopped",
                              target=owner.id, detail="owner stopped central reporter notifications"))
            return {"status": "stopped", "message": "اعلان‌های گزارشگر برای بات‌های شما غیرفعال شد.", "bots": [bot.display_name for bot in bots]}
        for item in owner_identities:
            if not _valid_owner_identity(db, item, ""):
                continue
            item.reporter_chat_id = chat_id
            item.reporter_bot_id = reporter_id
            item.reporter_enabled = True
            item.last_seen_at = utcnow()
        db.add(AdminAudit(owner_id=owner.id, action="reporter.owner_notifications_started",
                          target=owner.id, detail="verified owner subscribed to central reporter"))
        names = [bot.display_name or bot.bot_id for bot in bots]
        message = OWNER_CONNECTED_MESSAGE + "\n\nبات‌های متصل:\n" + "\n".join(f"• {name}" for name in names)
        return {"status": "connected", "message": message, "bots": names}


def capture_reporter_start(*, bale_user_id: object, bale_chat_id: object,
                           chat_type: str = "private", expected_reporter_id: str | None = None) -> bool:
    """Persist a reporter private-chat destination after a trusted /start update."""
    result = reporter_owner_command(
        bale_user_id=bale_user_id, bale_chat_id=bale_chat_id, command="start",
        chat_type=chat_type, expected_reporter_id=expected_reporter_id,
    )
    return result["status"] == "connected"


async def _deliver_owner_report(*, tenant_id: int, event_type: str, text: str,
                         idempotency_key: str | None = None,
                         _idempotency_key_scoped: bool = False,
                         _allow_admin_test: bool = False,
                         expected_owner_id: int | None = None,
                         reply_markup=None) -> bool:
    """Send one administrative report only to the verified owner of one tenant.

    This function never reads a tenant token. It uses only the singleton reporter
    token and a target derived from the tenant's verified owner identity.
    """
    if event_type not in REPORTER_EVENT_CATEGORIES and not (
            _allow_admin_test and event_type == "reporter.test"):
        record_log(
            level="INFO", category="reporter.delivery",
            bot_id="__reporter__", message="non-allowlisted event blocked",
        )
        return False
    client = None
    with session_scope() as db:
        reporter = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
        tenant = db.get(Tenant, tenant_id)
        platform_owner = db.get(Owner, tenant.owner_id) if tenant and tenant.owner_id else None
        if (not reporter or reporter.status != "active" or reporter.connection_status != "verified"
                or not reporter.token_ciphertext or not tenant or tenant.bot_type != "advisor"
                or tenant.status not in ACTIVE_ADVISOR_STATUSES
                or (expected_owner_id is not None and tenant.owner_id != expected_owner_id)
                or not platform_owner or not platform_owner.is_active or platform_owner.role != "owner"):
            record_log(level="WARNING", category="reporter.delivery", bot_id="__reporter__", message="report delivery skipped: reporter or verified owner unavailable")
            return False
        from .reporter_control import report_type_enabled
        if not report_type_enabled(db, reporter, event_type):
            record_log(level="INFO", category="reporter.delivery", bot_id="__reporter__",
                       message="report type disabled for central reporter")
            return False
        original_idempotency_key = idempotency_key
        central_visit = event_type == "org.visit.ready"
        if idempotency_key and not _idempotency_key_scoped and not central_visit:
            idempotency_key = _tenant_idempotency_key(tenant_id, idempotency_key)
        if central_visit:
            # Recognize both new visit-global keys and pre-worker tenant-scoped
            # keys, even when the configured Reporter source changes.
            prior_visits = db.scalars(select(ReporterDeliveryLog).where(
                ReporterDeliveryLog.event_type == event_type,
                (ReporterDeliveryLog.idempotency_key == idempotency_key)
                | ReporterDeliveryLog.idempotency_key.endswith(":" + str(idempotency_key)),
            )).all()
            if any(row.status == "delivered" for row in prior_visits):
                return True
            if any(row.status == "sending" or row.tenant_id != tenant_id
                   or row.idempotency_key != idempotency_key for row in prior_visits):
                return False
        subscriptions = db.scalars(select(BaleOwnerIdentity).where(
            BaleOwnerIdentity.owner_id == platform_owner.id,
            BaleOwnerIdentity.status == "verified",
            BaleOwnerIdentity.reporter_enabled.is_(True),
            BaleOwnerIdentity.reporter_bot_id == str(reporter.bale_bot_id),
        ).order_by(BaleOwnerIdentity.id)).all()
        subscription = next(
            (item for item in subscriptions if _valid_owner_identity(db, item, str(reporter.bale_bot_id))),
            None,
        )
        target = str(subscription.reporter_chat_id or "").strip() if subscription else ""
        if not target:
            record_log(level="WARNING", category="reporter.delivery", bot_id="__reporter__", message="report delivery skipped: verified owner is not subscribed")
            previous = _find_delivery_log(
                db, tenant.id, idempotency_key, original_idempotency_key,
            ) if idempotency_key else None
            if idempotency_key and not previous:
                db.add(ReporterDeliveryLog(
                    reporter_id=reporter.id, tenant_id=tenant.id,
                    bale_owner_id=None, event_type=event_type,
                    status="failed", error="owner_not_subscribed", payload_text=text, attempts=1,
                    idempotency_key=idempotency_key,
                ))
            return False
        identity = subscription
        text = _with_source_name(text, tenant.display_name or tenant.bot_id, tenant.bot_id)
        if idempotency_key:
            previous = _find_delivery_log(
                db, tenant.id, idempotency_key, original_idempotency_key,
            )
            if previous:
                if previous.status == "delivered":
                    return True
                if previous.status == "sending":
                    return False
                # A durable failed row is retried by the next delivery attempt;
                # it keeps the same idempotency key and audit history.
                previous.status = "sending"
                previous.error = None
                previous.delivered_at = None
                previous.payload_text = text
                previous.attempts = (previous.attempts or 0) + 1
                log = previous
            else:
                log = ReporterDeliveryLog(
                    reporter_id=reporter.id, tenant_id=tenant.id, bale_owner_id=identity.bale_user_id,
                    event_type=event_type, status="sending", payload_text=text, attempts=1, idempotency_key=idempotency_key,
                )
                db.add(log)
        else:
            log = ReporterDeliveryLog(
                reporter_id=reporter.id, tenant_id=tenant.id, bale_owner_id=identity.bale_user_id,
                event_type=event_type, status="sending", payload_text=text, attempts=1, idempotency_key=None,
            )
            db.add(log)
        try:
            # A second process may claim the same durable idempotency key at
            # the same time.  Let the winner send; the loser must not send a
            # duplicate or abort delivery to other destinations.
            with db.begin_nested():
                db.flush()
        except IntegrityError:
            return False
        try:
            token = decrypt_token(reporter.token_ciphertext)
        except Exception:
            log.status = "failed"
            log.error = "reporter_secret_unavailable"
            reporter.last_delivery_status = "failed"
            reporter.last_error = "reporter_secret_unavailable"
            record_log(level="ERROR", category="reporter.delivery", bot_id="__reporter__", message="report delivery failed: reporter secret unavailable")
            return False
    try:
        client = default_client_factory(token)
        if reply_markup is None:
            await client.send_message(target, text)
        else:
            await client.send_message(target, text, reply_markup=reply_markup)
    except asyncio.CancelledError:
        if event_type == "org.visit.ready":
            # Transport may have accepted the message before cancellation.
            # Keep the durable sending marker; never resend on an unknown outcome.
            raise
        with session_scope() as db:
            log = db.get(ReporterDeliveryLog, log.id)
            reporter = db.get(ReporterBot, reporter.id)
            if log:
                log.status = "failed"
                log.error = "delivery_cancelled"
            if reporter:
                reporter.last_delivery_status = "failed"
                reporter.last_delivery_at = utcnow()
                reporter.last_error = "delivery_cancelled"
        record_log(
            level="WARNING", category="reporter.delivery", bot_id="__reporter__",
            message="report delivery was cancelled and remains retryable",
        )
        raise
    except Exception as exc:
        blocked = exc.__class__.__name__ in {"Forbidden", "NotFound"}
        record_log(level="ERROR", category="reporter.delivery", bot_id="__reporter__",
                   message=f"report delivery failed: {type(exc).__name__}")
        if event_type == "org.visit.ready" and not blocked:
            return False
        with session_scope() as db:
            log = db.get(ReporterDeliveryLog, log.id)
            reporter = db.get(ReporterBot, reporter.id)
            if log:
                log.status = "failed"
                log.error = "owner_blocked_reporter" if blocked else "delivery_failed"
            if reporter:
                reporter.last_delivery_status = "failed"
                reporter.last_delivery_at = utcnow()
                reporter.last_error = "owner_blocked_reporter" if blocked else "delivery_failed"
            if blocked and identity:
                current = db.get(BaleOwnerIdentity, identity.id)
                if current:
                    current.reporter_enabled = False
        return False
    finally:
        if client is not None:
            try:
                await client.aclose()
            except Exception:
                pass
    with session_scope() as db:
        log = db.get(ReporterDeliveryLog, log.id)
        reporter = db.get(ReporterBot, reporter.id)
        if log:
            log.status = "delivered"
            log.delivered_at = utcnow()
        if reporter:
            reporter.last_delivery_status = "delivered"
            reporter.last_delivery_at = utcnow()
            reporter.last_contact_at = utcnow()
            reporter.last_error = ""
        try:
            from .models import ReporterAdmin as _RA
            admin_row = db.scalar(select(_RA).where(
                _RA.reporter_id == reporter.id,
                _RA.bale_user_id == str(identity.bale_user_id),
            )) if reporter else None
            if admin_row:
                admin_row.last_success_at = utcnow()
        except Exception:
            pass
    record_log(level="INFO", category="reporter.delivery", bot_id="__reporter__", message="report delivered")
    return True


def _recipient_idempotency_key(tenant_id: int, recipient_id: int, key: str) -> str:
    value = f"tenant:{tenant_id}:recipient:{recipient_id}:{key}"
    if len(value) <= 200:
        return value
    digest = hashlib.sha256(str(key).encode("utf-8")).hexdigest()
    return f"tenant:{tenant_id}:recipient:{recipient_id}:{digest}"


def _is_stale_sending(row: ReporterRecipientDelivery) -> bool:
    created = row.created_at
    if created is None:
        return True
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return utcnow() - created > timedelta(minutes=10)


async def _deliver_recipient(*, recipient_id: int, event_type: str, text: str,
                             idempotency_key: str, _idempotency_key_scoped: bool = False) -> bool:
    """Deliver one additional recipient without holding a DB transaction over I/O."""
    client = None
    with session_scope() as db:
        recipient = db.get(ReporterRecipient, recipient_id)
        reporter = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
        tenant = db.get(Tenant, recipient.tenant_id) if recipient else None
        if (not recipient or not reporter or not tenant
                or reporter.status != "active" or reporter.connection_status != "verified"
                or not reporter.token_ciphertext or tenant.bot_type != "advisor"
                or tenant.status not in ACTIVE_ADVISOR_STATUSES
                or not recipient.enabled or recipient.verification_status != "verified"
                or not recipient.can_post or recipient.reporter_id != reporter.id):
            return False
        key = idempotency_key if _idempotency_key_scoped else _recipient_idempotency_key(tenant.id, recipient.id, idempotency_key)
        previous = db.scalar(select(ReporterRecipientDelivery).where(ReporterRecipientDelivery.idempotency_key == key))
        if previous and previous.status == "delivered":
            return True
        if previous and previous.status == "sending" and not _is_stale_sending(previous):
            return False
        if previous:
            previous.status, previous.error, previous.delivered_at = "sending", None, None
            previous.payload_text = text
            previous.attempts = (previous.attempts or 0) + 1
            log = previous
        else:
            log = ReporterRecipientDelivery(
                recipient_id=recipient.id, reporter_id=reporter.id, tenant_id=tenant.id,
                event_type=event_type, status="sending", payload_text=text,
                attempts=1, idempotency_key=key,
            )
            db.add(log)
        try:
            with db.begin_nested():
                db.flush()
        except IntegrityError:
            return False
        try:
            token = decrypt_token(reporter.token_ciphertext)
        except Exception:
            log.status, log.error = "failed", "reporter_secret_unavailable"
            recipient.last_error = "reporter_secret_unavailable"
            return False
        target = recipient.bale_chat_id
    try:
        client = default_client_factory(token)
        await client.send_message(target, text)
    except asyncio.CancelledError:
        with session_scope() as db:
            log = db.get(ReporterRecipientDelivery, log.id)
            if log:
                log.status, log.error = "failed", "delivery_cancelled"
        raise
    except Exception as exc:
        blocked = exc.__class__.__name__ in {"Forbidden", "NotFound"}
        with session_scope() as db:
            log = db.get(ReporterRecipientDelivery, log.id)
            recipient = db.get(ReporterRecipient, recipient_id)
            if log:
                log.status, log.error = "failed", "recipient_blocked" if blocked else "delivery_failed"
            if recipient:
                recipient.last_error = "recipient_blocked" if blocked else "delivery_failed"
                if blocked:
                    recipient.enabled = False
                    recipient.can_post = False
        return False
    finally:
        if client is not None:
            try:
                await client.aclose()
            except Exception:
                pass
    with session_scope() as db:
        log = db.get(ReporterRecipientDelivery, log.id)
        recipient = db.get(ReporterRecipient, recipient_id)
        if log:
            log.status, log.delivered_at = "delivered", utcnow()
        if recipient:
            recipient.last_success_at, recipient.last_error = utcnow(), ""
    return True


async def deliver_report(*, tenant_id: int, event_type: str, text: str,
                         idempotency_key: str | None = None,
                         _idempotency_key_scoped: bool = False,
                         _allow_admin_test: bool = False,
                         expected_owner_id: int | None = None,
                         reply_markup=None) -> bool:
    """Deliver to the legacy owner and every verified recipient independently."""
    if event_type not in REPORTER_EVENT_CATEGORIES and not (_allow_admin_test and event_type == "reporter.test"):
        return False
    if event_type in {"org.mission.report", "org.visit.ready"} and (expected_owner_id is None or not idempotency_key):
        return False
    if event_type == "org.visit.ready":
        import re
        if not re.fullmatch(r"org-visit-ready:[0-9a-f]{32}", idempotency_key):
            return False
    if event_type in {"ai_chat.lead", "org.mission.report", "org.visit.ready"}:
        owner_ok = await _deliver_owner_report(
            tenant_id=tenant_id, event_type=event_type, text=text,
            idempotency_key=idempotency_key, _idempotency_key_scoped=_idempotency_key_scoped,
            expected_owner_id=expected_owner_id, reply_markup=reply_markup,
        )
        with session_scope() as db:
            reporter = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
            tenant = db.get(Tenant, tenant_id)
            if not reporter or not tenant:
                return owner_ok
            from . import reporter_control as _rc
            if not _rc.report_type_enabled(db, reporter, event_type):
                return owner_ok
            owner_targets = set(db.scalars(select(BaleOwnerIdentity.reporter_chat_id).where(
                BaleOwnerIdentity.owner_id == tenant.owner_id,
                BaleOwnerIdentity.status == "verified",
                BaleOwnerIdentity.reporter_enabled.is_(True),
                BaleOwnerIdentity.reporter_bot_id == str(reporter.bale_bot_id),
                BaleOwnerIdentity.reporter_chat_id.is_not(None),
            )).all())
            allowed = _rc.allowed_admin_bale_ids(db, reporter, event_type)
            admin_rows = db.scalars(select(_rc.ReporterAdmin).where(
                _rc.ReporterAdmin.reporter_id == reporter.id,
                _rc.ReporterAdmin.status == "approved",
                _rc.ReporterAdmin.receive_enabled.is_(True),
                _rc.ReporterAdmin.bale_chat_id.is_not(None),
            ).order_by(_rc.ReporterAdmin.id)).all()
            admin_targets = []
            for admin in admin_rows:
                if admin.bale_chat_id in owner_targets:
                    continue
                if allowed is not None and str(admin.bale_user_id or "") not in allowed:
                    continue
                admin_targets.append((admin.id, str(admin.bale_chat_id), str(admin.bale_user_id or "")))
            reporter_id = reporter.id
            rendered = _with_source_name(text, tenant.display_name or tenant.bot_id, tenant.bot_id)
            admin_key = idempotency_key or f"adhoc:{event_type}:{hashlib.sha256(text.encode('utf-8')).hexdigest()[:24]}"
        admin_ok = False
        if admin_targets:
            admin_ok = await _deliver_central_admins(
                reporter_id=reporter_id, targets=admin_targets, event_type=event_type,
                text=rendered, idempotency_key=admin_key,
                idempotency_key_scoped=_idempotency_key_scoped,
            )
        return owner_ok or admin_ok
    owner_ok = await _deliver_owner_report(
        tenant_id=tenant_id, event_type=event_type, text=text,
        idempotency_key=idempotency_key, _idempotency_key_scoped=_idempotency_key_scoped,
        _allow_admin_test=_allow_admin_test,
    )
    with session_scope() as db:
        reporter = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
        tenant = db.get(Tenant, tenant_id)
        if not reporter or not tenant:
            return owner_ok
        recipient_key = idempotency_key or f"adhoc:{event_type}:{hashlib.sha256(text.encode('utf-8')).hexdigest()[:24]}"
        rows = db.scalars(select(ReporterRecipient).where(
            ReporterRecipient.tenant_id == tenant_id,
            ReporterRecipient.reporter_id == reporter.id,
            ReporterRecipient.enabled.is_(True),
            ReporterRecipient.verification_status == "verified",
            ReporterRecipient.can_post.is_(True),
        ).order_by(ReporterRecipient.id)).all()
        owner_targets = set(db.scalars(select(BaleOwnerIdentity.reporter_chat_id).where(
            BaleOwnerIdentity.owner_id == tenant.owner_id,
            BaleOwnerIdentity.status == "verified",
            BaleOwnerIdentity.reporter_enabled.is_(True),
            BaleOwnerIdentity.reporter_bot_id == str(reporter.bale_bot_id),
            BaleOwnerIdentity.reporter_chat_id.is_not(None),
        )).all())
        work = [(row.id, row.bale_chat_id) for row in rows
                if row.bale_chat_id not in owner_targets
                and (event_type == "consultation.request" and row.consultation_enabled
                     or event_type == "visit.request" and row.visit_enabled
                     or event_type == "reporter.test")]
        from . import reporter_control as _rc
        admin_targets = []
        try:
            allowed = _rc.allowed_admin_bale_ids(db, reporter, event_type)
            admin_rows = db.scalars(select(_rc.ReporterAdmin).where(
                _rc.ReporterAdmin.reporter_id == reporter.id,
                _rc.ReporterAdmin.status == "approved",
                _rc.ReporterAdmin.receive_enabled.is_(True),
                _rc.ReporterAdmin.bale_chat_id.is_not(None),
            ).order_by(_rc.ReporterAdmin.id)).all()
            for admin in admin_rows:
                if admin.bale_chat_id in owner_targets:
                    continue
                if allowed is not None and str(admin.bale_user_id or "") not in allowed:
                    continue
                admin_targets.append((admin.id, str(admin.bale_chat_id), str(admin.bale_user_id or "")))
        except Exception:
            admin_targets = []
        reporter_id = reporter.id
    rendered = _with_source_name(text, tenant.display_name or tenant.bot_id, tenant.bot_id)
    extra_ok = False
    for recipient_id, _target in work:
        if await _deliver_recipient(
            recipient_id=recipient_id, event_type=event_type, text=rendered,
            idempotency_key=recipient_key, _idempotency_key_scoped=_idempotency_key_scoped,
        ):
            extra_ok = True
    admin_ok = False
    if admin_targets:
        admin_ok = await _deliver_central_admins(
            reporter_id=reporter_id, targets=admin_targets, event_type=event_type,
            text=rendered, idempotency_key=recipient_key,
            idempotency_key_scoped=_idempotency_key_scoped,
        )
    return owner_ok or extra_ok or admin_ok


async def _deliver_central_admins(*, reporter_id: int, targets: list, event_type: str,
                                  text: str, idempotency_key: str,
                                  idempotency_key_scoped: bool = False) -> bool:
    """Deliver one central report to each selected approved ReporterAdmin."""
    from .models import ReporterAdmin
    with session_scope() as db:
        reporter = db.get(ReporterBot, reporter_id)
        if (not reporter or reporter.status != "active" or reporter.connection_status != "verified"
                or not reporter.token_ciphertext):
            return False
        try:
            token = decrypt_token(reporter.token_ciphertext)
        except Exception:
            return False
        work = []
        for admin_id, chat_id, user_id in targets:
            base_key = idempotency_key if idempotency_key_scoped else _tenant_idempotency_key(0, idempotency_key)
            key = f"admin:{admin_id}:{base_key}"[:200]
            previous = db.scalar(select(ReporterDeliveryLog).where(
                ReporterDeliveryLog.idempotency_key == key))
            if previous and previous.status == "delivered":
                continue
            if previous is None:
                previous = ReporterDeliveryLog(
                    reporter_id=reporter.id, tenant_id=None, bale_owner_id=user_id or None,
                    event_type=event_type, status="sending", payload_text=text,
                    attempts=1, idempotency_key=key)
                db.add(previous)
            else:
                previous.status, previous.error, previous.delivered_at = "sending", None, None
                previous.payload_text = text
                previous.attempts = (previous.attempts or 0) + 1
            db.flush()
            work.append((previous.id, admin_id, chat_id))
    if not work:
        return False
    sent_any = False
    client = None
    try:
        client = default_client_factory(token)
        for log_id, admin_id, chat_id in work:
            with session_scope() as db:
                admin = db.get(ReporterAdmin, admin_id)
                if (not admin or admin.status != "approved" or not admin.receive_enabled
                        or str(admin.bale_chat_id or "") != chat_id):
                    continue
            try:
                await client.send_message(chat_id, text)
            except Exception:
                with session_scope() as db:
                    log = db.get(ReporterDeliveryLog, log_id)
                    admin = db.get(ReporterAdmin, admin_id)
                    reporter = db.get(ReporterBot, reporter_id)
                    if log:
                        log.status, log.error = "failed", "delivery_failed"
                    if admin:
                        admin.last_error = "delivery_failed"
                    if reporter:
                        reporter.last_delivery_status, reporter.last_error = "failed", "delivery_failed"
                continue
            with session_scope() as db:
                log = db.get(ReporterDeliveryLog, log_id)
                admin = db.get(ReporterAdmin, admin_id)
                reporter = db.get(ReporterBot, reporter_id)
                now = utcnow()
                if log:
                    log.status, log.error, log.delivered_at = "delivered", None, now
                if admin:
                    admin.last_success_at, admin.last_error = now, None
                if reporter:
                    reporter.last_delivery_status = "delivered"
                    reporter.last_delivery_at = now
                    reporter.last_contact_at = now
                    reporter.last_error = ""
            sent_any = True
    finally:
        if client is not None:
            try:
                await client.aclose()
            except Exception:
                pass
    return sent_any


async def deliver_ai_chat_visit_report(*, visit_id: str, text: str, reply_markup=None) -> bool:
    """Deliver a visit report only through the dedicated AI Chat reporter.

    This path never calls ``deliver_report`` and therefore cannot fall back to
    the assistant/central reporter.  Each verified private admin gets its own
    idempotency record and a revoked destination is rechecked before I/O.
    """
    if os.getenv("ADVISOR24_AI_CHAT_REPORTER_ENABLED", "").lower() not in {"1", "true", "yes", "on"}:
        return False
    with session_scope() as db:
        reporter = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "ai_chat"))
        if reporter is not None:
            from . import reporter_control as _rc
            if not _rc.report_type_enabled(db, reporter, "ai_chat.visit.ready"):
                return False
        admins = db.scalars(select(AIChatReporterAdmin).where(
            AIChatReporterAdmin.reporter_id == (reporter.id if reporter else -1),
            AIChatReporterAdmin.status == "verified",
            AIChatReporterAdmin.bale_chat_id.is_not(None),
        ).order_by(AIChatReporterAdmin.id)).all()
        if reporter is not None:
            try:
                from . import reporter_control as _rc2
                allowed = _rc2.allowed_admin_bale_ids(db, reporter, "ai_chat.visit.ready")
                if allowed is not None:
                    admins = [row for row in admins if str(row.bale_user_id or "") in allowed]
            except Exception:
                pass
        if (not reporter or reporter.status != "active" or reporter.connection_status != "verified"
                or not reporter.token_ciphertext or not admins):
            record_log(
                level="WARNING", category="reporter.delivery", bot_id="__reporter__",
                message="ai_chat visit delivery skipped: ai_chat reporter bot or verified admin not configured",
            )
            return False
        try:
            token = decrypt_ai_chat_reporter_token(reporter.token_ciphertext)
        except Exception:
            return False
        reporter_id = reporter.id
        work = []
        for admin in admins:
            key = f"ai-chat-visit:{visit_id}:admin:{admin.id}"
            previous = db.scalar(select(ReporterDeliveryLog).where(ReporterDeliveryLog.idempotency_key == key))
            if previous and previous.status == "delivered":
                continue
            if previous is None:
                previous = ReporterDeliveryLog(reporter_id=reporter.id, tenant_id=None,
                    bale_owner_id=admin.bale_user_id, event_type="ai_chat.visit.ready",
                    status="sending", payload_text=text, attempts=1, idempotency_key=key)
                db.add(previous)
            else:
                previous.status, previous.payload_text = "sending", text
                previous.attempts = (previous.attempts or 0) + 1
            work.append((previous, admin.bale_chat_id))
        admin_by_destination = {admin.bale_chat_id: admin.id for admin in admins}
        db.flush()
        work = [(previous.id, destination) for previous, destination in work]
    if not work:
        return True
    sent = False
    client = None
    try:
        client = default_client_factory(token)
        for log_id, destination in work:
            with session_scope() as db:
                row = db.get(AIChatReporterAdmin, admin_by_destination.get(destination, -1))
                if not row or row.status != "verified" or row.bale_chat_id != destination:
                    continue
            try:
                await client.send_message(destination, text, reply_markup=reply_markup)
            except Exception:
                if log_id:
                    with session_scope() as db:
                        log = db.get(ReporterDeliveryLog, log_id)
                        if log:
                            log.status, log.error = "failed", "delivery_failed"
                continue
            if log_id:
                with session_scope() as db:
                    log = db.get(ReporterDeliveryLog, log_id)
                    if log:
                        log.status, log.delivered_at = "delivered", utcnow()
                    reporter_row = db.get(ReporterBot, reporter_id)
                    if reporter_row:
                        reporter_row.last_delivery_status = "delivered"
                        reporter_row.last_delivery_at = utcnow()
                        reporter_row.last_contact_at = utcnow()
                        reporter_row.last_error = ""
                    try:
                        from .models import ReporterAdmin as _RA2
                        legacy_id = admin_by_destination.get(destination)
                        legacy_admin = db.get(AIChatReporterAdmin, legacy_id) if legacy_id else None
                        if legacy_admin:
                            admin_row = db.scalar(select(_RA2).where(
                                _RA2.reporter_id == reporter_id,
                                _RA2.bale_user_id == str(legacy_admin.bale_user_id),
                            ))
                            if admin_row:
                                admin_row.last_success_at = utcnow()
                                admin_row.last_error = None
                    except Exception:
                        pass
            sent = True
    finally:
        if client is not None:
            try:
                await client.aclose()
            except Exception:
                pass
    return sent


async def deliver_ai_chat_visit_to_advisor(*, visit_id: str, advisor_id: int,
                                           database_path: str, text: str) -> bool:
    """Deliver one already-assigned case to the selected verified advisor only."""
    if os.getenv("ADVISOR24_AI_CHAT_REPORTER_ENABLED", "").lower() not in {"1", "true", "yes", "on"}:
        return False
    import sqlite3
    try:
        with sqlite3.connect(database_path) as crm_db:
            crm_db.row_factory = sqlite3.Row
            current = crm_db.execute(
                "SELECT status, advisor_tenant_id,customer_id,conversation_id,property_code FROM chat_central_visits WHERE id=?", (visit_id,)
            ).fetchone()
            if not current:
                return False
            tables={row[0] for row in crm_db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            timing_line = ""
            if "chat_central_visit_outbox" in tables:
                snapshot = crm_db.execute("SELECT requirements FROM chat_central_visit_outbox WHERE visit_id=?", (visit_id,)).fetchone()
                timing = json.loads(snapshot[0] or "{}").get("purchase_timing") if snapshot else None
                if timing:
                    timing_line = f"مهلت خرید مشتری: {timing}\n"
            if "chat_central_visit_items" in tables:
                items=[json.loads(row[0]) for row in crm_db.execute(
                    "SELECT summary_json FROM chat_central_visit_items WHERE visit_id=? ORDER BY selected_at,property_code",(visit_id,)).fetchall()]
            else:
                items=[{"code":current["property_code"]}]
            intake=crm_db.execute("SELECT name_ciphertext FROM chat_customer_intake WHERE workspace=? AND customer_id=?",
                                  ("org:melketabriz",current["customer_id"])).fetchone() if "chat_customer_intake" in tables else None
            phone_row=crm_db.execute("SELECT contact_ciphertext FROM chat_identities WHERE workspace=? AND customer_id=? AND identity_kind='mobile'",
                                     ("org:melketabriz",current["customer_id"])).fetchone() if "chat_identities" in tables else None
            phone_consent=bool(crm_db.execute("SELECT 1 FROM chat_consents WHERE workspace=? AND customer_id=? AND purpose='phone_contact' AND withdrawn_at IS NULL",
                                              ("org:melketabriz",current["customer_id"])).fetchone()) if "chat_consents" in tables else False
    except Exception:
        return False
    with session_scope() as db:
        reporter = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "ai_chat"))
        advisors = db.scalars(select(AIChatAdvisor).where(
            AIChatAdvisor.tenant_id == advisor_id, AIChatAdvisor.organization_id == "melketabriz",
            AIChatAdvisor.status == "verified", AIChatAdvisor.bale_chat_id.is_not(None)).limit(2)).all()
        advisor = advisors[0] if len(advisors) == 1 else None
        if (not reporter or reporter.status != "active" or reporter.connection_status != "verified"
                or not reporter.token_ciphertext or not advisor or not current
                or current[0] != "assigned" or current[1] != advisor.tenant_id):
            return False
        from cryptography.fernet import Fernet, InvalidToken
        customer_name="ثبت نشده"
        name_key=os.getenv("AI_CHAT_CONTACT_ENCRYPTION_KEY","").strip()
        if intake and intake[0] and name_key:
            try: customer_name=Fernet(name_key.encode()).decrypt(intake[0].encode()).decode()
            except (ValueError,InvalidToken): pass
        phone="ثبت نشده"
        contact_key=os.getenv("ADVISOR24_CENTRAL_CONTACT_KEY","").strip()
        if phone_consent and phone_row and phone_row[0] and contact_key:
            try: phone=Fernet(contact_key.encode()).decrypt(phone_row[0].encode()).decode()
            except (ValueError,InvalidToken): pass
        lines=[f"{index}. کد {item.get('code','')} — {item.get('area_name') or item.get('area') or 'منطقه ثبت نشده'} — "
               f"{item.get('space_text') or item.get('space') or 'متراژ ثبت نشده'} — {item.get('price_text') or item.get('price') or 'قیمت ثبت نشده'}"
               for index,item in enumerate(items,1)]
        text=("سلام 🌷\n\nیک درخواست بازدید جدید از طرف ملک تبریز به شما تخصیص داده شد.\n\n"
              f"{timing_line}مشتری: {customer_name}\nشماره تماس مجاز: {phone}\n\nفایل‌های مورد درخواست:\n"+"\n".join(lines)+"\n\nلطفاً برای هماهنگی بازدید اقدام کنید. 🤝")
        key = f"ai-chat-visit-advisor:{visit_id}:{advisor_id}"
        previous = db.scalar(select(ReporterDeliveryLog).where(ReporterDeliveryLog.idempotency_key == key))
        if previous and previous.status == "delivered":
            return True
        try:
            token = decrypt_ai_chat_reporter_token(reporter.token_ciphertext)
        except Exception:
            return False
        if previous is None:
            previous = ReporterDeliveryLog(reporter_id=reporter.id, tenant_id=advisor.tenant_id,
                bale_owner_id=advisor.bale_user_id, event_type="ai_chat.visit.advisor",
                status="sending", payload_text=text, attempts=1, idempotency_key=key)
            db.add(previous)
        else:
            previous.status, previous.payload_text = "sending", text
            previous.attempts = (previous.attempts or 0) + 1
        db.flush()
        log_id, destination = previous.id, advisor.bale_chat_id
    client = None
    try:
        client = default_client_factory(token)
        await client.send_message(destination, text)
    except Exception:
        with session_scope() as db:
            row = db.get(ReporterDeliveryLog, log_id)
            if row:
                row.status, row.error = "failed", "advisor_delivery_failed"
        return False
    finally:
        if client is not None:
            try:
                await client.aclose()
            except Exception:
                pass
    with session_scope() as db:
        row = db.get(ReporterDeliveryLog, log_id)
        if row:
            row.status, row.delivered_at = "delivered", utcnow()
    return True


async def deliver_ai_chat_sale_report(*, sale_id: str, text: str, reply_markup=None) -> bool:
    """Deliver a sale-file report only through the dedicated AI Chat reporter.

    Mirrors :func:`deliver_ai_chat_visit_report`: the assistant/central reporter
    is never a fallback, every verified private admin gets their own
    idempotency record (so a sale report is sent once per admin), and a revoked
    destination is rechecked before I/O.
    """
    if os.getenv("ADVISOR24_AI_CHAT_REPORTER_ENABLED", "").lower() not in {"1", "true", "yes", "on"}:
        return False
    with session_scope() as db:
        reporter = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "ai_chat"))
        if reporter is not None:
            from . import reporter_control as _rc
            if not _rc.report_type_enabled(db, reporter, "ai_chat.sale.ready"):
                return False
        admins = db.scalars(select(AIChatReporterAdmin).where(
            AIChatReporterAdmin.reporter_id == (reporter.id if reporter else -1),
            AIChatReporterAdmin.status == "verified",
            AIChatReporterAdmin.bale_chat_id.is_not(None),
        ).order_by(AIChatReporterAdmin.id)).all()
        if reporter is not None:
            try:
                from . import reporter_control as _rc2
                allowed = _rc2.allowed_admin_bale_ids(db, reporter, "ai_chat.sale.ready")
                if allowed is not None:
                    admins = [row for row in admins if str(row.bale_user_id or "") in allowed]
            except Exception:
                pass
        if (not reporter or reporter.status != "active" or reporter.connection_status != "verified"
                or not reporter.token_ciphertext or not admins):
            record_log(
                level="WARNING", category="reporter.delivery", bot_id="__reporter__",
                message="ai_chat sale delivery skipped: ai_chat reporter bot or verified admin not configured",
            )
            return False
        try:
            token = decrypt_ai_chat_reporter_token(reporter.token_ciphertext)
        except Exception:
            return False
        reporter_id = reporter.id
        work = []
        for admin in admins:
            key = f"ai-chat-sale:{sale_id}:admin:{admin.id}"
            previous = db.scalar(select(ReporterDeliveryLog).where(ReporterDeliveryLog.idempotency_key == key))
            if previous and previous.status == "delivered":
                continue
            if previous is None:
                previous = ReporterDeliveryLog(reporter_id=reporter.id, tenant_id=None,
                    bale_owner_id=admin.bale_user_id, event_type="ai_chat.sale.ready",
                    status="sending", payload_text=text, attempts=1, idempotency_key=key)
                db.add(previous)
            else:
                previous.status, previous.payload_text = "sending", text
                previous.attempts = (previous.attempts or 0) + 1
            work.append((previous, admin.bale_chat_id))
        admin_by_destination = {admin.bale_chat_id: admin.id for admin in admins}
        db.flush()
        work = [(previous.id, destination) for previous, destination in work]
    if not work:
        return True
    sent = False
    client = None
    try:
        client = default_client_factory(token)
        for log_id, destination in work:
            with session_scope() as db:
                row = db.get(AIChatReporterAdmin, admin_by_destination.get(destination, -1))
                if not row or row.status != "verified" or row.bale_chat_id != destination:
                    continue
            try:
                await client.send_message(destination, text, reply_markup=reply_markup)
            except Exception:
                if log_id:
                    with session_scope() as db:
                        log = db.get(ReporterDeliveryLog, log_id)
                        if log:
                            log.status, log.error = "failed", "delivery_failed"
                continue
            if log_id:
                with session_scope() as db:
                    log = db.get(ReporterDeliveryLog, log_id)
                    if log:
                        log.status, log.delivered_at = "delivered", utcnow()
                    reporter_row = db.get(ReporterBot, reporter_id)
                    if reporter_row:
                        reporter_row.last_delivery_status = "delivered"
                        reporter_row.last_delivery_at = utcnow()
                        reporter_row.last_contact_at = utcnow()
                        reporter_row.last_error = ""
                    try:
                        legacy_id = admin_by_destination.get(destination)
                        legacy_admin = db.get(AIChatReporterAdmin, legacy_id) if legacy_id else None
                        if legacy_admin:
                            admin_row = db.scalar(select(ReporterAdmin).where(
                                ReporterAdmin.reporter_id == reporter_id,
                                ReporterAdmin.bale_user_id == str(legacy_admin.bale_user_id),
                            ))
                            if admin_row:
                                admin_row.last_success_at = utcnow()
                                admin_row.last_error = None
                    except Exception:
                        pass
            sent = True
    finally:
        if client is not None:
            try:
                await client.aclose()
            except Exception:
                pass
    return sent


async def deliver_ai_chat_sale_to_advisor(*, sale_id: str, advisor_id: int,
                                          database_path: str, text: str = "") -> bool:
    """Deliver one already-assigned sale file to the selected verified advisor only."""
    if os.getenv("ADVISOR24_AI_CHAT_REPORTER_ENABLED", "").lower() not in {"1", "true", "yes", "on"}:
        return False
    import sqlite3
    try:
        with sqlite3.connect(database_path) as crm_db:
            crm_db.row_factory = sqlite3.Row
            current = crm_db.execute(
                "SELECT status, advisor_tenant_id, customer_id, conversation_id, workflow_status, requirements "
                "FROM chat_central_sale_requests WHERE id=?", (sale_id,)
            ).fetchone()
            if not current:
                return False
            tables = {row[0] for row in crm_db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            intake = crm_db.execute("SELECT name_ciphertext FROM chat_customer_intake WHERE workspace=? AND customer_id=?",
                                    ("org:melketabriz", current["customer_id"])).fetchone() if "chat_customer_intake" in tables else None
            phone_row = crm_db.execute("SELECT contact_ciphertext FROM chat_identities WHERE workspace=? AND customer_id=? AND identity_kind='mobile'",
                                       ("org:melketabriz", current["customer_id"])).fetchone() if "chat_identities" in tables else None
            phone_consent = bool(crm_db.execute("SELECT 1 FROM chat_consents WHERE workspace=? AND customer_id=? AND purpose='phone_contact' AND withdrawn_at IS NULL",
                                                ("org:melketabriz", current["customer_id"])).fetchone()) if "chat_consents" in tables else False
    except Exception:
        return False
    try:
        needs = json.loads(current["requirements"] or "{}")
    except (TypeError, ValueError):
        needs = {}
    with session_scope() as db:
        reporter = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "ai_chat"))
        advisors = db.scalars(select(AIChatAdvisor).where(
            AIChatAdvisor.tenant_id == advisor_id, AIChatAdvisor.organization_id == "melketabriz",
            AIChatAdvisor.status == "verified", AIChatAdvisor.bale_chat_id.is_not(None)).limit(2)).all()
        advisor = advisors[0] if len(advisors) == 1 else None
        if (not reporter or reporter.status != "active" or reporter.connection_status != "verified"
                or not reporter.token_ciphertext or not advisor or not current
                or current[0] != "assigned" or current[1] != advisor.tenant_id):
            return False
        from . import reporter_control
        if not reporter_control.report_type_enabled(db, reporter, "ai_chat.sale.advisor"):
            return False
        from cryptography.fernet import Fernet, InvalidToken
        customer_name = "ثبت نشده"
        name_key = os.getenv("AI_CHAT_CONTACT_ENCRYPTION_KEY", "").strip()
        if intake and intake[0] and name_key:
            try:
                customer_name = Fernet(name_key.encode()).decrypt(intake[0].encode()).decode()
            except (ValueError, InvalidToken):
                pass
        phone = "ثبت نشده"
        contact_key = (os.getenv("ADVISOR24_CENTRAL_CONTACT_KEY", "").strip()
                       or os.getenv("AI_CHAT_CONTACT_ENCRYPTION_KEY", "").strip())
        if phone_consent and phone_row and phone_row[0] and contact_key:
            try:
                phone = Fernet(contact_key.encode()).decrypt(phone_row[0].encode()).decode()
            except (ValueError, InvalidToken):
                pass
        from .central_customer import SALE_PROPERTY_LABELS_FA, SALE_WORKFLOW_FA
        from .central_customer import format_sale_price_text
        property_label = (needs.get("sell_property_label")
                          or SALE_PROPERTY_LABELS_FA.get(needs.get("sell_property_type", ""), "ثبت نشده"))
        area_text = needs.get("sell_area") or "ثبت نشده"
        price_text = format_sale_price_text(needs) or "ثبت نشده"
        timing = needs.get("sell_timing") or "ثبت نشده"
        specs = needs.get("sell_specs") or "ثبت نشده"
        code = "SELL-" + str(sale_id)[:6].upper()
        workflow_text = SALE_WORKFLOW_FA.get(current["workflow_status"] or "submitted", "درخواست فروش ثبت شده")
        lines = [
            "سلام 🌷",
            "",
            "یک درخواست فروش جدید از طرف ملک تبریز به شما تخصیص داده شد.",
            "",
            f"🆔 شناسه درخواست: {code}",
            f"🏷 نوع ملک: {property_label}",
            f"📍 منطقه: {area_text}",
            f"💰 قیمت مدنظر: {price_text}",
            "خرید و فروش هم‌زمان" if needs.get("source_path") == "buy_sell" else "فقط فروش",
            f"⏱ فوریت فروش: {timing}",
            f"📝 توضیحات: {specs}",
            f"📌 وضعیت: {workflow_text}",
            "",
            f"👤 نام فروشنده: {customer_name}",
            f"📞 شماره تماس مجاز: {phone}",
            "",
            "لطفاً برای پیگیری و هماهنگی با فروشنده اقدام کنید. 🤝",
        ]
        text = "\n".join(lines)
        key = f"ai-chat-sale-advisor:{sale_id}:{advisor_id}"
        previous = db.scalar(select(ReporterDeliveryLog).where(ReporterDeliveryLog.idempotency_key == key))
        if previous and previous.status == "delivered":
            return True
        try:
            token = decrypt_ai_chat_reporter_token(reporter.token_ciphertext)
        except Exception:
            return False
        if previous is None:
            previous = ReporterDeliveryLog(reporter_id=reporter.id, tenant_id=advisor.tenant_id,
                bale_owner_id=advisor.bale_user_id, event_type="ai_chat.sale.advisor",
                status="sending", payload_text=text, attempts=1, idempotency_key=key)
            db.add(previous)
        else:
            previous.status, previous.payload_text = "sending", text
            previous.attempts = (previous.attempts or 0) + 1
        db.flush()
        log_id, destination = previous.id, advisor.bale_chat_id
    client = None
    try:
        client = default_client_factory(token)
        await client.send_message(destination, text)
    except Exception:
        with session_scope() as db:
            row = db.get(ReporterDeliveryLog, log_id)
            if row:
                row.status, row.error = "failed", "advisor_delivery_failed"
        return False
    finally:
        if client is not None:
            try:
                await client.aclose()
            except Exception:
                pass
    with session_scope() as db:
        row = db.get(ReporterDeliveryLog, log_id)
        if row:
            row.status, row.delivered_at = "delivered", utcnow()
    return True


def _tenant_idempotency_key(tenant_id: int, key: str) -> str:
    prefix = f"tenant:{tenant_id}:"
    value = prefix + str(key)
    if len(value) <= 200:
        return value
    digest = hashlib.sha256(str(key).encode("utf-8")).hexdigest()
    return prefix + digest


def _find_delivery_log(db, tenant_id: int, key: str,
                       legacy_key: str | None) -> ReporterDeliveryLog | None:
    row = db.scalar(select(ReporterDeliveryLog).where(
        ReporterDeliveryLog.tenant_id == tenant_id,
        ReporterDeliveryLog.idempotency_key == key,
    ))
    if row or not legacy_key or legacy_key == key:
        return row
    row = db.scalar(select(ReporterDeliveryLog).where(
        ReporterDeliveryLog.tenant_id == tenant_id,
        ReporterDeliveryLog.idempotency_key == legacy_key,
    ))
    if row:
        row.idempotency_key = key
    return row


async def retry_failed_reports(limit: int = 20, *, bot_ids: set[str] | None = None) -> int:
    """Retry durable reporter failures without touching advisor-bot replies."""
    with session_scope() as db:
        # A newly registered bot must not replay a previous reporter's history.
        from sqlalchemy import func
        registered_at = db.scalar(select(func.max(AdminAudit.created_at)).where(AdminAudit.action == "reporter.configured", AdminAudit.target == "central"))
        rows = db.scalars(
            select(ReporterDeliveryLog)
            .where(ReporterDeliveryLog.status == "failed", ReporterDeliveryLog.attempts < 5,
                   ReporterDeliveryLog.payload_text != "",
                   ReporterDeliveryLog.event_type.in_(tuple(
                       event for event in REPORTER_EVENT_CATEGORIES
                       if event not in {"ai_chat.lead", "org.mission.report", "org.visit.ready"})))
            .where(ReporterDeliveryLog.created_at >= registered_at if registered_at else True)
            .where(ReporterDeliveryLog.tenant_id.in_(select(Tenant.id).where(Tenant.bot_id.in_(bot_ids))) if bot_ids is not None else True)
            .order_by(ReporterDeliveryLog.created_at)
            .limit(max(1, min(limit, 100)))
        ).all()
        work = [(row.tenant_id, row.event_type, row.payload_text, row.idempotency_key) for row in rows if row.tenant_id and row.idempotency_key]
    delivered = 0
    for tenant_id, event_type, text, key in work:
        if await deliver_report(
            tenant_id=tenant_id, event_type=event_type, text=text,
            idempotency_key=key, _idempotency_key_scoped=True,
        ):
            delivered += 1
    with session_scope() as db:
        extra_rows = db.scalars(
            select(ReporterRecipientDelivery)
            .where(ReporterRecipientDelivery.status == "failed",
                   ReporterRecipientDelivery.attempts < 5,
                   ReporterRecipientDelivery.payload_text != "")
            .where(ReporterRecipientDelivery.tenant_id.in_(select(Tenant.id).where(Tenant.bot_id.in_(bot_ids))) if bot_ids is not None else True)
            .order_by(ReporterRecipientDelivery.created_at)
            .limit(max(0, min(limit, 100)))
        ).all()
        extra_work = [(row.recipient_id, row.event_type, row.payload_text, row.idempotency_key)
                      for row in extra_rows if row.recipient_id]
    for recipient_id, event_type, payload, key in extra_work:
        if await _deliver_recipient(recipient_id=recipient_id, event_type=event_type,
                                    text=payload, idempotency_key=key,
                                    _idempotency_key_scoped=True):
            delivered += 1
    return delivered
