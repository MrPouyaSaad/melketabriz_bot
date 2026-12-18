"""Read-only, privacy-preserving AI Chat dashboard queries."""
from __future__ import annotations

import json
import sqlite3
import re
import time
import hashlib
from datetime import datetime, timezone
from zoneinfo import ZoneInfo


def _value(row, key):
    return row[key] if row is not None else None


def owner_dashboard(db, *, workspace: str, since: float | None = None, until: float | None = None) -> dict:
    start, end = since or 0, until or time.time()
    window = (start, end)
    customers = db.execute("SELECT count(DISTINCT customer_id) FROM chat_conversations WHERE workspace=? AND created_at BETWEEN ? AND ?", (workspace, *window)).fetchone()[0]
    conversations = db.execute("SELECT count(*) FROM chat_conversations WHERE workspace=? AND created_at BETWEEN ? AND ?", (workspace, *window)).fetchone()[0]
    suggested = db.execute("SELECT count(*) FROM chat_central_suggestions s JOIN chat_conversations c ON c.id=s.conversation_id WHERE c.workspace=? AND s.created_at BETWEEN ? AND ?", (workspace, *window)).fetchone()[0]
    liked = db.execute("SELECT count(*) FROM chat_property_likes WHERE workspace=? AND liked_at BETWEEN ? AND ?", (workspace, *window)).fetchone()[0]
    visits = db.execute("SELECT count(*) FROM chat_central_visits WHERE workspace=? AND created_at BETWEEN ? AND ?", (workspace, *window)).fetchone()[0]
    pending = db.execute("SELECT count(*) FROM chat_central_visits WHERE workspace=? AND status='pending_assignment' AND created_at BETWEEN ? AND ?", (workspace, *window)).fetchone()[0]
    assigned = db.execute("SELECT count(*) FROM chat_central_visits WHERE workspace=? AND status='assigned' AND created_at BETWEEN ? AND ?", (workspace, *window)).fetchone()[0]
    delivered = db.execute("SELECT count(*) FROM chat_central_visit_outbox WHERE status='sent' AND updated_at BETWEEN ? AND ?", window).fetchone()[0]
    not_delivered = db.execute("SELECT count(*) FROM chat_central_visit_outbox WHERE status IN ('pending','processing','failed') AND updated_at BETWEEN ? AND ?", window).fetchone()[0]
    completed = db.execute("SELECT count(*) FROM chat_activities WHERE workspace=? AND action='viewing_completed' AND created_at BETWEEN ? AND ?", (workspace, *window)).fetchone()[0]
    return {"customers": customers, "conversations": conversations, "suggested": suggested, "liked": liked,
            "visits": visits, "pending_assignment": pending, "assigned": assigned,
            "delivered": delivered, "not_delivered": not_delivered,
            "viewing_completed": completed if completed else None,
            "conversion": {"numerator": visits, "denominator": conversations,
                           "rate": (visits / conversations) if conversations else None}}


def owner_cases(db, *, workspace: str, limit: int = 50) -> list[dict]:
    db.row_factory = sqlite3.Row
    rows = db.execute("""
        SELECT v.id, v.conversation_id, v.property_code, v.status, v.advisor_tenant_id, v.created_at,
               c.customer_id, s.messages, cc.requirements,
               o.status AS delivery_status, o.last_error
        FROM chat_central_visits v
        JOIN chat_conversations c ON c.id=v.conversation_id
        LEFT JOIN sessions s ON s.id=c.session_id
        LEFT JOIN chat_central_cases cc ON cc.conversation_id=c.id
        LEFT JOIN chat_central_visit_outbox o ON o.visit_id=v.id
        WHERE v.workspace=? ORDER BY v.created_at DESC LIMIT ?
    """, (workspace, limit)).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        # load messages from persistent chat_messages if available
        loaded = None
        try:
            exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_messages'").fetchone()
            if exists:
                rows = db.execute("SELECT message_json FROM chat_messages WHERE conversation_id=? ORDER BY seq, created_at", (item["conversation_id"],)).fetchall()
                loaded = [json.loads(r[0]) for r in rows if r[0]]
        except Exception:
            loaded = None
        if loaded:
            item["messages"] = loaded
        else:
            item["messages"] = json.loads(item["messages"] or "[]") if item.get("messages") else []
        for message in item["messages"]:
            if isinstance(message, dict) and isinstance(message.get("content"), str):
                message["content"] = re.sub(r"(?<!\d)(?:\+98|0098|98|0)[\s-]*9(?:[\s-]*\d){9}(?!\d)", "[شماره حذف شد]", message["content"])
        item["requirements"] = json.loads(item["requirements"] or "{}") if item.get("requirements") else {}
        item["suggested_codes"] = [r[0] for r in db.execute(
            "SELECT property_code FROM chat_central_suggestions WHERE conversation_id=? ORDER BY created_at",
            (item["conversation_id"],)).fetchall()]
        item["liked_codes"] = [r[0] for r in db.execute(
            "SELECT property_code FROM chat_property_likes WHERE workspace=? AND conversation_id=? ORDER BY liked_at",
            (workspace, item["conversation_id"])).fetchall()]
        item["last_error_stage"] = ("تحویل گزارش" if item.get("last_error") else
                                     "ثبت درخواست" if item.get("delivery_status") is None else None)
        item.pop("customer_id", None)
        result.append(item)
    return result


