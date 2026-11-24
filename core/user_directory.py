"""Central superadmin directory; membership data never leaks to owner APIs."""
from __future__ import annotations

from datetime import timezone
import json
import re
from sqlalchemy import and_, case, cast, func, or_, select
from .models import AdminAudit, BotUser, ButtonClick, CentralUser, Event, Lead, Order, Tenant


def normalize_digits(value):
    return str(value or "").translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")).strip()


def normalize_mobile(value):
    phone = normalize_digits(value).replace(" ", "").replace("-", "")
    if phone.startswith("+98"):
        phone = "0" + phone[3:]
    elif phone.startswith("0098"):
        phone = "0" + phone[4:]
    elif phone.startswith("98"):
        phone = "0" + phone[2:]
    return phone if re.fullmatch(r"09[0-9]{9}", phone) else None


def contact_coverage_summary(db, *, bot_id="", environment=""):
    """Return contact coverage counts without returning any phone values."""
    member_scope = []
    if bot_id:
        member_scope.append(BotUser.bot_id == bot_id)
    if environment in {"test", "production"}:
        member_scope.append(Tenant.environment == environment)
    member_ids = select(BotUser.bale_user_id).join(
        Tenant, Tenant.bot_id == BotUser.bot_id,
    ).where(*member_scope)
    central_ids = select(CentralUser.bale_user_id)
    if member_scope:
        central_ids = central_ids.where(CentralUser.bale_user_id.in_(member_ids))
    user_ids = central_ids.union(member_ids).subquery()
    total_users = db.scalar(select(func.count()).select_from(user_ids)) or 0

    phone_records = db.execute(
        select(CentralUser.bale_user_id, CentralUser.phone)
        .join(user_ids, user_ids.c.bale_user_id == CentralUser.bale_user_id)
        .where(CentralUser.phone.is_not(None))
    ).all()
    phone_records.extend(db.execute(
        select(BotUser.bale_user_id, BotUser.phone)
        .join(Tenant, Tenant.bot_id == BotUser.bot_id)
        .join(user_ids, user_ids.c.bale_user_id == BotUser.bale_user_id)
        .where(*member_scope, BotUser.phone.is_not(None))
    ).all())

    users_with_phone = set()
    normalized_numbers = set()
    for user_id, value in phone_records:
        number = normalize_mobile(value)
        if number and str(user_id or "").strip():
            users_with_phone.add(str(user_id))
            normalized_numbers.add(number)

    return {
        "total_users": total_users,
        "users_with_phone": len(users_with_phone),
        "users_without_phone": max(0, total_users - len(users_with_phone)),
        "distinct_mobile_numbers": len(normalized_numbers),
        "verified_phone_users": 0,
        "unverified_phone_users": len(users_with_phone),
        "sms_opt_in_users": 0,
        "sms_opt_out_users": 0,
        "sms_consent_unknown_users": len(users_with_phone),
        "phone_verification_supported": False,
        "sms_consent_supported": False,
    }


def _lead_payload(lead):
    try:
        value = json.loads(lead.payload_json or "{}")
        return value if isinstance(value, dict) else {}
    except (ValueError, TypeError):
        return {}


def _lead_user_id(lead, payload):
    stored = normalize_digits(lead.bale_user_id)
    supplied = normalize_digits(payload.get("user_id"))
    if stored and supplied and stored != supplied:
        return None
    value = stored or supplied
    return value if re.fullmatch(r"[0-9]+", value) and int(value) > 0 else None


def recover_lead_phones(db):
    """Only an explicit sender ID AND same-bot membership can link a lead.

    Never infer identity from name, phone, chat ID, or advisor contact settings.
    Historical payloads remain untouched, including unmatched/conflicting leads.
    """
    cursor, recovered = 0, 0
    while True:
        leads = db.scalars(select(Lead).where(Lead.id > cursor).order_by(Lead.id).limit(500)).all()
        if not leads:
            break
        for lead in leads:
            cursor = lead.id
            payload = _lead_payload(lead)
            user_id, phone = _lead_user_id(lead, payload), normalize_mobile(payload.get("phone"))
            if not user_id or not phone:
                continue
            member = db.scalar(select(BotUser).where(BotUser.bot_id == lead.bot_id, BotUser.bale_user_id == user_id))
            if member is None or str(member.phone or "").strip():
                continue
            member.phone, member.phone_source = phone, "legacy_lead_import"
            recovered += 1
            db.flush()
    if recovered:
        db.add(AdminAudit(action="users.phone.recovered", target="user_registry",
                          detail=json.dumps({"recovered": recovered, "actor": "system_backfill", "match": "same_bot_explicit_user_id"})))
    return recovered


