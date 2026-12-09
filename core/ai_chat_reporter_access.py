"""Scoped access records for the dedicated AI Chat reporter.

This module is deliberately separate from the legacy reporter and from the
organization hierarchy.  It is safe to exercise against a temporary SQLite
database before an additive migration is approved.
"""
from __future__ import annotations

import sqlite3
import time
from uuid import uuid4


def install_test_schema(db: sqlite3.Connection) -> None:
    db.executescript("""
    CREATE TABLE IF NOT EXISTS ai_reporter_admin_grants (
        id TEXT PRIMARY KEY,
        organization_id TEXT NOT NULL,
        reporter_bot_id TEXT NOT NULL,
        owner_id INTEGER NOT NULL,
        bale_user_id TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('active','revoked','expired')),
        granted_by INTEGER NOT NULL,
        created_at REAL NOT NULL,
        expires_at REAL,
        revoked_at REAL,
        UNIQUE(organization_id, reporter_bot_id, bale_user_id)
    );
    CREATE TABLE IF NOT EXISTS ai_reporter_advisor_directory (
        id TEXT PRIMARY KEY,
        organization_id TEXT NOT NULL,
        display_name TEXT NOT NULL,
        tenant_id INTEGER,
        connection_status TEXT NOT NULL CHECK(connection_status IN ('pending_connection','verified','revoked')),
        created_by INTEGER NOT NULL,
        created_at REAL NOT NULL,
        UNIQUE(organization_id, display_name)
    );
    CREATE TABLE IF NOT EXISTS ai_reporter_visit_reports (
        visit_id TEXT NOT NULL,
        organization_id TEXT NOT NULL,
        reporter_bot_id TEXT NOT NULL,
        recipient_bale_user_id TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('pending','updated','not_sent')),
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        PRIMARY KEY(visit_id, recipient_bale_user_id)
    );
    CREATE TABLE IF NOT EXISTS ai_reporter_visit_delivery_status (
        visit_id TEXT PRIMARY KEY,
        organization_id TEXT NOT NULL,
        reporter_bot_id TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('pending','sent','not_sent')),
        reason TEXT NOT NULL,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    );
    CREATE TABLE IF NOT EXISTS ai_reporter_visit_assignments (
        visit_id TEXT PRIMARY KEY,
        organization_id TEXT NOT NULL,
        advisor_id TEXT NOT NULL,
        assigned_by_bale_user_id TEXT NOT NULL,
        assigned_at REAL NOT NULL
    );
    """)


def grant_second_admin(db, *, organization_id: str, reporter_bot_id: str,
                       owner_id: int, bale_user_id: str, granted_by: int,
                       expires_at: float | None = None) -> str:
    if owner_id == granted_by or not bale_user_id.strip():
        raise ValueError("a distinct verified second admin is required")
    row_id = uuid4().hex
    db.execute("""
        INSERT INTO ai_reporter_admin_grants
        (id,organization_id,reporter_bot_id,owner_id,bale_user_id,status,granted_by,created_at,expires_at)
        VALUES (?,?,?,?,?,'active',?,?,?)
        ON CONFLICT(organization_id,reporter_bot_id,bale_user_id) DO UPDATE SET
          status='active', granted_by=excluded.granted_by, expires_at=excluded.expires_at,
          revoked_at=NULL
    """, (row_id, organization_id, reporter_bot_id, owner_id, bale_user_id.strip(),
           granted_by, time.time(), expires_at))
    return row_id


def revoke_admin(db, grant_id: str, revoked_by: int) -> None:
    db.execute("UPDATE ai_reporter_admin_grants SET status='revoked',revoked_at=? WHERE id=? AND granted_by=?",
               (time.time(), grant_id, revoked_by))


def can_receive_report(db, *, organization_id: str, reporter_bot_id: str,
                       bale_user_id: str, now: float | None = None) -> bool:
    now = time.time() if now is None else now
    row = db.execute("""
        SELECT status,expires_at FROM ai_reporter_admin_grants
        WHERE organization_id=? AND reporter_bot_id=? AND bale_user_id=?
    """, (organization_id, reporter_bot_id, bale_user_id)).fetchone()
    return bool(row and row[0] == "active" and (row[1] is None or row[1] > now))


