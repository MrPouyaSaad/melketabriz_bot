"""Private-command intake for the platform-level reporter bot."""
from __future__ import annotations

import re
import os

from sqlalchemy import select

from core.app_logging import record_log
from core.reporter import reporter_owner_command


_COMMAND = re.compile(r"^/(start|stop|advisor_add|advisor_list)(?:@[A-Za-z0-9_]+)?$", re.IGNORECASE)
_VISIT_CALLBACK = re.compile(r"^ai_visit:([0-9a-f]{32}):(choose|advisor|confirm|cancel):(\d+)?$")
_SALE_CALLBACK = re.compile(r"^ai_sale:([0-9a-f]{32}):(accept|choose|advisor|confirm|cancel):(\d+)?$")
_ADVISOR_INVITE_CALLBACK = re.compile(r"^aiadv:(accept|decline):([A-Za-z0-9_-]{20,80})$")
_TEST_CALLBACK = re.compile(r"^ai_chat_test:(\d+):([A-Za-z0-9_-]{20,80})$")
_ADVISOR_MENU_CALLBACK = re.compile(r"^ai_advisor:(add|list|stats)$")


def _engine7():
    from core.db import engine as _eng7
    return _eng7


def _open_reporter_access_db():
    """Open the configured reporter-access store; tests replace this function."""
    path = os.getenv("ADVISOR24_AI_CHAT_REPORTER_ACCESS_DB", "").strip()
    if not path:
        return None
    import sqlite3
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    return db


def _owner_context(sender_id, expected_reporter_id):
    """Resolve the callback owner and organization from server-side identity."""
    from core.db import session_scope
    from core.models import BaleOwnerIdentity, Owner, ReporterBot, Tenant
    from core.org_core import ORG_ID, Organization
    with session_scope() as db:
        # AI Chat callbacks must authenticate against the dedicated reporter;
        # the central reporter identity is intentionally never a fallback.
        reporter = db.scalar(select(ReporterBot).where(ReporterBot.singleton_key == "ai_chat"))
        org = db.get(Organization, ORG_ID)
        owner = db.get(Owner, org.owner_id) if org and org.owner_id else None
        identity = db.scalar(select(BaleOwnerIdentity).where(
            BaleOwnerIdentity.owner_id == (owner.id if owner else -1),
            BaleOwnerIdentity.bale_user_id == str(sender_id),
            BaleOwnerIdentity.status == "verified",
            BaleOwnerIdentity.reporter_enabled.is_(True),
            BaleOwnerIdentity.reporter_bot_id == str(expected_reporter_id),
        )) if owner else None
        if not reporter or str(reporter.bale_bot_id) != str(expected_reporter_id):
            return None
        if not owner or not owner.is_active or owner.role != "owner" or identity is None:
            return None
        from core.models import AIChatAdvisor
        advisor_ids = select(AIChatAdvisor.tenant_id).where(
            AIChatAdvisor.owner_id == owner.id, AIChatAdvisor.organization_id == ORG_ID,
            AIChatAdvisor.status == "verified", AIChatAdvisor.tenant_id.is_not(None))
        advisors = db.scalars(select(Tenant).where(
            Tenant.id.in_(advisor_ids), Tenant.owner_id == owner.id,
            Tenant.bot_type == "advisor", Tenant.status == "active"
        ).order_by(Tenant.display_name, Tenant.id)).all()
        return owner.id, [(row.id, row.display_name or row.bot_id) for row in advisors]


