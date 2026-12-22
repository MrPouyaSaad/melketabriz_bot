"""Phase 09: independent AI Chat CRM Reporter Bot infrastructure.

This is ONLY the AI Chat CRM reporter. It is fully separate from the
general Advisor24 Reporter Bot, the filing reporter and every other bot:
its own token (AI_CHAT_CRM_REPORTER_BALE_BOT_TOKEN), its own manager
recipient list (AI_CHAT_CRM_REPORTER_MANAGER_BALE_IDS), its own queue
tables on the panel engine and its own daily-report time setting.

Rules enforced here:
- Only AI Chat CRM events become notifications.
- A manager sees only ``recipient_panel='manager'`` rows; an advisor
  sees only rows hashed to his own subject. The in-panel center and the
  Bale delivery read the same queue rows.
- Queue bodies contain no contact data. Direct advisor assignment messages
  resolve consented contact details at delivery time only.
- ``dedupe_key`` is unique, so a repeated scan/event cannot duplicate a
  notification. Failed Bale delivery increments ``attempts`` and sets a
  backoff ``next_attempt_at`` so a later flush retries it.
- Without the reporter token, delivery stays ``pending`` (rows remain
  visible in the panel center) and nothing is sent anywhere.
"""
from __future__ import annotations

import hashlib
import os
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import Column, Integer, MetaData, String, Table, Text, and_, select, update

_metadata = MetaData()
notifications = Table(
    "ai_chat_crm_notifications", _metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("dedupe_key", String(255), nullable=False, unique=True, index=True),
    Column("kind", String(32), nullable=False, index=True),
    Column("recipient_panel", String(16), nullable=False, index=True),
    Column("recipient_subject_hash", String(64), nullable=False, default="", index=True),
    Column("recipient_bale_user_id", String(64), nullable=False, default=""),
    Column("title", String(200), nullable=False, default=""),
    Column("body", Text, nullable=False, default=""),
    Column("link_path", String(120), nullable=False, default=""),
    Column("status", String(16), nullable=False, default="pending", index=True),
    Column("attempts", Integer, nullable=False, default=0),
    Column("last_error", String(300), nullable=False, default=""),
    Column("next_attempt_at", Integer, nullable=False, default=0),
    Column("read_at", Integer, nullable=True),
    Column("created_at", Integer, nullable=False),
    Column("sent_at", Integer, nullable=True),
)
settings_table = Table(
    "ai_chat_crm_reporter_settings", _metadata,
    Column("setting_key", String(64), primary_key=True),
    Column("setting_value", String(500), nullable=False, default=""),
)
TABLES = (notifications, settings_table)

KIND_LABELS = {
    "new_visit": "درخواست بازدید جدید",
    "customer_assigned": "تخصیص مشتری",
    "visit_assigned": "تخصیص بازدید",
    "nofile_demand": "تقاضای بدون فایل مناسب",
    "overdue_followup": "پیگیری عقب‌افتاده",
    "visit_result": "نتیجه بازدید",
    "new_sale": "درخواست فروش جدید",
    "sale_assigned": "تخصیص درخواست فروش",
    "daily_report": "گزارش روزانه",
}
KINDS = tuple(KIND_LABELS)
MAX_ATTEMPTS = 5
SCAN_WINDOW_SECONDS = 7 * 86400

_PANEL_HOSTS = {"manager": "https://axis-m4.advisor24.ir", "advisor": "https://orbit-c9.advisor24.ir"}


def ensure_schema(engine) -> None:
    if engine is not None:
        _metadata.create_all(engine, tables=list(TABLES), checkfirst=True)


def _hash(value: str) -> str:
    return hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()


def panel_base(panel: str, env) -> str:
    e = os.environ if env is None else env
    key = "AI_CHAT_CRM_REPORTER_MANAGER_BASE_URL" if panel == "manager" else "AI_CHAT_CRM_REPORTER_ADVISOR_BASE_URL"
    return str(e.get(key) or _PANEL_HOSTS.get(panel, "")).rstrip("/")


def panel_link(panel: str, section: str, env) -> str:
    return panel_base(panel, env) + "/panel#" + section


def _get_setting(engine, key: str) -> str | None:
    ensure_schema(engine)
    with engine.begin() as conn:
        row = conn.execute(select(settings_table).where(
            settings_table.c.setting_key == key)).mappings().first()
    return row["setting_value"] if row else None


