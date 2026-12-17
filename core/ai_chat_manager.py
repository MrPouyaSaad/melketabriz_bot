"""Read-only, organization-scoped AI Chat views for the customer-relations role."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time

from cryptography.fernet import Fernet, InvalidToken

PHONE = re.compile(r"(?<!\d)(?:\+98|0098|98|0)[\s-]*9(?:[\s-]*\d){9}(?!\d)")
EMAIL = re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")


def _anon(value: str) -> str:
    return hashlib.sha256(str(value).encode()).hexdigest()[:16]


def _redact(value, private_values=()):
    text = "" if value is None else str(value)
    for private in sorted((str(v) for v in private_values if v), key=len, reverse=True):
        text = text.replace(private, "[اطلاعات شناسایی حذف شد]")
    text = PHONE.sub("[شماره حذف شد]", text)
    return EMAIL.sub("[شناسه حذف شد]", text)


def _private_values(db, customer_id):
    values = []
    row = db.execute("SELECT name_ciphertext FROM chat_customer_intake WHERE workspace=? AND customer_id=?",
                     ("org:melketabriz", customer_id)).fetchone()
    if row:
        try:
            from core.settings import AI_CHAT_CONTACT_ENCRYPTION_KEY
            if AI_CHAT_CONTACT_ENCRYPTION_KEY:
                values.append(Fernet(AI_CHAT_CONTACT_ENCRYPTION_KEY.encode()).decrypt(row[0].encode()).decode())
        except (InvalidToken, ValueError):
            pass
    rows = db.execute("SELECT contact_ciphertext FROM chat_identities WHERE workspace=? AND customer_id=?",
                      ("org:melketabriz", customer_id)).fetchall()
    try:
        from core.settings import AI_CHAT_CONTACT_ENCRYPTION_KEY
        key = Fernet(AI_CHAT_CONTACT_ENCRYPTION_KEY.encode()) if AI_CHAT_CONTACT_ENCRYPTION_KEY else None
        for item in rows:
            if key and item[0]:
                values.append(key.decrypt(item[0].encode()).decode())
    except (InvalidToken, ValueError):
        pass
    return values


def _state(db, conversation_id, messages, customer_id):
    actions = [r[0] for r in db.execute(
        "SELECT action FROM chat_activities WHERE workspace=? AND customer_id=? ORDER BY id",
        ("org:melketabriz", customer_id)).fetchall()] if customer_id else []
    visit = db.execute("SELECT status FROM chat_central_visits WHERE workspace=? AND conversation_id=?",
                       ("org:melketabriz", conversation_id)).fetchone()
    outbox = db.execute("""SELECT o.status,o.last_error FROM chat_central_visit_outbox o
                           JOIN chat_central_visits v ON v.id=o.visit_id
                           WHERE v.conversation_id=? ORDER BY o.updated_at DESC LIMIT 1""",
                       (conversation_id,)).fetchone()
    last = messages[-1] if messages else None
    asked_visit = any("بازدید" in str(m.get("content", "")) for m in messages if isinstance(m, dict))
    return {
        "unanswered": bool(last and last.get("role") == "user"),
        "search_error": any(x in {"search_failed", "search_error"} for x in actions),
        "visit_without_record": asked_visit and not visit,
        "delivery_failed": bool(outbox and outbox[1]) or bool(outbox and outbox[0] == "failed"),
        "crm_status": "visit_recorded" if visit else "conversation_only",
        "report_status": (outbox[0] if outbox else "not_queued"),
        "search_status": "error" if any(x in {"search_failed", "search_error"} for x in actions)
            else "no_data" if not customer_id else
            "no_result" if not any(x == "properties_suggested" for x in actions) else "result",
    }


def _conversation_messages(db, conversation_id, fallback_raw=None):
    try:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_messages'").fetchone()
        if exists:
            rows = db.execute("SELECT message_json FROM chat_messages WHERE conversation_id=? ORDER BY seq, created_at", (conversation_id,)).fetchall()
            out = []
            for (raw,) in rows:
                try:
                    out.append(json.loads(raw))
                except (TypeError, json.JSONDecodeError):
                    continue
            if out:
                return out
    except Exception:
        pass
    try:
        return json.loads(fallback_raw or "[]")
    except (TypeError, json.JSONDecodeError):
        return []


def list_conversations(db, *, since=0, until=None, page=1, page_size=25, status="all"):
    until = until or time.time()
    page = max(1, int(page)); page_size = 25
    rows = db.execute("""SELECT c.id,c.created_at,c.customer_id,s.messages
                        FROM chat_conversations c LEFT JOIN sessions s ON s.id=c.session_id
                        WHERE c.workspace=? AND c.created_at>=? AND c.created_at<?
                        ORDER BY c.created_at,c.id""",
                      ("org:melketabriz", since, until)).fetchall()
    items = []
    for row in rows:
        messages = _conversation_messages(db, row[0], row[3])
        state = _state(db, row[0], messages, row[2])
        if status != "all" and not state.get(status, False):
            continue
        items.append({"conversation_id": _anon(row[0]), "started_at": row[1],
                      "message_count": len(messages), "status": state})
    start = (page - 1) * page_size
    return {"items": items[start:start + page_size], "total": len(items), "page": page,
            "page_size": page_size, "has_more": start + page_size < len(items)}


def conversation_detail(db, conversation_id):
    rows = db.execute("""SELECT c.id,c.created_at,c.customer_id,s.messages
                        FROM chat_conversations c LEFT JOIN sessions s ON s.id=c.session_id
                        WHERE c.workspace=?""", ("org:melketabriz",)).fetchall()
    row = next((r for r in rows if _anon(r[0]) == conversation_id or r[0] == conversation_id), None)
    if not row:
        return None
    messages = _conversation_messages(db, row[0], row[3])
    private = _private_values(db, row[2])
    case = db.execute("SELECT requirements FROM chat_central_cases WHERE conversation_id=?", (row[0],)).fetchone()
    suggested = [r[0] for r in db.execute("SELECT property_code FROM chat_central_suggestions WHERE conversation_id=? ORDER BY created_at", (row[0],))]
    liked = [r[0] for r in db.execute("SELECT property_code FROM chat_property_likes WHERE workspace=? AND conversation_id=? ORDER BY liked_at", ("org:melketabriz", row[0]))]
    return {"conversation_id": _anon(row[0]), "owner_lookup_id": row[0], "started_at": row[1],
            "messages": [{"role": m.get("role"), "content": _redact(m.get("content"), private)} for m in messages if isinstance(m, dict)],
            "requirements": json.loads(case[0]) if case and case[0] else None,
            "suggested_codes": suggested, "liked_codes": liked,
            "status": _state(db, row[0], messages, row[2])}


def demand_without_files(db):
    rows = db.execute("""SELECT DISTINCT c.customer_id, cc.requirements
                        FROM chat_conversations c JOIN chat_central_cases cc ON cc.conversation_id=c.id
                        WHERE c.workspace=? AND NOT EXISTS
                        (SELECT 1 FROM chat_central_suggestions s WHERE s.conversation_id=c.id)
                        AND NOT EXISTS
                        (SELECT 1 FROM chat_activities a WHERE a.workspace=c.workspace
                         AND a.customer_id=c.customer_id AND a.action IN ('search_failed','search_error'))""",
                      ("org:melketabriz",)).fetchall()
    aggregate = {}
    customers = set()
    for customer, raw in rows:
        try: needs = json.loads(raw or "{}")
        except (TypeError, json.JSONDecodeError): continue
        customers.add(customer)
        for key in ("area_ids", "property_type", "budget_min", "budget_max", "rooms_min", "rooms_max", "exclude_floors"):
            value = needs.get(key)
            if isinstance(value, list):
                for item in value: aggregate.setdefault(key, {}).setdefault(str(item), set()).add(customer)
            elif value is not None:
                aggregate.setdefault(key, {}).setdefault(str(value), set()).add(customer)
    return {"unique_customers": len(customers), "dimensions": {
        key: {item: len(ids) for item, ids in values.items()} for key, values in aggregate.items()},
        "excluded_tool_errors": True}