async def _sale_callback(call, client, *, expected_reporter_id):
    """Inline callbacks of a sale-file report card (accept / assign / cancel)."""
    data = str(getattr(call, "data", "") or "")
    match = _SALE_CALLBACK.fullmatch(data)
    if not match:
        return False
    message = getattr(call, "message", None)
    chat = getattr(message, "chat", None)
    sender = getattr(call, "from_user", None)
    context = _owner_context(getattr(sender, "id", None), expected_reporter_id)
    if not context or chat is None:
        if client is not None:
            await client.answer_callback_query(getattr(call, "id", ""), text="مجوز مالک تأیید نشد.")
        return True
    owner_id, advisors = context
    sale_id, action, selected = match.group(1), match.group(2), match.group(3)
    database = os.getenv("AI_CHAT_DB_PATH", "").strip()
    if action == "accept":
        result, error_code = None, None
        if database:
            from ai_chat.core.ai_chat_store import ChatStore
            from core.central_customer import CentralCRM, CRMError
            try:
                result = CentralCRM(ChatStore(database)).update_sale_status(sale_id, owner_id, "accepted")
            except CRMError as exc:
                error_code = exc.detail.get("code", "error")
            except ValueError:
                error_code = "error"
        if client is not None:
            if result:
                await client.answer_callback_query(getattr(call, "id", ""), text="پذیرش ثبت شد؛ پیگیری آغاز شد.")
                message_id = getattr(message, "message_id", None)
                if message_id is not None and hasattr(client, "edit_message_text"):
                    from bot.keyboards import kb
                    await client.edit_message_text(
                        getattr(chat, "id"), message_id,
                        f"✅ درخواست {sale_id[:6].upper()} پذیرفته شد و در حال پیگیری است.",
                        reply_markup=kb([[{"text": "تخصیص به مشاور", "callback_data": f"ai_sale:{sale_id}:choose"}]]))
                else:
                    await client.send_message(getattr(chat, "id"), "پذیرش ثبت شد؛ پیگیری آغاز شد.")
            else:
                await client.answer_callback_query(getattr(call, "id", ""), text="این پرونده قابل پذیرش نیست.")
        return True
    if action == "choose":
        from bot.keyboards import kb
        rows = [[{"text": name, "callback_data": f"ai_sale:{sale_id}:advisor:{advisor_id}"}]
                for advisor_id, name in advisors]
        if client is not None:
            await client.answer_callback_query(getattr(call, "id", ""))
            await client.send_message(getattr(chat, "id"), "مشاور فعال را انتخاب کنید:", reply_markup=kb(rows))
        return True
    if action == "cancel":
        from bot.keyboards import kb
        if client is not None:
            await client.answer_callback_query(getattr(call, "id", ""), text="تخصیص لغو شد.")
            message_id = getattr(message, "message_id", None)
            if message_id is not None and hasattr(client, "edit_message_text"):
                await client.edit_message_text(getattr(chat, "id"), message_id,
                    f"درخواست فروش {sale_id[:6].upper()} هنوز در انتظار تخصیص مشاور است.",
                    reply_markup=kb([[{"text": "تخصیص مشاور", "callback_data": f"ai_sale:{sale_id}:choose"}]]))
        return True
    advisor_id = int(selected or 0)
    if not any(item_id == advisor_id for item_id, _ in advisors):
        if client is not None:
            await client.answer_callback_query(getattr(call, "id", ""), text="مشاور معتبر نیست.")
        return True
    if action == "advisor":
        from bot.keyboards import kb
        summary_lines = []
        if database:
            try:
                from ai_chat.core.ai_chat_store import ChatStore
                from core.central_customer import CentralCRM
                sale = next((item for item in CentralCRM(ChatStore(database)).sale_requests()
                             if item.get("id") == sale_id), None)
                if sale:
                    details = sale.get("requirements_summary") or {}
                    summary_lines = [
                        f"🆔 {sale.get('sale_code', sale_id[:6].upper())}",
                        f"🏷 نوع ملک: {details.get('sell_property_label') or details.get('sell_property_type') or '—'}",
                        f"📍 منطقه: {details.get('sell_area') or '—'}",
                        f"⏱ فوریت فروش: {details.get('sell_timing') or '—'}",
                    ]
            except Exception:
                summary_lines = []
        if client is not None:
            await client.answer_callback_query(getattr(call, "id", ""))
            summary = (f"مشاور انتخاب‌شده: {dict(advisors).get(advisor_id)}\n"
                       + "\n".join(summary_lines)
                       + "\nبرای ثبت تخصیص، تأیید کنید.")
            markup = kb([[{"text": "تأیید تخصیص", "callback_data": f"ai_sale:{sale_id}:confirm:{advisor_id}"}],
                         [{"text": "لغو", "callback_data": f"ai_sale:{sale_id}:cancel"}]])
            message_id = getattr(message, "message_id", None)
            if message_id is not None and hasattr(client, "edit_message_text"):
                await client.edit_message_text(getattr(chat, "id"), message_id, summary, reply_markup=markup)
            else:
                await client.send_message(getattr(chat, "id"), summary, reply_markup=markup)
        return True
    from ai_chat.core.ai_chat_store import ChatStore
    from core.central_customer import CentralCRM, CRMError
    try:
        crm = CentralCRM(ChatStore(database))
        result = crm.assign_sale(sale_id, owner_id, advisor_id)
    except CRMError:
        result = None
        if database:
            try:
                with CentralCRM(ChatStore(database)).transaction(write=False) as crm_db:
                    current = crm_db.execute(
                        "SELECT status,advisor_tenant_id FROM chat_central_sale_requests WHERE id=?", (sale_id,)
                    ).fetchone()
                if current and current[0] == "assigned" and current[1] == advisor_id:
                    result = {"id": sale_id, "status": "assigned", "advisor_tenant_id": advisor_id, "duplicate": True}
            except Exception:
                result = None
    except ValueError:
        result = None
    if client is not None:
        if result:
            advisor_name = dict(advisors).get(advisor_id, str(advisor_id))
            delivered_to_advisor = False
            if database:
                from core.reporter import deliver_ai_chat_sale_to_advisor
                delivered_to_advisor = await deliver_ai_chat_sale_to_advisor(
                    sale_id=sale_id, advisor_id=advisor_id, database_path=database,
                    text=f"پرونده فروش {sale_id[:6].upper()}\nمشاور منتخب: {advisor_name}")
            status_text = (f"تخصیص داده شد به {advisor_name} | "
                           f"{'تحویل شد' if delivered_to_advisor else 'تحویل نشده'}")
            message_id = getattr(message, "message_id", None)
            if message_id is not None and hasattr(client, "edit_message_text"):
                await client.edit_message_text(getattr(chat, "id"), message_id, status_text)
                return True
            await client.answer_callback_query(getattr(call, "id", ""), text="تخصیص ثبت شد.")
            await client.send_message(getattr(chat, "id"), status_text)
        else:
            await client.answer_callback_query(getattr(call, "id", ""), text="پرونده قبلاً تخصیص یافته یا قابل تخصیص نیست.")
    return True