def _set_setting(engine, key: str, value: str) -> None:
    ensure_schema(engine)
    with engine.begin() as conn:
        existing = conn.execute(select(settings_table).where(
            settings_table.c.setting_key == key)).fetchone()
        if existing:
            conn.execute(update(settings_table).where(
                settings_table.c.setting_key == key).values(setting_value=value))
        else:
            conn.execute(settings_table.insert().values(setting_key=key, setting_value=value))


def kind_enabled(engine, kind: str) -> bool:
    return (_get_setting(engine, "kind:" + kind) or "1") == "1"


def daily_time(engine, env) -> str:
    e = os.environ if env is None else env
    value = (_get_setting(engine, "daily_time") or str(e.get("AI_CHAT_CRM_REPORTER_DAILY_TIME") or "") or "08:00").strip()
    parts = value.split(":")
    try:
        hh, mm = int(parts[0]), int(parts[1])
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return "%02d:%02d" % (hh, mm)
    except (ValueError, IndexError):
        pass
    return "08:00"


def _confirmed_bale_id(engine, panel: str, subject: str = "") -> str:
    """Confirmed Bale id only; manual/pending ids never receive notices."""
    try:
        from ai_chat.core.ai_chat_crm_bale_link import confirmed_bale_id, ensure_schema as _lens
        _lens(engine)
        return confirmed_bale_id(engine, panel=panel, subject=subject or "")
    except Exception:
        return ""


def manager_bale_ids(env, engine=None) -> list[str]:
    e = os.environ if env is None else env
    raw = str(e.get("AI_CHAT_CRM_REPORTER_MANAGER_BALE_IDS") or "")
    out = [x.strip() for x in raw.split(",") if x.strip()]
    if engine is not None:
        try:
            from ai_chat.core.ai_chat_crm_bale_link import ensure_schema as _les, links_table as _lt
            from sqlalchemy import select as _sel, and_ as _and
            _les(engine)
            with engine.begin() as _conn:
                rows = _conn.execute(_sel(_lt.c.bale_user_id).where(_and(
                    _lt.c.account_panel == "manager",
                    _lt.c.status == "confirmed"))).fetchall()
            for r in rows:
                bid = str(r[0] or "").strip()
                if bid and bid not in out:
                    out.append(bid)
        except Exception:
            pass
    return out


def reporter_token(env, engine=None) -> str:
    e = os.environ if env is None else env
    token = str(e.get("AI_CHAT_CRM_REPORTER_BALE_BOT_TOKEN") or "").strip()
    if token:
        return token
    # Fall back to the token stored on the dedicated ai_chat ReporterBot
    # row (registered in the main Advisor24 panel). Never the central bot.
    if engine is not None:
        try:
            from ai_chat.core.ai_chat_crm_bale_link import resolve_reporter_token as _rrt
            from core.db import session_scope as _sc
            with _sc() as _sdb:
                return _rrt(env, _sdb) or ""
        except Exception:
            return ""
    return ""


def get_settings(engine, env) -> dict:
    return {
        "kinds": {k: kind_enabled(engine, k) for k in KINDS},
        "kind_labels": dict(KIND_LABELS),
        "daily_time": daily_time(engine, env),
        "token_configured": bool(reporter_token(env, engine)),
        "manager_recipients_configured": bool(manager_bale_ids(env, engine)),
    }


def update_settings(engine, values: dict) -> dict:
    kinds = values.get("kinds") if isinstance(values.get("kinds"), dict) else {}
    for kind in KINDS:
        if kind in kinds:
            _set_setting(engine, "kind:" + kind, "1" if kinds[kind] else "0")
    dt = str(values.get("daily_time") or "").strip()
    if dt:
        daily_time(engine, {"AI_CHAT_CRM_REPORTER_DAILY_TIME": dt})  # validate shape
        parts = dt.split(":")
        try:
            hh, mm = int(parts[0]), int(parts[1])
        except (ValueError, IndexError, TypeError):
            raise ValueError("invalid daily_time") from None
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            raise ValueError("invalid daily_time")
        _set_setting(engine, "daily_time", "%02d:%02d" % (hh, mm))
    return get_settings(engine, {})