def add_pending_advisor(db, *, organization_id: str, display_name: str, created_by: int) -> str:
    name = " ".join(display_name.split()).strip()
    if not name:
        raise ValueError("advisor name is required")
    row_id = uuid4().hex
    try:
        db.execute("""
            INSERT INTO ai_reporter_advisor_directory
            (id,organization_id,display_name,connection_status,created_by,created_at)
            VALUES (?,?,?,'pending_connection',?,?)
        """, (row_id, organization_id, name, created_by, time.time()))
    except sqlite3.IntegrityError:
        raise ValueError("advisor name already exists") from None
    return row_id


def list_advisors(db, organization_id: str) -> list[dict]:
    return [dict(row) for row in db.execute(
        "SELECT id,display_name,tenant_id,connection_status FROM ai_reporter_advisor_directory "
        "WHERE organization_id=? ORDER BY display_name", (organization_id,)
    ).fetchall()]


def add_visit_reports(db, *, visit_id: str, organization_id: str, reporter_bot_id: str,
                      admin_bale_user_ids: list[str], payload_json: str) -> int:
    """Create exactly one private report row per authorized admin."""
    now = time.time()
    added = 0
    valid_destinations = []
    for user_id in dict.fromkeys(admin_bale_user_ids):
        if can_receive_report(db, organization_id=organization_id,
                              reporter_bot_id=reporter_bot_id, bale_user_id=user_id):
            valid_destinations.append(user_id)
            added += db.execute("""
                INSERT OR IGNORE INTO ai_reporter_visit_reports
                (visit_id,organization_id,reporter_bot_id,recipient_bale_user_id,payload_json,status,created_at,updated_at)
                VALUES (?,?,?,?,?,'pending',?,?)
            """, (visit_id, organization_id, reporter_bot_id, user_id, payload_json, now, now)).rowcount
    reason = "ready" if valid_destinations else "dedicated_reporter_or_verified_private_admin_missing"
    db.execute("""
        INSERT INTO ai_reporter_visit_delivery_status
        (visit_id,organization_id,reporter_bot_id,status,reason,created_at,updated_at)
        VALUES (?,?,?, ?,?,?,?)
        ON CONFLICT(visit_id) DO UPDATE SET status=excluded.status, reason=excluded.reason,
          updated_at=excluded.updated_at
    """, (visit_id, organization_id, reporter_bot_id,
           "pending" if valid_destinations else "not_sent", reason, now, now))
    return added


def assign_advisor_once(db, *, visit_id: str, organization_id: str,
                        advisor_id: str, assigned_by_bale_user_id: str) -> dict:
    """First valid confirmation wins; all later confirmations are rejected."""
    advisor = db.execute("""
        SELECT id,connection_status FROM ai_reporter_advisor_directory
        WHERE id=? AND organization_id=?
    """, (advisor_id, organization_id)).fetchone()
    if not advisor:
        raise ValueError("advisor is outside organization")
    if advisor[1] != "verified":
        raise ValueError("advisor identity is not verified")
    now = time.time()
    try:
        db.execute("""
            INSERT INTO ai_reporter_visit_assignments
            (visit_id,organization_id,advisor_id,assigned_by_bale_user_id,assigned_at)
            VALUES (?,?,?,?,?)
        """, (visit_id, organization_id, advisor_id, assigned_by_bale_user_id, now))
    except sqlite3.IntegrityError:
        raise ValueError("visit already assigned") from None
    db.execute("UPDATE ai_reporter_visit_reports SET status='updated',updated_at=? WHERE visit_id=?",
               (now, visit_id))
    return {"visit_id": visit_id, "advisor_id": advisor_id, "status": "assigned", "assigned_at": now}


def connect_advisor(db, *, advisor_id: str, tenant_id: int, bale_user_id: str) -> None:
    changed = db.execute("""
        UPDATE ai_reporter_advisor_directory SET tenant_id=?,connection_status='verified'
        WHERE id=? AND connection_status='pending_connection'
    """, (tenant_id, advisor_id)).rowcount
    if changed != 1 or not bale_user_id.strip():
        raise ValueError("advisor connection could not be verified")


def can_deliver_to_assigned_advisor(db, *, visit_id: str, organization_id: str) -> bool:
    row = db.execute("""
        SELECT a.advisor_id,d.connection_status FROM ai_reporter_visit_assignments a
        JOIN ai_reporter_advisor_directory d ON d.id=a.advisor_id
        WHERE a.visit_id=? AND a.organization_id=?
    """, (visit_id, organization_id)).fetchone()
    return bool(row and row[1] == "verified")