async def _visit_callback(call, client, *, expected_reporter_id):
    data = str(getattr(call, "data", "") or "")
    match = _VISIT_CALLBACK.fullmatch(data)
    if not match:
        return False
    message = getattr(call, "message", None)
    chat = getattr(message, "chat", None)
    sender = getattr(call, "from_user", None)
    context = _owner_context(getattr(sender, "id", None), expected_reporter_id)
    if not context or chat is None:
        if client is not None:
            await client.answer_callback_query(getattr(call, "id", ""), text="مجوز مالک تأیید نشد.")
        return True
    owner_id, advisors = context
    visit_id, action, selected = match.group(1), match.group(2), match.group(3)
    if action == "choose":
        from bot.keyboards import kb
        rows = [[{"text": name, "callback_data": f"ai_visit:{visit_id}:advisor:{advisor_id}"}]
                for advisor_id, name in advisors]
        if client is not None:
            await client.answer_callback_query(getattr(call, "id", ""))
            await client.send_message(getattr(chat, "id"), "مشاور فعال را انتخاب کنید:", reply_markup=kb(rows))
        return True
    if action == "cancel":
        from bot.keyboards import kb
        if client is not None:
            await client.answer_callback_query(getattr(call, "id", ""), text="تخصیص لغو شد.")
            message_id = getattr(message, "message_id", None)
            if message_id is not None and hasattr(client, "edit_message_text"):
                await client.edit_message_text(getattr(chat, "id"), message_id,
                    f"درخواست {visit_id} هنوز در انتظار تخصیص مشاور است.",
                    reply_markup=kb([[{"text":"تخصیص مشاور","callback_data":f"ai_visit:{visit_id}:choose"}]]))
        return True
    advisor_id = int(selected or 0)
    if not any(item_id == advisor_id for item_id, _ in advisors):
        if client is not None:
            await client.answer_callback_query(getattr(call, "id", ""), text="مشاور معتبر نیست.")
        return True
    if action == "advisor":
        from bot.keyboards import kb
        property_summary = ""
        database = os.getenv("AI_CHAT_DB_PATH", "").strip()
        if database:
            try:
                from ai_chat.core.ai_chat_store import ChatStore
                from core.central_customer import CentralCRM
                visit = next((item for item in CentralCRM(ChatStore(database)).visits()
                              if item.get("id") == visit_id), None)
                if visit:
                    property_summary = "\n".join(
                        f"• {item.get('code','')} — {item.get('area_name') or item.get('area') or ''} — {item.get('space_text') or item.get('space') or ''}"
                        for item in visit.get("properties", [])
                    )
            except Exception:
                property_summary = ""
        if client is not None:
            await client.answer_callback_query(getattr(call, "id", ""))
            summary=(f"مشاور انتخاب‌شده: {dict(advisors).get(advisor_id)}\nدرخواست {visit_id}\n{property_summary}\nبرای ثبت تخصیص، تأیید کنید.")
            markup=kb([[{"text":"تأیید تخصیص","callback_data":f"ai_visit:{visit_id}:confirm:{advisor_id}"}],
                       [{"text":"لغو","callback_data":f"ai_visit:{visit_id}:cancel"}]])
            message_id=getattr(message,"message_id",None)
            if message_id is not None and hasattr(client,"edit_message_text"):
                await client.edit_message_text(getattr(chat,"id"),message_id,summary,reply_markup=markup)
            else:
                await client.send_message(getattr(chat,"id"),summary,reply_markup=markup)
        return True
    from ai_chat.core.ai_chat_store import ChatStore
    from core.central_customer import CentralCRM, CRMError
    database = os.getenv("AI_CHAT_DB_PATH", "").strip()
    try:
        crm = CentralCRM(ChatStore(database))
        result = crm.assign(visit_id, owner_id, advisor_id)
    except CRMError:
        result = None
        if database:
            try:
                with CentralCRM(ChatStore(database)).transaction(write=False) as crm_db:
                    current = crm_db.execute("SELECT status,advisor_tenant_id FROM chat_central_visits WHERE id=?", (visit_id,)).fetchone()
                if current and current[0] == "assigned" and current[1] == advisor_id:
                    result = {"id":visit_id,"status":"assigned","advisor_tenant_id":advisor_id,"duplicate":True}
            except Exception:
                result = None
    except ValueError:
        result = None
    if client is not None:
        if result:
            advisor_name = dict(advisors).get(advisor_id, str(advisor_id))
            delivered_to_advisor = False
            if database:
                from core.reporter import deliver_ai_chat_visit_to_advisor
                delivered_to_advisor = await deliver_ai_chat_visit_to_advisor(
                    visit_id=visit_id, advisor_id=advisor_id, database_path=database,
                    text=f"پرونده بازدید {visit_id}\nمشاور منتخب: {advisor_name}")
            status_text = (f"تخصیص داده شد به {advisor_name} | "
                           f"{'تحویل شد' if delivered_to_advisor else 'تحویل نشده'}")
            message_id = getattr(message, "message_id", None)
            if message_id is not None and hasattr(client, "edit_message_text"):
                await client.edit_message_text(getattr(chat, "id"), message_id, status_text)
                return True
            await client.answer_callback_query(getattr(call, "id", ""), text="تخصیص ثبت شد.")
            await client.send_message(getattr(chat, "id"), "انتخاب مشاور روی همان پرونده ثبت شد؛ ارسال پرونده به مشاور هنوز انجام نشده است.")
        else:
            await client.answer_callback_query(getattr(call, "id", ""), text="پرونده قبلاً تخصیص یافته یا قابل تخصیص نیست.")
    return True