def enqueue(engine, *, kind: str, dedupe_key: str, panel: str, subject: str = "",
            bale_user_id: str = "", title: str, body: str, section: str, now: int) -> dict:
    """Insert one notification unless disabled or already present."""
    if engine is None or kind not in KINDS:
        return {"ok": False, "reason": "unavailable"}
    if not kind_enabled(engine, kind):
        return {"ok": True, "skipped": "disabled", "kind": kind}
    ensure_schema(engine)
    with engine.begin() as conn:
        existing = conn.execute(select(notifications).where(
            notifications.c.dedupe_key == dedupe_key)).mappings().first()
        if existing:
            return {"ok": True, "duplicate": True, "id": existing["id"]}
        result = conn.execute(notifications.insert().values(
            dedupe_key=dedupe_key, kind=kind, recipient_panel=panel,
            recipient_subject_hash=_hash(subject) if subject else "",
            recipient_bale_user_id=str(bale_user_id or "")[:64],
            title=title[:200], body=body[:2000], link_path=section,
            status="pending", attempts=0, last_error="", next_attempt_at=0,
            read_at=None, created_at=now, sent_at=None))
        nid = result.inserted_primary_key[0]
    return {"ok": True, "id": nid}


def _scoped_stmt(panel: str, subject: str | None):
    stmt = select(notifications).order_by(notifications.c.id.desc())
    if panel == "manager":
        return stmt.where(notifications.c.recipient_panel == "manager")
    return stmt.where(and_(
        notifications.c.recipient_panel == "advisor",
        notifications.c.recipient_subject_hash == _hash(subject or "")))


def list_notifications(engine, panel: str, subject: str | None = None, limit: int = 100) -> dict:
    ensure_schema(engine)
    stmt = _scoped_stmt(panel, subject).limit(max(1, min(limit, 200)))
    with engine.begin() as conn:
        rows = [dict(r) for r in conn.execute(stmt).mappings().all()]
    # unread count via the same scoped statement plus the read filter
    with engine.begin() as conn:
        unread_rows = conn.execute(_scoped_stmt(panel, subject).where(
            notifications.c.read_at.is_(None))).fetchall()
    return {"ok": True, "panel": panel, "unread": len(unread_rows),
            "items": [{k: r[k] for k in ("id", "kind", "title", "body", "link_path", "status",
                                        "attempts", "read_at", "created_at", "sent_at")} for r in rows]}


def mark_read(engine, panel: str, subject: str | None, notification_id: int, now: int) -> bool:
    ensure_schema(engine)
    stmt = _scoped_stmt(panel, subject).where(notifications.c.id == notification_id)
    with engine.begin() as conn:
        row = conn.execute(stmt).mappings().first()
        if not row or row["read_at"] is not None:
            return bool(row and row["read_at"] is not None)
        conn.execute(update(notifications).where(
            notifications.c.id == notification_id).values(read_at=now))
    return True


def mark_all_read(engine, panel: str, subject: str | None, now: int) -> int:
    ensure_schema(engine)
    with engine.begin() as conn:
        ids = [r[0] for r in conn.execute(_scoped_stmt(panel, subject).where(
            notifications.c.read_at.is_(None))).fetchall()]
        for nid in ids:
            conn.execute(update(notifications).where(
                notifications.c.id == nid).values(read_at=now))
    return len(ids)


def _today_key(now: int) -> str:
    tz = timezone(timedelta(hours=3, minutes=30))
    return datetime.fromtimestamp(now, tz).strftime("%Y-%m-%d")


def _past_daily_time(now: int, hhmm: str) -> bool:
    tz = timezone(timedelta(hours=3, minutes=30))
    lt = datetime.fromtimestamp(now, tz)
    hh, mm = (int(x) for x in hhmm.split(":"))
    return (lt.hour, lt.minute) >= (hh, mm)


# -- event hooks ---------------------------------------------------------

def notify_customer_assigned(engine, advisor_subject: str, advisor_bale_id: str = "",
                             customer_id: str = "", now: int = 0) -> dict:
    _bid = _confirmed_bale_id(engine, "advisor", advisor_subject) or advisor_bale_id
    return enqueue(engine, kind="customer_assigned",
                   dedupe_key="customer_assigned:%s:%s" % (_hash(advisor_subject)[:16], customer_id),
                   panel="advisor", subject=advisor_subject, bale_user_id=_bid,
                   title="مشتری جدید به شما اختصاص داده شد",
                   body="مدیر سامانه مشتری جدیدی را به شما اختصاص داد. جزئیات در پنل شماست.",
                   section="customers", now=now)


