"""Central reporter delivery, kept separate from customer bot runtime."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os

from sqlalchemy import select

from .bale import default_client_factory
from .db import session_scope
from .app_logging import record_log
from .models import AdminAudit, BaleOwnerIdentity, Owner, ReporterBot, ReporterDeliveryLog, Tenant
from .security import decrypt_token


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
    bot_id = str(os.getenv("BOT_RUNTIME_ID", "")).strip()
    if not bot_id:
        return False
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
        tenant_id = tenant.id if tenant else None
        source_name = (tenant.display_name or bot_id) if tenant else bot_id
    if tenant_id is None:
        return False
    text = f"🤖 بات منبع: {source_name} ({bot_id})\n{text}"
    return await deliver_report(tenant_id=tenant_id, event_type=event_type,
                                text=text, idempotency_key=idempotency_key)


def capture_reporter_start(*, bale_user_id: object, bale_chat_id: object,
                           chat_type: str = "private", expected_reporter_id: str | None = None) -> bool:
    """Persist a reporter private-chat destination after a trusted /start update."""
    user_id = str(bale_user_id or "").strip()
    chat_id = str(bale_chat_id or "").strip()
    if not user_id or not chat_id or chat_type != "private":
        record_log(level="WARNING", category="reporter.identity", bot_id="__reporter__", message="reporter /start rejected: private verified identity required")
        return False
    with session_scope() as db:
        reporter = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
        if not reporter or not reporter.bale_bot_id or not reporter.token_ciphertext:
            return False
        if expected_reporter_id is not None and str(reporter.bale_bot_id) != str(expected_reporter_id):
            return False
        identity = db.scalar(select(BaleOwnerIdentity).where(
            BaleOwnerIdentity.bale_user_id == user_id,
            BaleOwnerIdentity.status == "verified",
        ))
        if not identity:
            record_log(level="WARNING", category="reporter.identity", bot_id="__reporter__", message="reporter destination rejected: owner identity not verified")
            return False
        tenant = db.get(Tenant, identity.tenant_id)
        owner = db.get(Owner, identity.owner_id) if identity.owner_id else None
        if not tenant or not owner or not owner.is_active or tenant.owner_id != identity.owner_id:
            record_log(level="WARNING", category="reporter.identity", bot_id="__reporter__", message="reporter destination rejected: inactive or mismatched owner")
            return False
        # Keep the advisor-side chat identity intact; reporter chat is separate.
        identity.last_seen_at = utcnow()
        try:
            config = json.loads(tenant.config_json or "{}")
            if not isinstance(config, dict):
                config = {}
        except (TypeError, ValueError):
            config = {}
        config["reporter_chat_id"] = chat_id
        config["reporter_bale_bot_id"] = reporter.bale_bot_id
        tenant.config_json = json.dumps(config, ensure_ascii=False, separators=(",", ":"))
        db.add(AdminAudit(owner_id=owner.id, action="reporter.owner_chat_captured",
                          target=tenant.bot_id,
                          detail="verified reporter private chat captured after /start"))
    return True


async def deliver_report(*, tenant_id: int, event_type: str, text: str, idempotency_key: str | None = None) -> bool:
    """Send one administrative report only to the verified owner of one tenant.

    This function never reads a tenant token. It uses only the singleton reporter
    token and a target derived from the tenant's verified owner identity.
    """
    client = None
    with session_scope() as db:
        reporter = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "central"))
        tenant = db.get(Tenant, tenant_id)
        owner = db.scalar(select(BaleOwnerIdentity).where(
            BaleOwnerIdentity.tenant_id == tenant_id,
            BaleOwnerIdentity.status == "verified",
        )) if tenant else None
        platform_owner = db.get(Owner, tenant.owner_id) if tenant and tenant.owner_id else None
        if (not reporter or reporter.status != "active" or not reporter.token_ciphertext or not tenant or not owner
                or not platform_owner or not platform_owner.is_active or owner.owner_id != tenant.owner_id):
            record_log(level="WARNING", category="reporter.delivery", bot_id="__reporter__", message="report delivery skipped: reporter or verified owner unavailable")
            return False
        # A user identity is not automatically a private chat destination in
        # Bale. The reporter must receive /start in a private chat first.
        try:
            destination = json.loads(tenant.config_json or "{}")
        except (TypeError, ValueError):
            destination = {}
        target = str(destination.get("reporter_chat_id") or "").strip() if destination.get("reporter_bale_bot_id") == reporter.bale_bot_id else ""
        if not target:
            reporter.last_delivery_status = "failed"
            reporter.last_delivery_at = utcnow()
            reporter.last_error = "owner_private_chat_unverified"
            record_log(level="WARNING", category="reporter.delivery", bot_id="__reporter__", message="report delivery failed: owner private chat is not verified")
            if idempotency_key and not db.scalar(select(ReporterDeliveryLog).where(
                    ReporterDeliveryLog.idempotency_key == idempotency_key)):
                db.add(ReporterDeliveryLog(
                    reporter_id=reporter.id, tenant_id=tenant.id,
                    bale_owner_id=owner.bale_user_id, event_type=event_type,
                    status="failed", error="owner_private_chat_unverified", payload_text=text, attempts=1,
                    idempotency_key=idempotency_key,
                ))
            return False
        if idempotency_key:
            previous = db.scalar(select(ReporterDeliveryLog).where(ReporterDeliveryLog.idempotency_key == idempotency_key))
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
                    reporter_id=reporter.id, tenant_id=tenant.id, bale_owner_id=owner.bale_user_id,
                    event_type=event_type, status="sending", payload_text=text, attempts=1, idempotency_key=idempotency_key,
                )
                db.add(log)
        else:
            log = ReporterDeliveryLog(
                reporter_id=reporter.id, tenant_id=tenant.id, bale_owner_id=owner.bale_user_id,
                event_type=event_type, status="sending", payload_text=text, attempts=1, idempotency_key=None,
            )
            db.add(log)
        db.flush()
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
        await client.send_message(target, text)
    except Exception:
        record_log(level="ERROR", category="reporter.delivery", bot_id="__reporter__", message="report delivery failed: Bale request error")
        with session_scope() as db:
            log = db.get(ReporterDeliveryLog, log.id)
            reporter = db.get(ReporterBot, reporter.id)
            if log:
                log.status = "failed"
                log.error = "delivery_failed"
            if reporter:
                reporter.last_delivery_status = "failed"
                reporter.last_delivery_at = utcnow()
                reporter.last_error = "delivery_failed"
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
            reporter.last_error = ""
    record_log(level="INFO", category="reporter.delivery", bot_id="__reporter__", message="report delivered")
    return True


async def retry_failed_reports(limit: int = 20) -> int:
    """Retry durable reporter failures without touching advisor-bot replies."""
    with session_scope() as db:
        # A newly registered bot must not replay a previous reporter's history.
        from sqlalchemy import func
        registered_at = db.scalar(select(func.max(AdminAudit.created_at)).where(AdminAudit.action == "reporter.configured", AdminAudit.target == "central"))
        rows = db.scalars(
            select(ReporterDeliveryLog)
            .where(ReporterDeliveryLog.status == "failed", ReporterDeliveryLog.attempts < 5,
                   ReporterDeliveryLog.payload_text != "")
            .where(ReporterDeliveryLog.created_at >= registered_at if registered_at else True)
            .order_by(ReporterDeliveryLog.created_at)
            .limit(max(1, min(limit, 100)))
        ).all()
        work = [(row.tenant_id, row.event_type, row.payload_text, row.idempotency_key) for row in rows if row.tenant_id and row.idempotency_key]
    delivered = 0
    for tenant_id, event_type, text, key in work:
        if await deliver_report(tenant_id=tenant_id, event_type=event_type, text=text, idempotency_key=key):
            delivered += 1
    return delivered
