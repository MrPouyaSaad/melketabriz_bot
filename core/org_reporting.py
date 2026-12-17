"""Optional organization report notification through the existing Reporter."""
from sqlalchemy import select

from core.models import Owner, Tenant
from core.org_core import Mission, MissionEvent, ORG_ID, Organization
from core.org_hierarchy import member_scoped


async def notify_mission_report(mission_id, revision, *, source_bot_id, sessions, delivery):
    """Notify the verified human owner of one committed report; never send report text.

    The caller chooses a trusted existing Reporter source via configuration, not
    from the mission or the agent. The Reporter uses its existing durable
    idempotency key checks. Nothing schedules this operation automatically.
    """
    if not source_bot_id:
        return False
    with sessions() as db:
        org = db.get(Organization, ORG_ID)
        mission = db.get(Mission, mission_id)
        if member_scoped(db, mission_id):
            return False
        if org is None or org.owner_id is None or mission is None or mission.organization_id != ORG_ID:
            return False
        owner = db.get(Owner, org.owner_id)
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == source_bot_id))
        if (owner is None or not owner.is_active or owner.role != "owner"
                or tenant is None or tenant.owner_id != owner.id or tenant.bot_type != "advisor"):
            return False
        event = db.scalar(select(MissionEvent).where(MissionEvent.mission_id == mission_id,
                                                   MissionEvent.revision == revision,
                                                   MissionEvent.status == "completed"))
        if event is None:
            return False
        tenant_id, owner_id = tenant.id, owner.id
    return await delivery(tenant_id=tenant_id, expected_owner_id=owner_id,
                          event_type="org.mission.report",
                          text=f"گزارش مأموریت {mission_id}، ویرایش {revision} آمادهٔ بررسی است.",
                          idempotency_key=f"org-mission-report:{mission_id}:{revision}")