def recover_order_contacts(db):
    """Recover recorded purchaser identities, not advisor-owner contacts.

    The existing sales writer stores the trusted sender ID/chat ID in the
    order snapshot. Only its SALES source tenant and matching environment are
    accepted; target advisor bot IDs, names and phone numbers are not identity
    keys. No payment/order/subscription fields are modified.
    """
    cursor, recovered = 0, 0
    while True:
        rows = db.execute(select(Order, Tenant).join(Tenant, Tenant.bot_id == Order.bot_id)
                          .where(Order.id > cursor, Tenant.bot_type == "sales").order_by(Order.id).limit(500)).all()
        if not rows:
            break
        for order, tenant in rows:
            cursor = order.id
            try:
                snapshot = json.loads(order.snapshot_json or "{}")
            except (ValueError, TypeError):
                continue
            if not isinstance(snapshot, dict) or snapshot.get("environment") != tenant.environment:
                continue
            uid = normalize_digits(snapshot.get("bale_user_id"))
            chat = normalize_digits(snapshot.get("chat_id"))
            phone = normalize_mobile(snapshot.get("phone"))
            if not phone or not re.fullmatch(r"[0-9]+", uid) or int(uid) <= 0:
                continue
            # Missing chat information must not erase or block a reliable
            # sender identity. Chat ID is never substituted for user ID.
            chat = chat if re.fullmatch(r"[0-9]+", chat) and int(chat) > 0 else None
            insert_once(db, BotUser, {"bot_id": tenant.bot_id, "bale_user_id": uid,
                        "first_seen_at": order.created_at, "last_seen_at": order.created_at}, ["bot_id", "bale_user_id"])
            member = db.scalar(select(BotUser).where(BotUser.bot_id == tenant.bot_id, BotUser.bale_user_id == uid).with_for_update())
            if not str(member.phone or "").strip():
                member.phone, member.phone_source = phone, "legacy_order_import"
                recovered += 1
            if not member.first_name and not member.last_name:
                member.first_name = str(snapshot.get("name") or "")[:160]
            member.chat_id = member.chat_id or chat
            if _utc(order.created_at) < _utc(member.first_seen_at):
                member.first_seen_at = order.created_at
            if _utc(order.created_at) > _utc(member.last_seen_at):
                member.last_seen_at = order.created_at
            db.flush()
    if recovered:
        db.add(AdminAudit(action="users.phone.recovered", target="user_registry",
                         detail=json.dumps({"recovered": recovered, "actor": "system_backfill", "match": "sales_source_snapshot_sender_and_environment"})))
    return recovered


def insert_once(db, model, values, key_columns):
    """SQLite/Postgres conflict-safe creation, including concurrent workers."""
    if db.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    return db.execute(insert(model).values(**values).on_conflict_do_nothing(index_elements=key_columns)).rowcount


def _utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def backfill_users(db):
    """Idempotent additive migration from memberships, never erase a phone.

    Runs at startup/explicit maintenance, not as an unbounded mutation on GET.
    No original files or historical rows are deleted.
    """
    recover_order_contacts(db)
    recover_lead_phones(db)
    cursor = 0
    count = 0
    while True:
        rows = db.scalars(select(BotUser).where(BotUser.id > cursor).order_by(BotUser.id).limit(500)).all()
        if not rows:
            break
        for member in rows:
            cursor = member.id
            if not member.bale_user_id.strip():
                continue
            insert_once(db, CentralUser, {"bale_user_id": member.bale_user_id,
                "first_seen_at": member.first_seen_at, "last_seen_at": member.last_seen_at}, ["bale_user_id"])
            central = db.scalar(select(CentralUser).where(CentralUser.bale_user_id == member.bale_user_id).with_for_update())
            central.display_name = central.display_name or " ".join(x for x in (member.first_name, member.last_name) if x).strip()
            central.username = central.username or member.username
            central.chat_id = central.chat_id or member.chat_id
            if not central.phone and member.phone:
                central.phone, central.phone_source = member.phone, member.phone_source
            if _utc(member.first_seen_at) < _utc(central.first_seen_at):
                central.first_seen_at = member.first_seen_at
            if _utc(member.last_seen_at) > _utc(central.last_seen_at):
                central.last_seen_at = member.last_seen_at
            db.flush()
            count += 1
    return count


def user_events(bot_id, user_id, chat_id=None):
    """Do not equate chat IDs with user IDs. Legacy chat-only rows are tagged."""
    legacy = Event.payload_json.like('%"source": "messages.jsonl"%')
    identity = and_(Event.bale_user_id == user_id, ~legacy)
    if chat_id:
        chat_owners = select(func.count()).select_from(BotUser).where(
            BotUser.bot_id == bot_id, BotUser.chat_id == chat_id,
        ).scalar_subquery()
        identity = or_(identity, and_(Event.bale_user_id == chat_id,
            legacy, chat_owners == 1))
    return and_(Event.bot_id == bot_id, identity)