async def _ai_chat_test_callback(call, client, *, expected_reporter_id):
    match = _TEST_CALLBACK.fullmatch(str(getattr(call, "data", "") or ""))
    if not match:
        return False
    message = getattr(call, "message", None)
    chat = getattr(message, "chat", None)
    sender = getattr(getattr(call, "from_user", None), "id", "")
    from datetime import datetime, timezone
    import hashlib
    from core.db import session_scope
    from core.models import AIChatReporterAdmin, AIChatReporterChallenge, ReporterBot
    accepted = False
    with session_scope() as db:
        reporter = db.scalar(select(ReporterBot).where(
            ReporterBot.singleton_key == "ai_chat", ReporterBot.bale_bot_id == str(expected_reporter_id)))
        challenge = db.get(AIChatReporterChallenge, int(match.group(1)))
        admin = db.get(AIChatReporterAdmin, challenge.admin_id) if challenge else None
        now = datetime.now(timezone.utc)
        expiry = challenge.expires_at.replace(tzinfo=timezone.utc) if challenge and challenge.expires_at.tzinfo is None else (challenge.expires_at if challenge else None)
        if (reporter and challenge and admin and challenge.status == "pending"
                and expiry and expiry > now
                and hashlib.sha256(match.group(2).encode()).hexdigest() == challenge.nonce_hash
                and admin.reporter_id == reporter.id and admin.status == "pending"
                and admin.bale_user_id == str(sender) and admin.bale_chat_id == str(getattr(chat, "id", ""))):
            challenge.status, challenge.consumed_at = "consumed", now
            admin.status = "verified"
            accepted = True
    if client is not None:
        await client.answer_callback_query(getattr(call, "id", ""), text="تأیید شد." if accepted else "تأیید منقضی یا نامعتبر است.")
    return True