def notify_visit_assigned(engine, advisor_subject: str, advisor_bale_id: str = "",
                          visit_id: str = "", now: int = 0) -> dict:
    _bid = _confirmed_bale_id(engine, "advisor", advisor_subject) or advisor_bale_id
    return enqueue(engine, kind="visit_assigned",
                   dedupe_key="visit_assigned:%s:%s" % (visit_id, _hash(advisor_subject)[:16]),
                   panel="advisor", subject=advisor_subject, bale_user_id=_bid,
                   title="درخواست بازدید به شما اختصاص داده شد",
                   body="درخواست بازدید جدیدی به شما اختصاص داده شد. جزئیات در پنل شماست.",
                   section="visits", now=now)


def notify_sale_assigned(engine, advisor_subject: str, advisor_bale_id: str = "",
                         sale_id: str = "", now: int = 0) -> dict:
    _bid = _confirmed_bale_id(engine, "advisor", advisor_subject) or advisor_bale_id
    return enqueue(engine, kind="sale_assigned",
                   dedupe_key="sale_assigned:%s:%s" % (sale_id, _hash(advisor_subject)[:16]),
                   panel="advisor", subject=advisor_subject, bale_user_id=_bid,
                   title="درخواست فروش به شما اختصاص داده شد",
                   body="درخواست فروش فایل جدیدی به شما اختصاص داده شد. جزئیات در پنل شماست.",
                   section="sales", now=now)


def notify_visit_result(engine, now: int, note_id: int) -> dict:
    return enqueue(engine, kind="visit_result",
                   dedupe_key="visit_result:%s" % note_id,
                   panel="manager",
                   title="نتیجه بازدید ثبت شد",
                   body="مشاور نتیجه بازدید را ثبت کرد. جزئیات در پنل مدیر است.",
                   section="visits", now=now)


# -- scan ----------------------------------------------------------------