async def notify_visit_ready(visit_id, *, crm, source_bot_id, sessions, delivery, include_contact=True):
    """Send only validated structured visit facts through the verified-owner Reporter."""
    from datetime import datetime, timezone
    import json
    from core.central_customer import summarize_visit_needs, visit_outbox_available

    if not source_bot_id:
        return False
    with sessions() as db:
        org = db.get(Organization, ORG_ID)
        owner = db.get(Owner, org.owner_id) if org and org.owner_id else None
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == source_bot_id))
        if (not owner or not owner.is_active or owner.role != "owner" or not tenant
                or tenant.owner_id != owner.id or tenant.bot_type != "advisor"):
            return False
        owner_id, tenant_id = owner.id, tenant.id
    with crm.transaction(write=False) as db:
        if not visit_outbox_available(db):
            return False
        visit = db.execute("""
            SELECT v.customer_id,v.conversation_id,v.property_code,v.status,v.created_at,o.requirements
            FROM chat_central_visits v JOIN chat_central_visit_outbox o ON o.visit_id=v.id WHERE v.id=?
        """, (visit_id,)).fetchone()
        if not visit or not crm._qualified(db, visit["customer_id"]):
            return False
        needs = json.loads(visit["requirements"])
        crm._requirements(needs)
        created = datetime.fromtimestamp(visit["created_at"], timezone.utc).isoformat()
        visit_items = []
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "chat_central_visit_items" in tables:
            visit_items = [json.loads(row[0]) for row in db.execute(
                "SELECT summary_json FROM chat_central_visit_items WHERE visit_id=? ORDER BY selected_at,property_code",
                (visit_id,),
            ).fetchall()]
        if not visit_items:
            visit_items = [{"code": visit["property_code"]}]
        item_lines = [
            f"{i}. {item.get('code','')} — {item.get('area_name') or item.get('area') or 'منطقه ثبت نشده'} — "
            f"{item.get('space_text') or item.get('space') or 'متراژ ثبت نشده'} — "
            f"{item.get('price_text') or item.get('price') or item.get('display_text') or 'قیمت ثبت نشده'}"
            for i, item in enumerate(visit_items, 1)
        ]
        text = ("فایل‌های درخواستی:\n" + "\n".join(item_lines) + "\n"
                f"درخواست بازدید: {visit_id}\nپرونده: {visit['conversation_id']}\n"
                f"زمان ثبت: {created}\nوضعیت: {visit['status']}\n"
                f"خلاصه نیاز: {json.dumps(summarize_visit_needs(needs), ensure_ascii=False, sort_keys=True)}")
    # The owner-only report is assembled from the persisted case snapshot.
    # Contact data is decrypted only in this private delivery path.
    from cryptography.fernet import Fernet, InvalidToken
    import os
    preferred_time = needs.get("preferred_visit_time") or needs.get("visit_time") or "ثبت نشده"
    customer_name = needs.get("customer_name") or "ثبت نشده"
    liked = []
    phone = "ثبت نشده"
    contact_key = (os.getenv("ADVISOR24_CENTRAL_CONTACT_KEY", "").strip()
                   or os.getenv("AI_CHAT_CONTACT_ENCRYPTION_KEY", "").strip())
    with crm.transaction(write=False) as db:
        table_names = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        name_key = os.getenv("AI_CHAT_CONTACT_ENCRYPTION_KEY", "").strip()
        if name_key and "chat_customer_intake" in table_names:
            name_row = db.execute("SELECT name_ciphertext FROM chat_customer_intake WHERE workspace=? AND customer_id=?",
                                  ("org:melketabriz", visit["customer_id"])).fetchone()
            if name_row and name_row[0]:
                try:
                    customer_name = Fernet(name_key.encode()).decrypt(name_row[0].encode()).decode()
                except (ValueError, InvalidToken):
                    customer_name = "ثبت نشده"
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_property_likes'").fetchone():
            liked = [row[0] for row in db.execute(
                "SELECT property_code FROM chat_property_likes WHERE workspace=? AND conversation_id=? ORDER BY liked_at",
                ("org:melketabriz", visit["conversation_id"]),
            ).fetchall()]
        if contact_key:
            identity = db.execute(
                "SELECT contact_ciphertext FROM chat_identities WHERE workspace=? AND customer_id=? AND identity_kind='mobile'",
                ("org:melketabriz", visit["customer_id"]),
            ).fetchone()
            if identity and identity[0]:
                try:
                    phone = Fernet(contact_key.encode()).decrypt(identity[0].encode()).decode()
                except (ValueError, InvalidToken):
                    phone = "ثبت نشده"
    # تبدیل نیاز مشتری به خطوط خوانا
    property_type_fa = {"apartment": "آپارتمان", "villa": "ویلا", "land": "زمین",
                        "house": "خانه", "shop": "مغازه", "office": "دفتر", "other": "سایر"}
    transaction_fa = {"buy": "خرید", "rent": "اجاره", "sell": "فروش"}
    pt = property_type_fa.get(needs.get("property_type"), needs.get("property_type", "—"))
    tr = transaction_fa.get(needs.get("transaction"), needs.get("transaction", "—"))
    area_min = needs.get("area_min")
    area_max = needs.get("area_max")
    if area_min is not None and area_max is not None:
        area_text = f"{area_min} تا {area_max} متر"
    elif area_min is not None:
        area_text = f"{area_min} متر به بالا"
    elif area_max is not None:
        area_text = f"تا {area_max} متر"
    else:
        area_text = "—"
    budget_min = needs.get("budget_min")
    budget_max = needs.get("budget_max")
    if budget_min is not None and budget_max is not None:
        budget_text = f"{budget_min // 1000000000} تا {budget_max // 1000000000} میلیارد تومان"
    elif budget_min is not None:
        budget_text = f"{budget_min // 1000000000} میلیارد تومان به بالا"
    elif budget_max is not None:
        budget_text = f"تا {budget_max // 1000000000} میلیارد تومان"
    else:
        budget_text = "—"
    status_fa = visit["status"]
    status_emoji = "⏳"
    if status_fa in ("assigned", "تخصیص‌یافته"):
        status_emoji = "✅"
        status_fa = "تخصیص‌یافته"
    elif status_fa in ("cancelled", "لغو شده"):
        status_emoji = "❌"
        status_fa = "لغو شده"
    elif status_fa in ("pending_assignment", "در انتظار تخصیص"):
        status_emoji = "⏳"
        status_fa = "در انتظار تخصیص"
    codes = [str(item.get("code")) for item in visit_items if item.get("code")]
    code_text = ", ".join(codes) if codes else "—"
    liked_text = ", ".join(liked) if liked else "—"
    preferred = preferred_time if preferred_time and preferred_time not in ("ثبت نشده", "") else "—"
    note_text = needs.get("visit_note") or "—"
    if note_text and note_text not in ("ثبت نشده", ""):
        note_text = note_text.strip()
    else:
        note_text = "—"
    # زمان ثبت
    try:
        created_dt = datetime.fromtimestamp(visit["created_at"], timezone.utc)
        created_text = created_dt.strftime("%Y/%m/%d %H:%M")
    except Exception:
        created_text = None
    # ساخت پیام
    lines = []
    lines.append(f"🏠 *درخواست بازدید جدید* | {status_emoji} {status_fa}")
    lines.append("━━━━━━━━━━━━━━━━━━")
    lines.append(f"👤 *{customer_name}*")
    lines.append(f"📞 {phone if include_contact else 'ثبت نشده'}")
    if created_text:
        lines.append(f"🕒 ثبت: {created_text}")
    lines.append("")
    lines.append(f"🏢 {pt} | {tr}")
    lines.append(f"📐 {area_text}")
    lines.append(f"💰 *{budget_text}*")
    lines.append(f"🔖 کد آگهی: {code_text} ({len(visit_items)} فایل)")
    lines.append("")
    lines.append(f"❤️ پسندیده: {liked_text}")
    lines.append(f"🗓️ زمان بازدید: {preferred}")
    if note_text != "—":
        lines.append(f"📝 توضیحات: {note_text}")
    lines.append("")
    lines.append("━━━━━━━━━━━━━━━━━━")
    lines.append(f"🆔 گفت‌وگو: `{visit['conversation_id']}`")
    lines.append(f"🔖 بازدید: `{visit_id}`")
    lines.append("")
    import os
    panel_base = os.getenv("AI_CHAT_CRM_REPORTER_ADVISOR_BASE_URL", "https://orbit-c9.advisor24.ir").rstrip("/")
    panel_url = f"{panel_base}/panel#visits"
    lines.append("دکمه‌های پیشنهادی:")
    lines.append(f"🔗 مشاهده در پنل → {panel_url}")
    if phone and phone not in ("ثبت نشده", ""):
        lines.append(f"📞 تماس با مشتری → tel:{phone}")
    if code_text and code_text != "—":
        first_code = codes[0] if codes else code_text
        lines.append(f"🗺️ مشاهده فایل → https://melketabriz.com/p/{first_code}")
    text = "\n".join(lines)
    return await delivery(tenant_id=tenant_id, expected_owner_id=owner_id, event_type="org.visit.ready",
                          text=text, reply_markup=None,
                          idempotency_key=f"org-visit-ready:{visit_id}")


async def notify_ai_chat_visit_ready(visit_id, *, crm, source_bot_id, sessions):
    """Render the existing CRM visit snapshot through the AI Chat reporter only."""
    from core.reporter import deliver_ai_chat_visit_report

    async def dedicated_delivery(**kwargs):
        return await deliver_ai_chat_visit_report(
            visit_id=visit_id, text=kwargs["text"], reply_markup=kwargs.get("reply_markup"))

    return await notify_visit_ready(
        visit_id, crm=crm, source_bot_id=source_bot_id, sessions=sessions,
        delivery=dedicated_delivery, include_contact=True)