async def _advisor_menu_callback(call, client, *, expected_reporter_id):
    match = _ADVISOR_MENU_CALLBACK.fullmatch(str(getattr(call, "data", "") or ""))
    if not match:
        return False
    from core.db import session_scope
    from core.models import AIChatAdvisor, AIChatReporterAdmin, ReporterBot
    sender = str(getattr(getattr(call, "from_user", None), "id", ""))
    chat = getattr(getattr(call, "message", None), "chat", None)
    with session_scope() as db:
        reporter = db.scalar(select(ReporterBot).where(
            ReporterBot.singleton_key == "ai_chat", ReporterBot.bale_bot_id == str(expected_reporter_id)))
        admin = db.scalar(select(AIChatReporterAdmin).where(
            AIChatReporterAdmin.reporter_id == (reporter.id if reporter else -1),
            AIChatReporterAdmin.bale_user_id == sender, AIChatReporterAdmin.status == "verified"))
        if match.group(1) == "list" and admin:
            from core.models import AIChatAdvisorInvite
            rows = db.scalars(select(AIChatAdvisor).where(
                AIChatAdvisor.organization_id == "melketabriz", AIChatAdvisor.owner_id == admin.owner_id)).all()
            state_rows = []
            for row in rows:
                invite = db.scalar(select(AIChatAdvisorInvite).where(
                    AIChatAdvisorInvite.advisor_id == row.id).order_by(AIChatAdvisorInvite.id.desc()))
                state = ("دعوت در انتظار پاسخ" if invite and not invite.used_at and not invite.revoked_at else
                         "پذیرفته؛ در انتظار تأیید مدیر" if row.status == "pending_connection" and invite and invite.used_at else row.status)
                state_rows.append(f"{row.id}: {row.display_name} ({state})")
            text = "فهرست مشاوران:\n" + ("\n".join(state_rows) or "موردی ثبت نشده است.")
        elif match.group(1) == "stats" and admin:
            from ai_chat.core.ai_chat_store import ChatStore
            from core.central_customer import CentralCRM
            database = os.getenv("AI_CHAT_DB_PATH", "").strip()
            try:
                visits = CentralCRM(ChatStore(database)).visits(include_assignment=True) if database else []
            except Exception:
                visits = []
            total = len(visits)
            pending = sum(item.get("request_status", item.get("status")) == "pending_assignment" for item in visits)
            assigned = sum(item.get("request_status", item.get("status")) == "assigned" for item in visits)
            completed = sum(item.get("request_status", item.get("status")) == "completed" for item in visits)
            groups = {}
            for item in visits:
                advisor_id = item.get("advisor_tenant_id")
                if advisor_id:
                    groups[advisor_id] = groups.get(advisor_id, 0) + 1
            text = f"آمار واقعی درخواست‌های بازدید:\nکل: {total}\nجدید و در انتظار تخصیص: {pending}\nتخصیص‌یافته: {assigned}\nتعیین‌تکلیف‌شده: {completed}\nتعداد به تفکیک شناسه مشاور: {groups or '—'}"
        elif match.group(1) == "add" and admin:
            from core.models import Tenant
            tenants = db.scalars(select(Tenant).where(Tenant.owner_id == admin.owner_id,
                Tenant.bot_type == "advisor", Tenant.status == "active").order_by(Tenant.display_name, Tenant.id)).all()
            options = "\n".join(f"{row.id}: {row.display_name or row.bot_id}" for row in tenants) or "بات مشاور فعالی ثبت نشده است."
            text = "برای دعوت به یک بات مشاور فعال و متعلق به همین مجموعه، دستور زیر را بفرستید:\n/advisor_add <شناسه بات> <نام مشاور>\n\n" + options
        elif admin:
            text = "برای افزودن مشاور، /advisor_add <شناسه بات> <نام> را بفرستید. دعوت یک‌بارمصرف است."
        else:
            text = "دسترسی ادمین تأییدشده لازم است."
    if client is not None and chat is not None:
        await client.answer_callback_query(getattr(call, "id", ""))
        await client.send_message(getattr(chat, "id"), text)
    return True


async def _advisor_invite_callback(call, client, *, expected_reporter_id):
    match = _ADVISOR_INVITE_CALLBACK.fullmatch(str(getattr(call, "data", "") or ""))
    if not match:
        return False
    message = getattr(call, "message", None)
    chat = getattr(message, "chat", None)
    sender = getattr(call, "from_user", None)
    reporter_id = str(expected_reporter_id or "")
    if str(getattr(getattr(chat, "type", None), "value", getattr(chat, "type", ""))).lower() != "private":
        if client is not None:
            await client.answer_callback_query(getattr(call, "id", ""), text="دعوت فقط در گفت‌وگوی خصوصی قابل پاسخ است.")
        return True
    from core.db import session_scope
    from core.models import AIChatAdvisor, AIChatReporterAdmin, ReporterBot
    from ai_chat.core.ai_chat_advisors import decline_advisor_invite, redeem_advisor_invite
    action, raw_token = match.group(1), match.group(2)
    outcome = "invalid"
    advisor = None
    manager_chats = []
    with session_scope() as db:
        dedicated = db.scalar(select(ReporterBot).where(
            ReporterBot.singleton_key == "ai_chat", ReporterBot.bale_bot_id == reporter_id))
        if dedicated and dedicated.status == "active" and dedicated.connection_status == "verified" and action == "accept":
            try:
                advisor = redeem_advisor_invite(db, raw_token=raw_token,
                    bale_user_id=str(getattr(sender, "id", "")), bale_chat_id=str(getattr(chat, "id", "")))
                outcome = "accepted_pending_owner_approval" if advisor.status == "pending_connection" else "accepted"
            except ValueError:
                outcome = "invalid"
        elif dedicated and dedicated.status == "active" and dedicated.connection_status == "verified" and action == "decline":
            try:
                advisor = decline_advisor_invite(db, raw_token=raw_token)
                outcome = "declined"
            except ValueError:
                outcome = "invalid"
        if advisor and dedicated:
            manager_chats = [row.bale_chat_id for row in db.scalars(select(AIChatReporterAdmin).where(
                AIChatReporterAdmin.reporter_id == dedicated.id,
                AIChatReporterAdmin.owner_id == advisor.owner_id,
                AIChatReporterAdmin.status == "verified",
                AIChatReporterAdmin.bale_chat_id.is_not(None))).all()]
    if client is not None:
        if outcome.startswith("accepted"):
            ack = "دعوت پذیرفته شد؛ " + ("پس از تأیید مدیر، دسترسی مشاور فعال می‌شود." if outcome.endswith("owner_approval") else "دسترسی به بات مشاور انتخاب‌شده فعال شد.")
        elif outcome == "declined":
            ack = "دعوت رد شد."
        else:
            ack = "این دعوت نامعتبر، منقضی یا قبلاً پاسخ داده شده است."
        await client.answer_callback_query(getattr(call, "id", ""), text=ack)
        if outcome != "invalid" and message is not None and hasattr(client, "edit_message_text"):
            await client.edit_message_text(getattr(chat, "id"), getattr(message, "message_id", None), ack)
        if advisor and manager_chats:
            outcome_text = "پذیرفته شد و در انتظار تأیید مدیر است" if outcome.startswith("accepted") else "رد شد"
            for destination in manager_chats:
                try:
                    await client.send_message(destination, f"پاسخ دعوت مشاور «{advisor.display_name}»: {outcome_text}.")
                except Exception:
                    pass
    return True