def admin_owner_id(db, *, organization_id: str, reporter_bot_id: str, bale_user_id: str) -> int | None:
    row = db.execute("SELECT owner_id FROM ai_reporter_admin_grants WHERE organization_id=? AND reporter_bot_id=? AND bale_user_id=? AND status='active'",
                     (organization_id, reporter_bot_id, bale_user_id)).fetchone()
    return row[0] if row else None


def advisor_tenant_id(db, *, advisor_id: str, organization_id: str) -> int | None:
    row = db.execute("SELECT tenant_id FROM ai_reporter_advisor_directory WHERE id=? AND organization_id=? AND connection_status='verified'",
                     (advisor_id, organization_id)).fetchone()
    return row[0] if row else None


def simulate_advisor_delivery(db, *, visit_id: str, organization_id: str) -> dict:
    """Return a deduplicated simulated delivery; never contacts Bale."""
    row = db.execute("""
        SELECT a.advisor_id,d.tenant_id,d.connection_status
        FROM ai_reporter_visit_assignments a JOIN ai_reporter_advisor_directory d ON d.id=a.advisor_id
        WHERE a.visit_id=? AND a.organization_id=?
    """, (visit_id, organization_id)).fetchone()
    if not row or row[2] != "verified":
        return {"status": "not_sent", "reason": "advisor_identity_unverified"}
    return {"status": "simulated_sent", "advisor_id": row[0], "tenant_id": row[1],
            "idempotency_key": f"ai-chat-visit:{visit_id}:{row[0]}"}


def simulated_assignment_buttons(db, *, visit_id: str, organization_id: str) -> list[dict]:
    """Build the same callback contract used by the reporter message."""
    return [{"text": row["display_name"],
             "callback_data": f"ai_visit:{visit_id}:advisor:{row['id']}"}
            for row in list_advisors(db, organization_id)]


def simulated_update_admin_messages(db, *, visit_id: str, advisor_name: str) -> int:
    """Mark both private report copies updated after the first assignment."""
    return db.execute("UPDATE ai_reporter_visit_reports SET status='updated',updated_at=? WHERE visit_id=?",
                      (time.time(), visit_id)).rowcount


async def handle_simulated_callback(db, *, callback_data: str, sender_bale_user_id: str,
                                    messenger, organization_id: str = "melketabriz",
                                    assigner=None, delivery_checker=None) -> dict:
    """Test-only callback entry used by ``reporter_handler.handle_update``."""
    prefix = f"ai_visit:"
    parts = callback_data.split(":")
    if len(parts) not in (3, 4) or parts[0] != "ai_visit":
        return {"status": "ignored"}
    visit_id, action = parts[1], parts[2]
    if action == "choose":
        buttons = simulated_assignment_buttons(db, visit_id=visit_id, organization_id=organization_id)
        await messenger.send_private(sender_bale_user_id, {"kind": "advisor_list", "buttons": buttons})
        return {"status": "choices_sent", "buttons": buttons}
    if action != "advisor" or not can_receive_report(db, organization_id=organization_id,
                                                       reporter_bot_id="reportertestbot",
                                                       bale_user_id=sender_bale_user_id):
        return {"status": "rejected", "reason": "admin_not_authorized"}
    advisor_id = parts[3]
    advisor = db.execute("SELECT display_name FROM ai_reporter_advisor_directory WHERE id=?", (advisor_id,)).fetchone()
    if assigner is None:
        result = assign_advisor_once(db, visit_id=visit_id, organization_id=organization_id,
                                     advisor_id=advisor_id, assigned_by_bale_user_id=sender_bale_user_id)
        delivery = simulate_advisor_delivery(db, visit_id=visit_id, organization_id=organization_id)
    else:
        owner_id = admin_owner_id(db, organization_id=organization_id,
                                  reporter_bot_id="reportertestbot", bale_user_id=sender_bale_user_id)
        tenant_id = advisor_tenant_id(db, advisor_id=advisor_id, organization_id=organization_id)
        result = assigner(visit_id, owner_id, tenant_id)
        delivery = delivery_checker(visit_id, organization_id, tenant_id) if delivery_checker else {"status": "not_sent"}
    simulated_update_admin_messages(db, visit_id=visit_id, advisor_name=advisor[0])
    report_count = db.execute("SELECT count(*) FROM ai_reporter_visit_reports WHERE visit_id=?", (visit_id,)).fetchone()[0]
    for _ in range(report_count):
        await messenger.edit_private_reports(visit_id, f"تخصیص داده شد به {advisor[0]} | هنوز به مشاور ارسال نشده")
    return {"status": "assigned", "assignment": result, "delivery": delivery}