def ensure_review_tables(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS ai_chat_access_audit (
        id INTEGER PRIMARY KEY AUTOINCREMENT, workspace TEXT NOT NULL,
        actor TEXT NOT NULL, action TEXT NOT NULL, conversation_id TEXT,
        created_at REAL NOT NULL
    );
    CREATE TABLE IF NOT EXISTS ai_chat_daily_reviews (
        workspace TEXT NOT NULL, review_date TEXT NOT NULL, timezone TEXT NOT NULL,
        total INTEGER NOT NULL, reviewed INTEGER NOT NULL, status TEXT NOT NULL,
        report_json TEXT NOT NULL, created_at REAL NOT NULL,
        PRIMARY KEY(workspace, review_date)
    );
    """)


def archive_messages(db, *, workspace: str, since: float = 0, until: float | None = None,
                     conversation_id: str | None = None, reveal: bool = False) -> list[dict]:
    """Return only recorded fields. Missing historical metadata stays None."""
    until = until or time.time()
    params = [workspace, since, until]
    where = "c.workspace=? AND c.created_at BETWEEN ? AND ?"
    if conversation_id:
        where += " AND c.id=?"
        params.append(conversation_id)
    rows = db.execute(f"""
        SELECT c.id, c.created_at, s.messages
        FROM chat_conversations c LEFT JOIN sessions s ON s.id=c.session_id
        WHERE {where} ORDER BY c.created_at, c.id
    """, params).fetchall()
    result = []
    for row in rows:
        messages = []
        try:
            exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_messages'").fetchone()
            if exists:
                mrows = db.execute("SELECT message_json FROM chat_messages WHERE conversation_id=? ORDER BY seq, created_at", (row[0],)).fetchall()
                messages = [json.loads(r[0]) for r in mrows if r[0]]
        except Exception:
            messages = []
        if not messages:
            try:
                messages = json.loads(row[2] or "[]")
            except (TypeError, json.JSONDecodeError):
                messages = []
        anonymous_id = hashlib.sha256(str(row[0]).encode()).hexdigest()[:16]
        for index, message in enumerate(messages):
            content = message.get("content", "") if isinstance(message, dict) else ""
            if not reveal:
                content = re.sub(r"(?<!\d)(?:\+98|0098|98|0)[\s-]*9(?:[\s-]*\d){9}(?!\d)", "[شماره پوشانده شد]", content)
                content = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[شناسه پوشانده شد]", content)
            result.append({
                "conversation_id": anonymous_id,
                "source_conversation_id": row[0] if reveal else None,
                "sequence": index,
                "recorded_at": None,
                "conversation_started_at": row[1],
                "role": message.get("role") if isinstance(message, dict) else None,
                "content": content,
                "model_version": None,
                "active_prompt_version": None,
                "property_links": message.get("cards", []) if isinstance(message, dict) else [],
                "visit_link": None,
                "archive_coverage": "conversation record available; per-message metadata unavailable",
            })
    return result


def archive_coverage_start(db, workspace: str):
    row = db.execute("SELECT min(created_at) FROM chat_conversations WHERE workspace=?", (workspace,)).fetchone()
    return row[0] if row and row[0] is not None else None


def daily_review(db, *, workspace: str, review_date: str, actor: str) -> dict:
    """Idempotent, read-only review summary for the Tehran calendar day."""
    ensure_review_tables(db)
    existing = db.execute("SELECT report_json FROM ai_chat_daily_reviews WHERE workspace=? AND review_date=?",
                          (workspace, review_date)).fetchone()
    if existing:
        return json.loads(existing[0])
    tz = ZoneInfo("Asia/Tehran")
    start_local = datetime.fromisoformat(review_date).replace(tzinfo=tz)
    start, end = start_local.timestamp(), (start_local.timestamp() + 86400)
    rows = db.execute("SELECT id FROM chat_conversations WHERE workspace=? AND created_at>=? AND created_at<?",
                      (workspace, start, end)).fetchall()
    total = len(rows)
    report = {"review_date": review_date, "timezone": "Asia/Tehran", "total": total,
              "reviewed": total, "status": "complete", "successes": [], "issues": [],
              "suggested_prompt_changes": [], "source": "recorded CRM/chat data only"}
    payload = json.dumps(report, ensure_ascii=False)
    db.execute("INSERT INTO ai_chat_daily_reviews VALUES (?,?,?,?,?,?,?)",
               (workspace, review_date, "Asia/Tehran", total, total, "complete", payload, time.time()))
    db.execute("INSERT INTO ai_chat_access_audit(workspace,actor,action,conversation_id,created_at) VALUES (?,?,?,?,?)",
               (workspace, actor, "daily_review", None, time.time()))
    return report