def interaction_count(db, member):
    # One received message/callback update, not the sum of a message and its
    # derived button-click event. Dedupe is enforced at event insertion.
    return db.scalar(select(func.count()).select_from(Event).where(
        user_events(member.bot_id, member.bale_user_id, member.chat_id),
        Event.event_type.in_(("message.received", "callback.received")),
    )) or 0


def membership_view(db, member, tenant):
    return {"bot_id": member.bot_id, "tenant_name": tenant.display_name,
            "environment": tenant.environment, "chat_id": member.chat_id,
            "phone": member.phone, "phone_source": member.phone_source,
            "interactions": interaction_count(db, member),
            "first_seen_at": member.first_seen_at.isoformat(), "last_seen_at": member.last_seen_at.isoformat()}


def central_view(user):
    return {"bale_user_id": user.bale_user_id, "chat_id": user.chat_id,
            "display_name": user.display_name or "ثبت نشده", "username": user.username,
            "phone": user.phone, "phone_source": user.phone_source,
            "first_seen_at": user.first_seen_at.isoformat(), "last_seen_at": user.last_seen_at.isoformat()}


def list_users(db, *, page=1, page_size=50, q="", bot_id="", environment=""):
    page, page_size = max(page, 1), min(max(page_size, 1), 100)
    query = select(CentralUser)
    member_query = select(BotUser.id).join(Tenant, Tenant.bot_id == BotUser.bot_id).where(BotUser.bale_user_id == CentralUser.bale_user_id)
    if bot_id:
        member_query = member_query.where(BotUser.bot_id == bot_id)
    if environment in {"test", "production"}:
        member_query = member_query.where(Tenant.environment == environment)
    if bot_id or environment:
        query = query.where(member_query.exists())
    if q.strip():
        term = q.strip().translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
        needle = f"%{term}%"
        match_member = member_query.where(or_(BotUser.phone.ilike(needle), BotUser.chat_id.ilike(needle),
            BotUser.first_name.ilike(needle), BotUser.last_name.ilike(needle), BotUser.bot_id.ilike(needle), Tenant.display_name.ilike(needle))).exists()
        query = query.where(or_(CentralUser.bale_user_id.ilike(needle), CentralUser.phone.ilike(needle),
            CentralUser.display_name.ilike(needle), CentralUser.username.ilike(needle), match_member))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(query.order_by(CentralUser.last_seen_at.desc(), CentralUser.id).offset((page - 1) * page_size).limit(page_size)).all()
    results = []
    for user in rows:
        memberships = db.execute(select(BotUser, Tenant).join(Tenant, Tenant.bot_id == BotUser.bot_id).where(BotUser.bale_user_id == user.bale_user_id).order_by(BotUser.bot_id)).all()
        bots = [membership_view(db, m, t) for m, t in memberships
                if (not environment or t.environment == environment) and (not bot_id or m.bot_id == bot_id)]
        results.append({**central_view(user), "bots": bots, "interactions": sum(m["interactions"] for m in bots)})
    url = db.get_bind().url
    from pathlib import Path
    return {"users": results, "page": page, "page_size": page_size, "total": total, "pages": max(1, (total + page_size - 1) // page_size),
            "database": {"driver": url.drivername, "name": Path(url.database or "").name}}


def _lead_json_field(db, key):
    if db.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import JSONB
        return cast(Lead.payload_json, JSONB)[key].astext
    safe_json = case((func.json_valid(Lead.payload_json) == 1, Lead.payload_json), else_="{}")
    return func.json_extract(safe_json, "$." + key)


def list_unmatched_contacts(db, *, page=1, page_size=25, q="", bot_id="", environment=""):
    """A lead remains a contact, not a fabricated central user. SQL pagination."""
    phone = _lead_json_field(db, "phone")
    payload_id = func.nullif(func.trim(_lead_json_field(db, "user_id")), "")
    stored_id = func.nullif(func.trim(Lead.bale_user_id), "")
    identity = case((and_(stored_id.is_not(None), payload_id.is_not(None), stored_id != payload_id), None),
                    else_=func.coalesce(stored_id, payload_id))
    matched = select(BotUser.id).where(BotUser.bot_id == Lead.bot_id, BotUser.bale_user_id == identity).exists()
    query = select(Lead, Tenant).join(Tenant, Tenant.bot_id == Lead.bot_id).where(
        phone.is_not(None), func.trim(phone) != "", ~matched)
    if bot_id:
        query = query.where(Lead.bot_id == bot_id)
    if environment in {"test", "production"}:
        query = query.where(Tenant.environment == environment)
    if q.strip():
        needle = "%" + normalize_digits(q) + "%"
        query = query.where(or_(phone.ilike(needle), _lead_json_field(db, "name").ilike(needle),
                               Lead.bot_id.ilike(needle), Tenant.display_name.ilike(needle), identity.ilike(needle)))
    page, page_size = max(1, page), min(100, max(1, page_size))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.execute(query.order_by(Lead.created_at.desc(), Lead.id.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    contacts = []
    for lead, tenant in rows:
        payload = _lead_payload(lead)
        contacts.append({"lead_id": lead.id, "display_name": str(payload.get("name") or "ثبت نشده"),
                         "phone": str(payload.get("phone") or ""), "bot_id": lead.bot_id,
                         "tenant_name": tenant.display_name, "phone_source": "سرنخ تاریخی؛ هویت تطبیق نیافته",
                         "created_at": lead.created_at.isoformat()})
    return {"contacts": contacts, "total": total, "page": page, "page_size": page_size,
            "pages": max(1, (total + page_size - 1) // page_size)}


def owner_candidates(db, bot_id, *, q="", page=1, page_size=25):
    """Only observed senders in this bot; chat ID is a separate observed value."""
    observed = select(Event.id).where(Event.bot_id == BotUser.bot_id, Event.bale_user_id == BotUser.bale_user_id,
        Event.event_type.in_(("message.received", "callback.received")), Event.dedupe_key.like("runtime:" + bot_id + ":%" )).exists()
    query = select(BotUser, CentralUser).outerjoin(CentralUser, CentralUser.bale_user_id == BotUser.bale_user_id).where(BotUser.bot_id == bot_id, observed)
    if q.strip():
        needle = "%" + normalize_digits(q) + "%"
        query = query.where(or_(BotUser.first_name.ilike(needle), BotUser.last_name.ilike(needle),
                               BotUser.username.ilike(needle), BotUser.phone.ilike(needle), CentralUser.phone.ilike(needle), BotUser.bale_user_id.ilike(needle)))
    page, page_size = max(1, page), min(50, max(1, page_size))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.execute(query.order_by(BotUser.last_seen_at.desc(), BotUser.id).offset((page - 1) * page_size).limit(page_size)).all()
    result = []
    for member, central in rows:
        event = db.scalar(select(Event).where(Event.bot_id == bot_id, Event.bale_user_id == member.bale_user_id,
            Event.event_type.in_(("message.received", "callback.received")), Event.dedupe_key.like("runtime:" + bot_id + ":%" )).order_by(Event.occurred_at.desc(), Event.id.desc()).limit(1))
        try:
            chat_id = str(json.loads(event.payload_json or "{}").get("chat_id") or "")
        except (ValueError, TypeError):
            chat_id = ""
        result.append({"bale_user_id": member.bale_user_id, "chat_id": chat_id or None,
                       "name": " ".join(x for x in (member.first_name, member.last_name) if x).strip() or member.username or "ثبت نشده",
                       "phone": member.phone or (central.phone if central else None), "eligible": bool(re.fullmatch(r"[0-9]+", chat_id) and int(chat_id) > 0)})
    return {"users": result, "total": total, "page": page, "pages": max(1, (total + page_size - 1) // page_size)}


def user_detail(db, user_id, *, page=1, page_size=50, bot_id=""):
    user = db.scalar(select(CentralUser).where(CentralUser.bale_user_id == user_id))
    if user is None:
        return None
    page, page_size = max(page, 1), min(max(page_size, 1), 100)
    members = db.execute(select(BotUser, Tenant).join(Tenant, Tenant.bot_id == BotUser.bot_id).where(BotUser.bale_user_id == user_id)).all()
    bots = [membership_view(db, m, t) for m, t in members]
    conditions = [user_events(m.bot_id, user_id, m.chat_id) for m, _ in members if not bot_id or m.bot_id == bot_id]
    query = select(Event).where(or_(*conditions)) if conditions else select(Event).where(False)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    events = db.scalars(query.order_by(Event.occurred_at.desc(), Event.id.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    click_query = select(ButtonClick).where(ButtonClick.bale_user_id == user_id,
        ButtonClick.bot_id.in_([m.bot_id for m, _ in members if not bot_id or m.bot_id == bot_id]))
    clicks_total = db.scalar(select(func.count()).select_from(click_query.subquery())) or 0
    clicks = db.scalars(click_query.order_by(ButtonClick.occurred_at.desc(), ButtonClick.id.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return {"user": central_view(user), "bots": bots,
            "events": [{"bot_id": e.bot_id, "type": e.event_type, "outcome": e.outcome, "at": e.occurred_at.isoformat()} for e in events],
            "button_clicks": [{"bot_id": c.bot_id, "button_id": c.button_id, "label": c.button_label, "at": c.occurred_at.isoformat()} for c in clicks],
            "clicks_total": clicks_total,
            "page": page, "page_size": page_size, "total": total,
            "pages": max(1, (max(total, clicks_total) + page_size - 1) // page_size)}