async def handle_update(update, client, *, expected_reporter_id: str | None = None) -> bool:
    """Handle reporter owner subscription commands from authenticated updates."""
    callback = getattr(update, "callback_query", None)
    if callback is not None:
        if await _ai_chat_test_callback(callback, client, expected_reporter_id=expected_reporter_id):
            return True
        if await _advisor_invite_callback(callback, client, expected_reporter_id=expected_reporter_id):
            return True
        if await _advisor_menu_callback(callback, client, expected_reporter_id=expected_reporter_id):
            return True
        access_db = _open_reporter_access_db()
        if access_db is not None:
            from ai_chat.core.ai_chat_reporter_access import handle_simulated_callback
            try:
                sender = getattr(getattr(callback, "from_user", None), "id", "")
                assigner = None
                delivery_checker = None
                central_path = os.getenv("AI_CHAT_DB_PATH", "").strip()
                if central_path:
                    from ai_chat.core.ai_chat_store import ChatStore
                    from core.central_customer import CentralCRM
                    central_crm = CentralCRM(ChatStore(central_path))
                    assigner = central_crm.assign
                    def delivery_checker(visit_id, organization_id, tenant_id):
                        with central_crm.transaction(write=False) as central_db:
                            row = central_db.execute("SELECT status,advisor_tenant_id FROM chat_central_visits WHERE id=?", (visit_id,)).fetchone()
                        return {"status": "simulated_sent", "tenant_id": tenant_id} if row and row[0] == "assigned" and row[1] == tenant_id else {"status": "not_sent"}
                data = await handle_simulated_callback(
                    access_db, callback_data=str(getattr(callback, "data", "")),
                    sender_bale_user_id=str(sender), messenger=client,
                    assigner=assigner, delivery_checker=delivery_checker)
                access_db.commit()
                return data.get("status") != "ignored"
            finally:
                access_db.close()
        if await _sale_callback(callback, client, expected_reporter_id=expected_reporter_id):
            return True
        return await _visit_callback(callback, client, expected_reporter_id=expected_reporter_id)
    message = getattr(update, "message", None) or update
    text = str(getattr(message, "text", "") or "").strip()
    command_token = text.split(None, 1)[0] if text else ""
    match = _COMMAND.fullmatch(command_token)
    if not match:
        return False

    sender = getattr(message, "from_user", None)
    chat = getattr(message, "chat", None)
    if bool(getattr(sender, "is_bot", False)):
        return True
    raw_chat_type = getattr(chat, "type", "")
    chat_type = str(getattr(raw_chat_type, "value", raw_chat_type) or "").lower()
    if chat_type != "private":
        record_log(
            level="WARNING",
            category="reporter.identity",
            bot_id="__reporter__",
            message="reporter owner command rejected: private chat required",
        )
        return True
    # Dedicated AI Chat reporter: /start only binds the configured private chat;
    # it never changes the central reporter identity or subscription records.
    if expected_reporter_id and match.group(1).lower() == "start":
        _parts = text.split(None, 1)
        _start_arg = _parts[1].strip() if len(_parts) == 2 else ""
        if _start_arg.startswith("rpadm_"):
            from core.db import session_scope as _admin_scope
            from core.reporter_control import redeem_invite as _redeem_admin
            _sender_id = str(getattr(sender, "id", ""))
            _chat_id = str(getattr(chat, "id", ""))
            with _admin_scope() as _adb:
                _res = _redeem_admin(_adb, expected_reporter_id, _start_arg[6:], _sender_id, _chat_id)
            _status = _res.get("status")
            _message = {
                "pending_approval": "✅ درخواست اتصال شما ثبت شد. پس از تأیید سوپرادمین، دریافت گزارش‌ها فعال می‌شود.",
                "expired": "لینک دعوت منقضی شده است؛ از سوپرادمین لینک جدید بخواهید.",
                "already_used": "این لینک دعوت قبلاً استفاده شده و در انتظار تأیید است.",
                "duplicate": "این حساب بله قبلاً برای همین بات گزارشگر ثبت شده است.",
                "reporter_mismatch": "این لینک برای این بات گزارشگر معتبر نیست.",
            }.get(_status, "لینک دعوت نامعتبر است؛ از سوپرادمین لینک جدید بخواهید.")
            if client is not None and chat is not None:
                try:
                    await client.send_message(getattr(chat, "id"), _message)
                except Exception:
                    pass
            return True
    if expected_reporter_id:
        from core.db import session_scope
        from ai_chat.core.ai_chat_advisors import advisor_invite_preview, create_advisor_invite
        from core.models import AIChatAdvisor, AIChatReporterAdmin, Owner, ReporterBot
        with session_scope() as db:
            dedicated = db.scalar(select(ReporterBot).where(
                ReporterBot.singleton_key == "ai_chat",
                ReporterBot.bale_bot_id == str(expected_reporter_id)))
            if dedicated is not None:
                sender_id = str(getattr(sender, "id", ""))
                args = text.split(None, 1)
                start_arg = args[1].strip() if len(args) == 2 else ""
                if match.group(1).lower() == "start" and start_arg.startswith("aicrm_"):
                    # CRM account one-time link: capture the real Bale ids
                    # from this update, then send username + password link.
                    import time as _t7
                    from ai_chat.core.ai_chat_crm_bale_link import (confirm_link as _cl7,
                        confirmation_message as _cm7)
                    from ai_chat.core.ai_chat_crm_reporter import panel_link as _plink7
                    _msg7 = "لینک اتصال نامعتبر، منقضی یا قبلاً مصرف شده است."
                    try:
                        _row7 = _cl7(_engine7(), raw_token=start_arg[6:],
                                    bale_user_id=sender_id,
                                    bale_chat_id=str(getattr(chat, "id", "")),
                                    now=int(_t7.time()))
                        _panel7 = str(_row7.get("account_panel") or "advisor")
                        _uname7 = str(_row7.get("account_username") or "")
                        _plink_url = _plink7(_panel7, "overview", None)
                        _pw_link = _plink_url.split("#")[0].rstrip("/") + "/auth/login"
                        _msg7 = _cm7(username=_uname7, panel=_panel7,
                                     password_link=_pw_link, panel_url=_plink_url)
                    except ValueError as _e7:
                        _code = str(_e7)
                        _msg7 = {"invalid_link": "لینک اتصال نامعتبر است.",
                                 "link_expired": "لینک اتصال منقضی شده است؛ از مدیر لینک جدید بخواهید.",
                                 "link_already_used": "این لینک قبلاً مصرف شده است.",
                                 "bale_already_linked": "این حساب بله به حساب دیگری متصل است."}.get(_code, "لینک اتصال نامعتبر یا منقضی است.")
                    if client is not None and chat is not None:
                        try:
                            await client.send_message(getattr(chat, "id"), _msg7)
                        except Exception:
                            pass
                    return True
                if match.group(1).lower() == "start" and start_arg.startswith("story_"):
                    import time as _t7s
                    try:
                        from ai_chat.core.ai_chat_story_access import confirm_bale_link as _csl
                        _phone = _csl(_engine7(), raw_token=start_arg[6:],
                                      bale_user_id=sender_id,
                                      bale_chat_id=str(getattr(chat, "id", "")),
                                      now=int(_t7s.time()))
                        _msg = f"✅ حساب بلهٔ شما به شماره {_phone} متصل شد. اکنون می‌توانید کد تأیید را در AI Chat دریافت کنید."
                    except ValueError as _e:
                        _code = str(_e)
                        _msg = {"invalid_link": "لینک اتصال نامعتبر است.",
                                "link_expired": "لینک اتصال منقضی شده است.",
                                "link_already_used": "این لینک قبلاً مصرف شده است.",
                                "bale_already_linked": "این حساب بله به شماره دیگری متصل است."}.get(_code, "لینک اتصال نامعتبر یا منقضی است.")
                    if client is not None and chat is not None:
                        try:
                            await client.send_message(getattr(chat, "id"), _msg)
                        except Exception:
                            pass
                    return True
                if match.group(1).lower() == "start" and start_arg.startswith("aiadv_"):
                    try:
                        advisor = advisor_invite_preview(db, raw_token=start_arg[6:])
                        inviter = db.get(Owner, advisor.owner_id)
                        inviter_name = (inviter.username if inviter and inviter.username else "مدیر ملک تبریز")
                        from bot.keyboards import kb
                        reply_markup = kb([[{"text":"پذیرش دعوت همکاری","callback_data":f"aiadv:accept:{start_arg[6:]}"}],
                                           [{"text":"عدم پذیرش","callback_data":f"aiadv:decline:{start_arg[6:]}"}]])
                        message = (f"سلام 🌷\n\n{inviter_name} شما را برای همکاری در فرآیند بازدید مشتریان ملک تبریز دعوت کرده است.\n"
                                   f"در صورت تمایل، پذیرش دعوت را بزنید. اگر تمایلی ندارید، دعوت را رد کنید.\n"
                                   "پس از پذیرش نیز تأیید مدیر برای فعال‌شدن دسترسی لازم است.")
                    except ValueError:
                        message = "لینک دعوت نامعتبر، منقضی یا قبلاً مصرف شده است."
                    if client is not None and chat is not None:
                        await client.send_message(getattr(chat, "id"), message)
                    return True
                admin = db.scalar(select(AIChatReporterAdmin).where(
                    AIChatReporterAdmin.reporter_id == dedicated.id,
                    AIChatReporterAdmin.bale_user_id == sender_id,
                    AIChatReporterAdmin.status.in_(("pending", "verified"))))
                reply_markup = None
                if admin is not None and admin.status == "verified" and text.lower().startswith("/advisor_add "):
                    parts=text.split(None,2)
                    tenant_id=None
                    if len(parts)==3 and parts[1].isdigit():
                        tenant_id=int(parts[1]); name=parts[2]
                    else:
                        name=""
                    try:
                        advisor, raw = create_advisor_invite(db, owner_id=admin.owner_id,
                            display_name=name, tenant_id=tenant_id)
                        message = f"دعوت مشاور {advisor.display_name} برای بات {advisor.tenant_id}: https://ble.ir/{dedicated.username}?start=aiadv_{raw}"
                    except ValueError:
                        message = "فرمت دستور نامعتبر است؛ شناسهٔ بات مشاور فعال و نام را وارد کنید."
                elif admin is not None and admin.status == "verified" and text.lower() == "/advisor_list":
                    advisors = db.scalars(select(AIChatAdvisor).where(
                        AIChatAdvisor.organization_id == "melketabriz",
                        AIChatAdvisor.owner_id == admin.owner_id).order_by(AIChatAdvisor.id)).all()
                    message = "فهرست مشاوران:\n" + ("\n".join(
                        f"{item.id}: {item.display_name} ({item.status})" for item in advisors) or "موردی ثبت نشده است.")
                elif admin is not None and match.group(1).lower() == "start":
                    from bot.keyboards import kb
                    admin.bale_chat_id = str(getattr(chat, "id", ""))
                    if admin.status == "verified":
                        reply_markup = kb([[{"text": "افزودن مشاور", "callback_data": "ai_advisor:add"}],
                                           [{"text": "فهرست مشاوران", "callback_data": "ai_advisor:list"}],
                                           [{"text": "آمار گزارش‌ها", "callback_data": "ai_advisor:stats"}]])
                        message = "منوی مدیریت گزارشگر AI Chat"
                    else:
                        admin.status = "pending"
                        message = "شناسهٔ گفت‌وگوی خصوصی ثبت شد؛ تأیید مدیر برای دسترسی گزارشگر لازم است."
                elif admin is not None and match.group(1).lower() == "stop":
                    admin.status = "disabled"
                    message = "دسترسی گزارشگر AI Chat غیرفعال شد."
                else:
                    message = "این حساب برای گزارشگر AI Chat ثبت نشده یا غیرفعال است."
                if client is not None and chat is not None:
                    try:
                        await client.send_message(getattr(chat, "id"), message, reply_markup=reply_markup)
                    except Exception:
                        pass
                return True
    result = reporter_owner_command(
        bale_user_id=getattr(sender, "id", None),
        bale_chat_id=getattr(chat, "id", None),
        command=match.group(1).lower(),
        chat_type=chat_type,
        expected_reporter_id=expected_reporter_id,
    )
    if result["status"] not in {"connected", "stopped"}:
        record_log(
            level="WARNING",
            category="reporter.identity",
            bot_id="__reporter__",
            message=f"reporter {match.group(1).lower()} command rejected: {result['status']}",
        )
    if client is not None and chat is not None and result["message"]:
        try:
            await client.send_message(getattr(chat, "id"), result["message"])
        except Exception as exc:
            record_log(
                level="WARNING",
                category="reporter.acknowledgement",
                bot_id="__reporter__",
                message=f"reporter command acknowledgement failed: {type(exc).__name__}",
            )
    return True
