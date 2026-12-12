"""Durable delivery claims and the existing official Bale Bot API transport."""
from contextlib import closing
import hashlib
import json
import os
import sqlite3

import httpx


class Rejected(Exception):
    """Bale explicitly refused the operation without sending a message."""


def bale_call(token, method, *, payload=None, files=None):
    # Never propagate request exceptions: URLs include the bot credential.
    try:
        kwargs = {"data": payload, "files": files} if files else {"json": payload}
        response = httpx.post(f"https://tapi.bale.ai/bot{token}/{method}", timeout=25, **kwargs)
        body = response.json()
        if response.status_code < 500 and body.get("ok") is False:
            raise Rejected()
        if response.is_success and body.get("ok") is True:
            return body["result"]
    except Rejected:
        raise
    except Exception:
        pass
    raise RuntimeError("Bale result not confirmed")


class Ledger:
    def __init__(self, path):
        self.path = path
        with closing(self.connect()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS reports (id TEXT PRIMARY KEY, body TEXT NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS deliveries (
                item TEXT NOT NULL, channel TEXT NOT NULL, part TEXT NOT NULL,
                fingerprint TEXT NOT NULL, status TEXT NOT NULL, receipt TEXT,
                PRIMARY KEY (item, channel, part))""")

    def connect(self):
        return sqlite3.connect(self.path, timeout=15)

    def save_report(self, report):
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO reports VALUES (?, ?)", (report["report_id"], json.dumps(report)))

    def report(self, report_id):
        with closing(self.connect()) as db:
            row = db.execute("SELECT body FROM reports WHERE id=?", (report_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def deliver(self, item, channel, part, material, send):
        fingerprint = hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()
        key = (item, channel, part)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT fingerprint, status FROM deliveries "
                             "WHERE item=? AND channel=? AND part=?", key).fetchone()
            if row:
                if row[1] == "sent":
                    return "already_sent"
                if row[1] in {"sending", "unknown"}:
                    return "reconciliation_required"
                if row[0] != fingerprint:
                    return "payload_changed"
                db.execute("UPDATE deliveries SET status='sending' WHERE item=? AND channel=? AND part=?", key)
            else:
                db.execute("INSERT INTO deliveries VALUES (?, ?, ?, ?, 'sending', NULL)", (*key, fingerprint))
        receipt = None
        try:
            receipt = send()
            status = "sent"
        except Rejected:
            status = "failed"
        except Exception:
            status = "unknown"
        with closing(self.connect()) as db, db:
            db.execute("UPDATE deliveries SET status=?, receipt=? WHERE item=? AND channel=? AND part=?",
                       (status, json.dumps(receipt) if receipt is not None else None, *key))
        return status

    def reconcile(self, item, channel, part, *, receipt=None, confirmed_not_sent=False):
        """Operator-only: use provider evidence after the original worker has stopped."""
        if bool(receipt) == confirmed_not_sent:
            raise ValueError("provide exactly one confirmed outcome")
        with closing(self.connect()) as db, db:
            result = db.execute("UPDATE deliveries SET status=?, receipt=? "
                                "WHERE item=? AND channel=? AND part=? AND status IN ('sending','unknown')",
                                ("sent" if receipt else "failed", json.dumps(receipt), item, channel, part))
            return result.rowcount == 1


def server_ledger():
    path = os.getenv("ADVISOR24_PROPERTY_DELIVERY_DB", "").strip()
    if not path:
        raise ValueError("durable delivery storage not configured")
    return Ledger(path)


def message_ids(result, count):
    messages = result if isinstance(result, list) else [result]
    if len(messages) != count or any(type(message.get("message_id")) is not int for message in messages):
        raise RuntimeError("missing delivery receipt")
    return [message["message_id"] for message in messages]