def scan_events(engine, env, now: int, data=None, advisor_rows=None) -> dict:
    """Create scan-based notifications (idempotent by dedupe_key).

    ``data`` is a CRMData instance; ``advisor_rows`` is a list of advisor
    dicts (subject/username/bale_user_id) from AdvisorRepository.
    """
    ensure_schema(engine)
    created = {"new_visit": 0, "nofile_demand": 0, "overdue_followup": 0, "new_sale": 0, "daily_report": 0}
    if data is None:
        return {"ok": True, "created": created}
    advisors = list(advisor_rows or [])
    by_subject = {a.get("keycloak_subject") or "": a for a in advisors if a.get("keycloak_subject")}

    # New visit requests (last 7 days so a first scan does not flood).
    try:
        visits = data.visits().get("items", [])
    except Exception:
        visits = []
    for v in visits:
        if (v.get("created_at") or 0) < now - SCAN_WINDOW_SECONDS:
            continue
        r = enqueue(engine, kind="new_visit", dedupe_key="new_visit:%s" % v.get("visit_id"),
                    panel="manager", title="درخواست بازدید جدید",
                    body="درخواست بازدید جدیدی توسط مشتری ثبت شده است.",
                    section="visits", now=now)
        if r.get("id") and not r.get("duplicate"):
            created["new_visit"] += 1

    # New sale file requests (last 7 days so a first scan does not flood).
    try:
        sales = data.sale_requests().get("items", [])
    except Exception:
        sales = []
    for sale in sales:
        if (sale.get("created_at") or 0) < now - SCAN_WINDOW_SECONDS:
            continue
        r = enqueue(engine, kind="new_sale", dedupe_key="new_sale:%s" % sale.get("sale_id"),
                    panel="manager", title="درخواست فروش جدید",
                    body="فروشنده‌ای فایل فروش جدیدی ثبت کرده است. بررسی و تخصیص مشاور لازم است.",
                    section="sales", now=now)
        if r.get("id") and not r.get("duplicate"):
            created["new_sale"] += 1

    # Demands without a matching file (one aggregate per day).
    try:
        without = len(data.demands().get("without_files", []))
    except Exception:
        without = 0
    if without:
        r = enqueue(engine, kind="nofile_demand", dedupe_key="nofile_demand:%s" % _today_key(now),
                    panel="manager", title="تقاضای بدون فایل مناسب",
                    body="%s تقاضا بدون فایل مناسب وجود دارد. بررسی و پیگیری لازم است." % without,
                    section="demands", now=now)
        if r.get("id") and not r.get("duplicate"):
            created["nofile_demand"] += 1

    # Overdue follow-ups per advisor (own rows only ever reach that advisor).
    try:
        from ai_chat.core.ai_chat_crm_advisor_work import AdvisorWorkRepository
        work = AdvisorWorkRepository(engine)
        for subj, adv in by_subject.items():
            mine = work.list_notes(subj)
            due = sum(1 for n in mine if n.get("next_followup_at") and n["next_followup_at"] <= now)
            if due:
                r = enqueue(engine, kind="overdue_followup",
                            dedupe_key="overdue:%s:%s" % (_hash(subj)[:16], _today_key(now)),
                            panel="advisor", subject=subj,
                            bale_user_id=_confirmed_bale_id(engine, "advisor", subj),
                            title="پیگیری عقب‌افتاده دارید",
                            body="%s پیگیری شما سررسید گذشته است." % due,
                            section="tasks", now=now)
                if r.get("id") and not r.get("duplicate"):
                    created["overdue_followup"] += 1
    except Exception:
        pass

    # Daily report at the configured time (once per recipient per day).
    if _past_daily_time(now, daily_time(engine, env)):
        try:
            rep = data.report()
            body_m = ("مشتری یکتا: %s · تقاضا: %s · تقاضای بدون فایل: %s · بازدید امروز: %s · فروش امروز: %s"
                      % (rep.get("customers", 0), rep.get("demands", 0),
                         rep.get("without_files", 0), rep.get("visits_today", 0),
                         rep.get("sales_today", 0)))
            r = enqueue(engine, kind="daily_report", dedupe_key="daily_report:manager:%s" % _today_key(now),
                        panel="manager", title="گزارش روزانه عملکرد مجموعه", body=body_m,
                        section="reports", now=now)
            if r.get("id") and not r.get("duplicate"):
                created["daily_report"] += 1
            for subj, adv in by_subject.items():
                try:
                    my = data.report(subject=subj)
                except Exception:
                    continue
                body_a = ("مشتری اختصاص‌یافته: %s · تقاضا: %s · بازدید: %s · فروش: %s"
                          % (my.get("customers", 0), my.get("demands", 0), my.get("visits_total", 0),
                             my.get("sales_total", 0)))
                r = enqueue(engine, kind="daily_report",
                            dedupe_key="daily_report:advisor:%s:%s" % (_hash(subj)[:16], _today_key(now)),
                            panel="advisor", subject=subj, bale_user_id=_confirmed_bale_id(engine, "advisor", subj),
                            title="گزارش روزانه عملکرد من", body=body_a, section="report", now=now)
                if r.get("id") and not r.get("duplicate"):
                    created["daily_report"] += 1
        except Exception:
            pass
    return {"ok": True, "created": created}


# -- delivery ------------------------------------------------------------

async def _default_sender(bale_user_id: str, text: str, token: str) -> bool:
    from core.bale import default_client_factory
    client = default_client_factory(token)
    try:
        await client.send_message(bale_user_id, text)
        return True
    finally:
        await client.aclose()


def _message_text(row: dict, env) -> str:
    link = panel_link(row["recipient_panel"], row["link_path"] or "overview", env)
    return "%s\n\n%s\n\nمشاهده در پنل:\n%s" % (row["title"], row["body"], link)


def _assignment_contact(engine, env, row, subject):
    from ai_chat.core.ai_chat_crm_accounts import AccountRepository, PANEL_ROLE
    from ai_chat.core.ai_chat_crm_data import CRMData, _WS
    account = AccountRepository(engine).get_by_subject(subject)
    if not account or not account["enabled"] or account["role"] != PANEL_ROLE["advisor"]:
        return ""
    data = CRMData(engine, env)
    link = data.arm_link_for("advisor", subject)
    if not link:
        return ""
    sale = row["kind"] == "sale_assigned"
    source, assignments, field = (
        ("chat_central_sale_requests", "chat_central_sale_assignments", "sale_id") if sale else
        ("chat_central_visits", "chat_central_assignments", "visit_id"))
    entity = row["dedupe_key"].split(":")[1]
    db = data._connect()
    try:
        hit = db.execute(
            f"SELECT r.customer_id FROM {source} r JOIN {assignments} a ON a.{field}=r.id "
            "WHERE r.workspace=? AND r.id=? AND a.owner_id=? AND a.advisor_tenant_id=? "
            "AND r.advisor_tenant_id=a.advisor_tenant_id",
            (_WS, entity, link["arm_owner_id"], link["arm_tenant_id"])).fetchone()
        if not hit:
            return ""
        item = {"customer_id": hit[0]}
        data._advisor_contacts(db, subject, [item])
        contact = item.get("contact") or {}
        name = " ".join((contact.get("name") or "").split())
        digits = "".join(str(int(c)) for c in contact.get("phone") or "" if c.isdecimal())
        return "\n".join(line for line in (
            "نام مشتری: " + name if name else "",
            "شماره تماس: " + digits if digits else "") if line)
    finally:
        db.close()


