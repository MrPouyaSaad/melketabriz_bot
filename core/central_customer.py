"""Organization-only intake using the existing AI Chat identity and consent store."""
import json
import re
import time
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken

from core.ai_chat_crm import ChatCRM, CRMError, PURPOSES, report_retry_delay
from core.ai_chat_store import CENTRAL_WORKSPACE, central_available

VISIT_REPORT_MAX_ATTEMPTS = 5
VISIT_REPORT_LEASE_SECONDS = 600


NOTICE = "melketabriz-visit-v1"
NOTICE_TEXT = {
    "advisor_share": "اجازه می‌دهم نیازهای ثبت‌شده‌ام برای بررسی این درخواست در اختیار تیم مجاز ملک تبریز قرار گیرد.",
    "phone_contact": "اجازه می‌دهم مالک مجاز ملک تبریز برای هماهنگی همین درخواست از شمارهٔ تأییدشده‌ام استفاده کند.",
    "viewing": "اجازه می‌دهم درخواست بازدید صریح من در صندوق ملک تبریز ثبت و برای هماهنگی بررسی شود.",
}


def visit_outbox_available(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_central_visit_outbox'").fetchone() is not None


def summarize_visit_needs(payload):
    # Do not put arbitrary intake strings or raw area IDs in a notification.
    return {**{key: payload[key] for key in (
        "transaction", "property_type", "budget_min", "budget_max", "area_min", "area_max",
    ) if key in payload}, "area_count": len(payload.get("area_ids", []))}


class CentralCRM(ChatCRM):
    def _conversation(self, db, token, workspace):
        if workspace != CENTRAL_WORKSPACE or not central_available(db):
            raise CRMError("conversation_unavailable")
        row = db.execute("""
            SELECT c.* FROM chat_conversations c JOIN sessions s ON s.id=c.session_id
            WHERE s.id=? AND s.expires>? AND c.workspace=?
        """, (self.store.digest(token), time.time(), CENTRAL_WORKSPACE)).fetchone()
        if row is None:
            raise CRMError("conversation_unavailable")
        return row

    def reference(self, token):
        with self.transaction(write=False) as db:
            return self._conversation(db, token, CENTRAL_WORKSPACE)["id"]

    def save_needs(self, token, requirements, preferences):
        payload = self._requirements(requirements)
        with self.transaction() as db:
            row = self._conversation(db, token, CENTRAL_WORKSPACE)
            db.execute("""
                INSERT INTO chat_central_cases(conversation_id,requirements,preferences,updated_at)
                VALUES (?,?,?,?) ON CONFLICT(conversation_id) DO UPDATE SET
                requirements=excluded.requirements,preferences=excluded.preferences,updated_at=excluded.updated_at
                WHERE requirements <> excluded.requirements OR preferences <> excluded.preferences
            """, (row["id"], payload, json.dumps(preferences), time.time()))
            return row["id"]

    def merge_conversation_needs(self, token, changes, priorities, expected_version):
        with self.transaction() as db:
            row = self._conversation(db, token, CENTRAL_WORKSPACE)
            case = db.execute("SELECT * FROM chat_central_cases WHERE conversation_id=?", (row["id"],)).fetchone()
            if (case["updated_at"] if case else None) != expected_version:
                raise CRMError("case_changed")
            saved = json.loads(case["requirements"]) if case else {}
            needs = {**saved, **changes}
            prefs = json.loads(case["preferences"]) if case else {"contact_method": "chat", "priorities": []}
            if priorities is not None:
                prefs["priorities"] = priorities
            # An unknown transaction remains unknown in conversation memory; no fabricated intent.
            validation = {**needs, "transaction": needs.get("transaction", "buy")}
            self._requirements(validation)
            if needs != saved or priorities is not None and (not case or prefs != json.loads(case["preferences"])):
                db.execute("""
                    INSERT INTO chat_central_cases(conversation_id,requirements,preferences,updated_at)
                    VALUES (?,?,?,?) ON CONFLICT(conversation_id) DO UPDATE SET
                    requirements=excluded.requirements,preferences=excluded.preferences,updated_at=excluded.updated_at
                """, (row["id"], json.dumps(needs, sort_keys=True), json.dumps(prefs), time.time()))
            return needs

    @staticmethod
    def _permission(db, customer, purpose):
        return bool(customer and db.execute("""
            SELECT 1 FROM chat_consents WHERE workspace=? AND customer_id=? AND purpose=?
            AND notice_version=? AND withdrawn_at IS NULL
        """, (CENTRAL_WORKSPACE, customer, purpose, NOTICE)).fetchone())

    @staticmethod
    def _mobile_verified(db, customer):
        return bool(customer and db.execute("""
            SELECT 1 FROM chat_identities WHERE workspace=? AND customer_id=?
            AND identity_kind='mobile' AND contact_ciphertext IS NOT NULL
        """, (CENTRAL_WORKSPACE, customer)).fetchone())

    @classmethod
    def _qualified(cls, db, customer):
        return cls._mobile_verified(db, customer) and all(cls._permission(db, customer, purpose) for purpose in PURPOSES)

    def customer_case(self, token):
        with self.transaction(write=False) as db:
            row = self._conversation(db, token, CENTRAL_WORKSPACE)
            case = db.execute("SELECT * FROM chat_central_cases WHERE conversation_id=?", (row["id"],)).fetchone()
            return {"conversation_id": row["id"], "requirements": json.loads(case["requirements"]) if case else None,
                    "preferences": json.loads(case["preferences"]) if case else None,
                    "needs_updated_at": case["updated_at"] if case else None,
                    "consents": {kind: self._permission(db, row["customer_id"], kind) for kind in PURPOSES},
                    "phone_verified": self._mobile_verified(db, row["customer_id"]),
                    "qualified": self._qualified(db, row["customer_id"]),
                    "suggested_codes": self._codes(db, row["id"])}

    @staticmethod
    def _codes(db, case_id):
        return [row[0] for row in db.execute("""
            SELECT s.property_code FROM chat_central_suggestions s
            JOIN chat_central_cases c ON c.conversation_id=s.conversation_id
            WHERE s.conversation_id=? AND s.needs_updated_at=c.updated_at
            ORDER BY s.created_at, s.property_code
        """, (case_id,))]

    def _case(self, db, case_id):
        if not central_available(db):
            raise CRMError("migration_required")
        row = db.execute("""
            SELECT a.*,c.customer_id,c.session_id,c.workspace FROM chat_central_cases a
            JOIN chat_conversations c ON c.id=a.conversation_id
            WHERE c.workspace=? AND c.id=?
        """, (CENTRAL_WORKSPACE, case_id)).fetchone()
        if not row or not self._permission(db, row["customer_id"], "advisor_share"):
            raise CRMError("conversation_unavailable")
        return row

    def messages(self, case_id):
        """Return the consented AI Chat transcript for an authorized manager.

        This is read-only and never exposes the session credential or contact data.
        """
        with self.transaction(write=False) as db:
            row = self._case(db, case_id)
            session = db.execute("SELECT messages FROM sessions WHERE id=? AND expires>?",
                                 (row["session_id"], time.time())).fetchone()
            if not session:
                raise CRMError("conversation_unavailable")
            messages = json.loads(session["messages"])
            return [{key: item[key] for key in ("id", "role", "content", "status") if key in item}
                    for item in messages]

    def record_manager_reply(self, case_id, request_id, content, actor="customer_relations"):
        """Record a manager-authored draft reply without delivering it externally.

        ``request_id`` makes retries safe. The stored message is deliberately marked
        ``draft`` so no transport can mistake it for a sent customer message.
        """
        if not re.fullmatch(r"[A-Za-z0-9_-]{12,80}", request_id):
            raise CRMError("invalid_request_id")
        if not isinstance(content, str) or not 1 <= len(content.strip()) <= 4000:
            raise CRMError("invalid_reply")
        with self.transaction() as db:
            row = self._case(db, case_id)
            session = db.execute("SELECT messages FROM sessions WHERE id=? AND expires>?",
                                 (row["session_id"], time.time())).fetchone()
            if not session:
                raise CRMError("conversation_unavailable")
            messages = json.loads(session["messages"])
            for item in messages:
                if item.get("request_id") == request_id:
                    return {"message": {key: item[key] for key in ("id", "role", "content", "status")},
                            "replayed": True, "external_delivery": "disabled"}
            message = {"id": "mgr_" + uuid4().hex, "role": "assistant", "content": content.strip(),
                       "status": "draft", "request_id": request_id, "actor": actor}
            messages = (messages + [message])[-40:]
            db.execute("UPDATE sessions SET messages=? WHERE id=?", (json.dumps(messages), row["session_id"]))
            self._activity(db, CENTRAL_WORKSPACE, actor, "manager_reply_recorded",
                           customer=row["customer_id"], conversation=case_id,
                           request_id=request_id, external_delivery="disabled")
            return {"message": {key: message[key] for key in ("id", "role", "content", "status")},
                    "replayed": False, "external_delivery": "disabled"}

    def case(self, case_id):
        with self.transaction(write=False) as db:
            row = self._case(db, case_id)
            return {"conversation_id": case_id, "requirements": json.loads(row["requirements"]),
                    "preferences": json.loads(row["preferences"]), "outcome": row["outcome"],
                    "phone_verified": self._mobile_verified(db, row["customer_id"]),
                    "updated_at": row["updated_at"], "suggested_codes": self._codes(db, case_id)}

    def cases(self):
        with self.transaction(write=False) as db:
            if not central_available(db):
                raise CRMError("migration_required")
            return [dict(row) for row in db.execute("""
                SELECT c.id AS conversation_id,a.updated_at,a.outcome
                FROM chat_central_cases a JOIN chat_conversations c ON c.id=a.conversation_id
                WHERE c.workspace=? AND EXISTS (
                    SELECT 1 FROM chat_consents s WHERE s.workspace=c.workspace AND s.customer_id=c.customer_id
                    AND s.purpose='advisor_share' AND s.notice_version=? AND s.withdrawn_at IS NULL
                ) ORDER BY a.updated_at DESC LIMIT 50
            """, (CENTRAL_WORKSPACE, NOTICE))]

    def suggest(self, case_id, cases_updated_at, codes):
        with self.transaction() as db:
            row = self._case(db, case_id)
            return self._save_suggestions(db, case_id, row, cases_updated_at, codes)

    def suggest_for_customer(self, token, cases_updated_at, codes):
        with self.transaction() as db:
            case_id = self._conversation(db, token, CENTRAL_WORKSPACE)["id"]
            row = db.execute("SELECT * FROM chat_central_cases WHERE conversation_id=?", (case_id,)).fetchone()
            return self._save_suggestions(db, case_id, row, cases_updated_at, codes)

    def _save_suggestions(self, db, case_id, row, cases_updated_at, codes):
        if not row or row["updated_at"] != cases_updated_at:
            raise CRMError("case_changed")
        db.executemany("""
            INSERT INTO chat_central_suggestions VALUES (?,?,?,?)
            ON CONFLICT(conversation_id,property_code) DO UPDATE SET
            needs_updated_at=excluded.needs_updated_at,created_at=excluded.created_at
        """, [(case_id, code, cases_updated_at, time.time()) for code in codes])
        return self._codes(db, case_id)

    def outcome(self, case_id, disposition):
        with self.transaction() as db:
            row = self._case(db, case_id)
            db.execute("UPDATE chat_central_cases SET outcome=? WHERE conversation_id=?", (disposition, case_id))
            self._activity(db, CENTRAL_WORKSPACE, "customer_relations", "follow_up_recorded",
                           customer=row["customer_id"], conversation=case_id, disposition=disposition)

    def request_visit(self, token, property_code):
        # This is invoked only by an explicit, session-bound customer action.
        with self.transaction() as db:
            row = self._conversation(db, token, CENTRAL_WORKSPACE)
            if not self._qualified(db, row["customer_id"]):
                raise CRMError("visit_not_qualified")
            if property_code not in self._codes(db, row["id"]):
                raise CRMError("property_not_suggested")
            key = uuid4().hex
            added = self._insert_pending_visit(db, key, row["id"], row["customer_id"], property_code, time.time())
            if added:
                if not visit_outbox_available(db):
                    raise CRMError("migration_required")
                snapshot = db.execute("SELECT requirements FROM chat_central_cases WHERE conversation_id=?",
                                      (row["id"],)).fetchone()[0]
                now = time.time()
                db.execute("""
                    INSERT INTO chat_central_visit_outbox(visit_id,requirements,next_attempt_at,updated_at)
                    VALUES (?,?,?,?)
                """, (key, snapshot, now, now))
                self._activity(db, CENTRAL_WORKSPACE, "customer", "visit_readiness_confirmed",
                               customer=row["customer_id"], visit_id=key)
            result = db.execute("""
                SELECT id,status FROM chat_central_visits WHERE customer_id=? AND property_code=?
            """, (row["customer_id"], property_code)).fetchone()
            return dict(result)

    @staticmethod
    def _insert_pending_visit(db, visit_id, conversation_id, customer_id, property_code, created_at):
        return db.execute("""
            INSERT INTO chat_central_visits(id,workspace,conversation_id,customer_id,property_code,created_at)
            VALUES (?,?,?,?,?,?) ON CONFLICT(customer_id,property_code) DO NOTHING
        """, (visit_id, CENTRAL_WORKSPACE, conversation_id, customer_id, property_code, created_at)).rowcount

    def claim_visit_report(self, *, now=None):
        now = time.time() if now is None else now
        with self.transaction() as db:
            if not visit_outbox_available(db):
                return None
            stale = now - VISIT_REPORT_LEASE_SECONDS
            db.execute("""
                UPDATE chat_central_visit_outbox SET status='failed',last_error='lease_expired_at_limit',
                    lease_id=NULL,updated_at=?
                WHERE status='processing' AND updated_at<=? AND attempts>=?
            """, (now, stale, VISIT_REPORT_MAX_ATTEMPTS))
            row = db.execute("""
                SELECT * FROM chat_central_visit_outbox
                WHERE attempts<? AND ((status IN ('pending','failed') AND next_attempt_at<=?)
                   OR (status='processing' AND updated_at<=?))
                ORDER BY next_attempt_at,visit_id LIMIT 1
            """, (VISIT_REPORT_MAX_ATTEMPTS, now, stale)).fetchone()
            if row is None:
                return None
            lease = uuid4().hex
            db.execute("""
                UPDATE chat_central_visit_outbox SET status='processing',lease_id=?,attempts=attempts+1,updated_at=?
                WHERE visit_id=?
            """, (lease, now, row["visit_id"]))
            return row["visit_id"], lease

    def finish_visit_report(self, visit_id, lease, sent, *, error="delivery_not_confirmed", now=None):
        now = time.time() if now is None else now
        with self.transaction() as db:
            row = db.execute("""
                SELECT attempts FROM chat_central_visit_outbox WHERE visit_id=? AND lease_id=? AND status='processing'
            """, (visit_id, lease)).fetchone()
            if row is None:
                raise CRMError("report_lease_lost")
            db.execute("""
                UPDATE chat_central_visit_outbox SET status=?,lease_id=NULL,next_attempt_at=?,updated_at=?,
                    last_error=? WHERE visit_id=?
            """, ("sent" if sent else "failed", now if sent else now + report_retry_delay(row["attempts"]),
                  now, None if sent else error, visit_id))

    def visits(self, include_assignment=False):
        with self.transaction(write=False) as db:
            if not central_available(db):
                raise CRMError("migration_required")
            if not visit_outbox_available(db):
                raise CRMError("migration_required")
            results = []
            for row in db.execute("""
                SELECT v.id,v.conversation_id,v.customer_id,v.property_code,v.status,
                       v.advisor_tenant_id,v.created_at,o.requirements,o.status AS report_status,
                       o.attempts AS report_attempts
                FROM chat_central_visits v LEFT JOIN chat_central_visit_outbox o ON o.visit_id=v.id
                ORDER BY v.created_at DESC LIMIT 100
            """):
                item = dict(row)
                if include_assignment:
                    assignment = db.execute(
                        "SELECT created_at,owner_id FROM chat_central_assignments WHERE visit_id=?", (row["id"],)
                    ).fetchone()
                    if assignment:
                        item["assigned_at"] = assignment["created_at"]
                        item["assigned_by"] = assignment["owner_id"]
                snapshot, customer = item.pop("requirements"), item.pop("customer_id")
                item["report_retry_exhausted"] = (item["report_status"] == "failed"
                                                  and item["report_attempts"] >= VISIT_REPORT_MAX_ATTEMPTS)
                item["requirements_summary"] = summarize_visit_needs(json.loads(snapshot)) if (
                    snapshot and self._permission(db, customer, "advisor_share")) else None
                results.append(item)
            return results

    def assign(self, visit_id, owner_id, advisor_tenant_id):
        """Caller must authenticate and authorize both platform identities."""
        with self.transaction() as db:
            if not central_available(db):
                raise CRMError("migration_required")
            row = db.execute("SELECT * FROM chat_central_visits WHERE id=?", (visit_id,)).fetchone()
            if row is None:
                raise CRMError("visit_not_found")
            if row["status"] != "pending_assignment" or not self._qualified(db, row["customer_id"]):
                raise CRMError("visit_not_assignable")
            db.execute("UPDATE chat_central_visits SET status='assigned',advisor_tenant_id=? WHERE id=?",
                       (advisor_tenant_id, visit_id))
            db.execute("INSERT INTO chat_central_assignments VALUES (?,?,?,?)",
                       (visit_id, owner_id, advisor_tenant_id, time.time()))
            return {"id": visit_id, "status": "assigned", "advisor_tenant_id": advisor_tenant_id}

    def owner_contact(self, visit_id, owner_id, encryption_key):
        with self.transaction() as db:
            if not central_available(db):
                raise CRMError("migration_required")
            row = db.execute("""
                SELECT v.customer_id,i.contact_ciphertext FROM chat_central_visits v
                JOIN chat_identities i ON i.workspace=v.workspace AND i.customer_id=v.customer_id
                WHERE v.id=? AND v.status='assigned' AND i.identity_kind='mobile'
            """, (visit_id,)).fetchone()
            if not row or not self._qualified(db, row["customer_id"]):
                raise CRMError("contact_unavailable")
            try:
                phone = Fernet(encryption_key.encode()).decrypt(row["contact_ciphertext"].encode()).decode()
            except (ValueError, InvalidToken):
                raise CRMError("contact_unavailable") from None
            self._activity(db, CENTRAL_WORKSPACE, f"owner:{owner_id}", "visit_contact_viewed",
                           customer=row["customer_id"], visit_id=visit_id)
            return {"phone": phone}