async def flush_pending(engine, env, now: int, sender=None, limit: int = 20) -> dict:
    """Try to deliver pending/failed rows. No token = stay pending.

    ``sender`` is an injectable async callable (bale_user_id, text)->bool
    used by tests; production always uses the reporter-only token.
    """
    ensure_schema(engine)
    token = reporter_token(env, engine)
    if sender is None and not token:
        return {"ok": True, "no_token": True, "sent": 0, "failed": 0, "pending": 0}
    stmt = select(notifications).where(and_(
        notifications.c.status.in_(("pending", "failed")),
        notifications.c.attempts < MAX_ATTEMPTS,
    )).order_by(notifications.c.id).limit(limit)
    with engine.begin() as conn:
        rows = [dict(r) for r in conn.execute(stmt).mappings().all()]
    sent = failed = 0
    for row in rows:
        if row["next_attempt_at"] and row["next_attempt_at"] > now:
            continue
        if not kind_enabled(engine, row["kind"]):
            with engine.begin() as conn:
                conn.execute(update(notifications).where(notifications.c.id == row["id"])
                             .values(status="disabled"))
            continue
        text = _message_text(row, env)
        targets = ([row["recipient_bale_user_id"]] if row["recipient_panel"] == "advisor"
                   else manager_bale_ids(env, engine))
        if row["recipient_panel"] == "advisor":
            # Confirmed-only: deliver only if the stored id is a confirmed
            # link for some account (checked by membership below).
            try:
                from ai_chat.core.ai_chat_crm_bale_link import ensure_schema as _le2, links_table as _lt2
                _le2(engine)
                with engine.begin() as _c2:
                    _hits = _c2.execute(select(_lt2.c.account_subject).where(and_(
                        _lt2.c.account_panel == "advisor",
                        _lt2.c.bale_user_id == str(row["recipient_bale_user_id"]),
                        _lt2.c.status == "confirmed"))).scalars().all()
                subject = next((s for s in _hits if _hash(s) == row["recipient_subject_hash"]), None)
                if not subject or _confirmed_bale_id(engine, "advisor", subject) != str(row["recipient_bale_user_id"]):
                    targets = []
                elif row["kind"] in {"sale_assigned", "visit_assigned"}:
                    contact = _assignment_contact(engine, env, row, subject)
                    if contact:
                        text = _message_text({**row, "body": row["body"] + "\n\n" + contact}, env)
            except Exception:
                targets = []
        targets = [t for t in targets if t]
        if not targets:
            # No Bale recipient configured: keep the panel row, do not burn attempts.
            continue
        ok_any = False
        last_err = ""
        for target in targets:
            try:
                if sender is not None:
                    ok = bool(await sender(target, text))
                else:
                    ok = await _default_sender(target, text, token)
                ok_any = ok_any or ok
                if not ok:
                    last_err = "sender returned false"
            except Exception as exc:  # delivery must never break the panel request
                last_err = type(exc).__name__
        attempts = row["attempts"] + 1
        with engine.begin() as conn:
            if ok_any:
                conn.execute(update(notifications).where(notifications.c.id == row["id"]).values(
                    status="sent", attempts=attempts, sent_at=now, last_error=""))
                sent += 1
            else:
                backoff = now + 60 * (2 ** min(attempts, 5))
                conn.execute(update(notifications).where(notifications.c.id == row["id"]).values(
                    status="failed", attempts=attempts, last_error=last_err[:300],
                    next_attempt_at=backoff if attempts < MAX_ATTEMPTS else 0))
                failed += 1
    return {"ok": True, "sent": sent, "failed": failed}
