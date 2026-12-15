"""Phase 08: real AI Chat data for the manager/advisor CRM panels.

Reads the existing AI Chat SQLite store (``chat_customers``,
``chat_conversations``, ``chat_central_cases/suggestions/visits/groups``,
``chat_property_cards/likes``, ``sessions``, ``chat_activities``) instead
of duplicating it. The central workspace ``org:melketabriz`` is the only
scope; every customer must have granted the ``advisor_share`` consent
(the same gate ``CentralCRM`` already uses) before any panel data about
him is returned.

Only small additive tables live on the panel engine, because the AI Chat
store has no concept of CRM-panel users:

- ``ai_chat_crm_owner_links``: panel advisor subject <-> ARM owner id.
  The panel subject is stored as a SHA-256 hash.
- ``ai_chat_crm_customer_assignments``: customer-level assignment by the
  manager. Visit-level assignment reuses the existing central path
  (``CentralCRM.assign`` + ``chat_central_assignments``).
- ``ai_chat_crm_shares``: ads an advisor shares with an assigned customer.
- ``ai_chat_crm_campaigns``: link-builder campaigns (slug -> AI Chat
  deep link). Additive only; the public AI Chat flow is untouched.

``source='unavailable'`` is returned when the AI Chat DB file or its
central tables do not exist yet, so local runs without that DB show
honest empty states instead of failing. No fake data is ever returned.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time

from sqlalchemy import Column, Integer, MetaData, String, Table, Text, and_, select

from core.ai_chat_store import CENTRAL_WORKSPACE

_metadata = MetaData()
owner_links = Table(
    "ai_chat_crm_owner_links", _metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("panel", String(16), nullable=False),
    Column("subject_hash", String(64), nullable=False, index=True),
    Column("arm_owner_id", Integer, nullable=False),
    Column("created_at", Integer, nullable=False),
)
customer_assignments = Table(
    "ai_chat_crm_customer_assignments", _metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("customer_id", String(255), nullable=False, index=True),
    Column("advisor_subject_hash", String(64), nullable=False, index=True),
    Column("advisor_username", String(64), nullable=False, default=""),
    Column("assigned_by", String(64), nullable=False, default=""),
    Column("created_at", Integer, nullable=False),
)
shares = Table(
    "ai_chat_crm_shares", _metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("advisor_subject_hash", String(64), nullable=False, index=True),
    Column("customer_id", String(255), nullable=False, index=True),
    Column("property_code", String(32), nullable=False),
    Column("note", Text, nullable=False, default=""),
    Column("created_at", Integer, nullable=False),
)
campaigns = Table(
    "ai_chat_crm_campaigns", _metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("slug", String(64), nullable=False, unique=True),
    Column("title", String(200), nullable=False, default=""),
    Column("code", String(64), nullable=False, default=""),
    Column("created_by", String(64), nullable=False, default=""),
    Column("created_at", Integer, nullable=False),
)
TABLES = (owner_links, customer_assignments, shares, campaigns)

OUTCOME_KINDS = ("call", "visit", "negotiation", "deal")
_SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{2,63}$")
_CODE = re.compile(r"^[0-9]{1,32}$")
_WS = CENTRAL_WORKSPACE


def subject_hash(subject: str) -> str:
    return hashlib.sha256(str(subject or "").encode("utf-8")).hexdigest()


def ai_chat_db_path(env=None) -> str:
    env = os.environ if env is None else env
    configured = str(env.get("AI_CHAT_DB_PATH") or "").strip()
    if configured:
        return configured
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(repo_root, "runtime_data", "ai_chat.sqlite3")


class CRMDataUnavailable(Exception):
    pass


class CRMDataError(ValueError):
    pass


def _loads(value, default=None):
    try:
        parsed = json.loads(value) if value else default
    except (TypeError, ValueError):
        return default
    return parsed


# Fields from a saved demand that may be sent to the public property search.
# Mirrors SEARCH_REQUIREMENTS in core.ai_chat_crm (kept local so this module
# never imports the write-path CRM on a read).
_SEARCH_FIELDS = {
    "transaction", "property_type", "area_ids", "budget_min", "budget_max",
    "area_min", "area_max", "rooms_min", "rooms_max", "floor_min", "floor_max",
    "total_floors_min", "total_floors_max", "units_min", "units_max",
    "construct_types", "deed_types", "elevator", "parking", "warehouse",
    "installation", "luxury", "ocasion", "urgent",
}


def _search_requirements(requirements):
    if not isinstance(requirements, dict):
        return None
    return {k: v for k, v in requirements.items() if k in _SEARCH_FIELDS}


def _qmark(ids: list[str]) -> str:
    return ",".join("?" for _ in ids)


class CRMData:
    """Phase-08 read/write layer over the real AI Chat store."""

    def __init__(self, panel_engine, env=None, chat_path: str | None = None):
        self.engine = panel_engine
        self.env = os.environ if env is None else env
        self._chat_path_override = chat_path

    # -- panel-engine schema -------------------------------------------
    def ensure_schema(self) -> None:
        if self.engine is not None:
            _metadata.create_all(self.engine, tables=list(TABLES), checkfirst=True)

    # -- AI Chat store connection (read-only) ----------------------------
    def db_path(self) -> str:
        return self._chat_path_override or ai_chat_db_path(self.env)

    def _connect(self) -> sqlite3.Connection:
        path = self.db_path()
        if not os.path.isfile(path):
            raise CRMDataUnavailable("ai_chat_db_missing")
        db = sqlite3.connect("file:%s?mode=ro" % path.replace("\\", "/"), uri=True, timeout=5)
        db.row_factory = sqlite3.Row
        names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        required = {"chat_customers", "chat_conversations", "chat_central_cases",
                    "chat_central_suggestions", "chat_central_visits"}
        if not required <= names:
            db.close()
            raise CRMDataUnavailable("ai_chat_tables_missing")
        return db

    def available(self) -> bool:
        try:
            self._connect().close()
            return True
        except Exception:
            return False

    # -- panel assignment helpers ---------------------------------------
    def _assigned_customer_ids(self, subject: str) -> list[str]:
        if self.engine is None:
            return []
        self.ensure_schema()
        stmt = select(customer_assignments.c.customer_id).where(
            customer_assignments.c.advisor_subject_hash == subject_hash(subject))
        with self.engine.begin() as conn:
            return sorted({r[0] for r in conn.execute(stmt).fetchall()})

    def _customer_assignment_map(self, customer_ids: list[str]) -> dict:
        if self.engine is None or not customer_ids:
            return {}
        self.ensure_schema()
        out = {}
        with self.engine.begin() as conn:
            rows = conn.execute(select(customer_assignments)).mappings().all()
        for r in rows:
            if r["customer_id"] in customer_ids:
                out.setdefault(r["customer_id"], {
                    "advisor_username": r["advisor_username"],
                    "assigned_by": r["assigned_by"],
                    "assigned_at": r["created_at"],
                })
        return out

    def _visit_assignment_map(self, db) -> dict:
        """visit_id -> {owner_id, advisor_tenant_id, assigned_at} (latest row)."""
        out: dict = {}
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                           "AND name='chat_central_assignments'").fetchone():
            return out
        for r in db.execute("SELECT visit_id,owner_id,advisor_tenant_id,created_at "
                            "FROM chat_central_assignments ORDER BY created_at"):
            out[r["visit_id"]] = {"owner_id": r["owner_id"],
                                  "advisor_tenant_id": r["advisor_tenant_id"],
                                  "assigned_at": r["created_at"]}
        return out

    def _arm_case_visit_ids(self, arm_owner_id: int) -> set[str]:
        """Visit ids in chat_central_assignments owned by this ARM owner.

        Read-only and direct: CentralCRM.assign() wrote those rows, and
        reading them back here keeps this module free of a second code
        path. (Kept for callers that need ARM-owned visits; the panel
        routes use the customer-assignment scope instead.)
        """
        try:
            db = sqlite3.connect(
                "file:%s?mode=ro" % self.db_path().replace("\\", "/"), uri=True, timeout=5)
        except Exception:
            return set()
        try:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                              "AND name='chat_central_assignments'").fetchone():
                return set()
            rows = db.execute(
                "SELECT visit_id FROM chat_central_assignments WHERE owner_id=?",
                (arm_owner_id,)).fetchall()
            return {r[0] for r in rows}
        except Exception:
            return set()
        finally:
            db.close()

    # -- consent gate (same rule as CentralCRM._case) --------------------
    @staticmethod
    def _consented(db, customer_id) -> bool:
        return db.execute(
            "SELECT 1 FROM chat_consents WHERE workspace=? AND customer_id=? "
            "AND purpose='advisor_share' AND notice_version='melketabriz-visit-v1' "
            "AND withdrawn_at IS NULL", (_WS, customer_id)).fetchone() is not None

    # -- summary builders ------------------------------------------------
    def _customer_rows(self, db, customer_ids: list[str], assignment_map: dict) -> list[dict]:
        if not customer_ids:
            return []
        ph = _qmark(customer_ids)
        conv = {}
        for r in db.execute(
                f"SELECT customer_id, COUNT(*) c, MAX(created_at) last_at FROM chat_conversations "
                f"WHERE workspace=? AND customer_id IN ({ph}) GROUP BY customer_id",
                (_WS, *customer_ids)):
            conv[r["customer_id"]] = (r["c"], r["last_at"])
        demands = {}
        for r in db.execute(
                f"SELECT c.customer_id, COUNT(*) c FROM chat_central_cases a "
                f"JOIN chat_conversations c ON c.id=a.conversation_id "
                f"WHERE c.workspace=? AND c.customer_id IN ({ph}) GROUP BY c.customer_id",
                (_WS, *customer_ids)):
            demands[r["customer_id"]] = r["c"]
        visits = {}
        for r in db.execute(
                f"SELECT customer_id, COUNT(*) c FROM chat_central_visits "
                f"WHERE workspace=? AND customer_id IN ({ph}) GROUP BY customer_id",
                (_WS, *customer_ids)):
            visits[r["customer_id"]] = r["c"]
        identities = {}
        for r in db.execute(
                f"SELECT customer_id, identity_kind, identity_key, "
                f"CASE WHEN contact_ciphertext IS NOT NULL THEN 1 ELSE 0 END verified, verified_at "
                f"FROM chat_identities WHERE workspace=? AND customer_id IN ({ph})",
                (_WS, *customer_ids)):
            # Never expose the raw mobile/Bale identity key (or any
            # ciphertext) to a panel: kind + verified flag only.
            identities.setdefault(r["customer_id"], []).append({
                "kind": r["identity_kind"],
                "verified": bool(r["verified"]), "verified_at": r["verified_at"]})
        rows = []
        for cid in customer_ids:
            conv_n, conv_last = conv.get(cid, (0, None))
            rows.append({
                "customer_id": cid,
                "conversations": conv_n,
                "last_conversation_at": conv_last,
                "demands": demands.get(cid, 0),
                "visits": visits.get(cid, 0),
                "identities": identities.get(cid, []),
                "phone_verified": any(i["kind"] == "mobile" and i["verified"]
                                      for i in identities.get(cid, [])),
                "assignment": assignment_map.get(cid),
            })
        return rows

    # -- public reads ----------------------------------------------------
    def customers(self, subject: str | None = None, q: str = "") -> dict:
        """Unique customers. ``subject=None`` -> manager (whole company)."""
        out = self._customers_impl(subject, q)
        if subject is not None and out.get("source") == "ai_chat":
            out["scope"] = "assigned_to_current_advisor_only"
        return out

    def _customers_impl(self, subject: str | None = None, q: str = "") -> dict:
        try:
            db = self._connect()
        except CRMDataUnavailable as exc:
            return {"ok": True, "source": "unavailable", "reason": str(exc), "items": []}
        try:
            if subject is None:
                ids = [r["customer_id"] for r in db.execute(
                    "SELECT DISTINCT customer_id FROM chat_conversations "
                    "WHERE workspace=? AND customer_id IS NOT NULL", (_WS,))]
            else:
                ids = self._assigned_customer_ids(subject)
            ids = [cid for cid in ids if self._consented(db, cid)]
            if q:
                ql = q.strip().lower()
                keep = []
                for cid in ids:
                    keys = {r["identity_key"].lower() for r in db.execute(
                        "SELECT identity_key FROM chat_identities WHERE workspace=? AND customer_id=?",
                        (_WS, cid))}
                    keys.add(cid.lower())
                    if any(ql in k for k in keys):
                        keep.append(cid)
                ids = keep
            assignment_map = self._customer_assignment_map(ids)
            return {"ok": True, "source": "ai_chat",
                    "items": self._customer_rows(db, ids, assignment_map)}
        finally:
            db.close()

    def customer_profile(self, customer_id: str, subject: str | None = None) -> dict:
        try:
            db = self._connect()
        except CRMDataUnavailable as exc:
            return {"ok": True, "source": "unavailable", "reason": str(exc), "profile": None}
        try:
            if subject is not None and customer_id not in self._assigned_customer_ids(subject):
                raise CRMDataError("not_assigned")
            if not self._consented(db, customer_id):
                raise CRMDataError("not_found")
            assignment_map = self._customer_assignment_map([customer_id])
            row = self._customer_rows(db, [customer_id], assignment_map)
            if not row:
                raise CRMDataError("not_found")
            profile = row[0]
            convs = [dict(r) for r in db.execute(
                "SELECT id, created_at FROM chat_conversations "
                "WHERE workspace=? AND customer_id=? ORDER BY created_at DESC",
                (_WS, customer_id))]
            requests = []
            for c in convs:
                case = db.execute(
                    "SELECT requirements,preferences,outcome,updated_at FROM chat_central_cases "
                    "WHERE conversation_id=?", (c["id"],)).fetchone()
                if not case:
                    continue
                codes = [r[0] for r in db.execute(
                    "SELECT property_code FROM chat_central_suggestions "
                    "WHERE conversation_id=? AND needs_updated_at=? ORDER BY created_at,property_code",
                    (c["id"], case["updated_at"]))]
                req = _loads(case["requirements"], {})
                requests.append({
                    "conversation_id": c["id"],
                    "created_at": c["created_at"],
                    "requirements": req,
                    "search_requirements": _search_requirements(req),
                    "preferences": _loads(case["preferences"], {}),
                    "outcome": case["outcome"],
                    "updated_at": case["updated_at"],
                    "suggested_codes": codes,
                    "has_matching_files": bool(codes),
                })
            profile["demand_requests"] = requests
            profile["conversations"] = convs
            profile["suggested_ads"] = self._ads_for_customer(db, customer_id)
            profile["visits"] = self._visits_for_customer(db, customer_id)
            profile["activities"] = self._activities(db, customer_id)
            return {"ok": True, "source": "ai_chat", "profile": profile}
        finally:
            db.close()

    def _ads_for_customer(self, db, customer_id: str) -> dict:
        suggested, seen_cards, liked = [], [], []
        conv_ids = [r[0] for r in db.execute(
            "SELECT id FROM chat_conversations WHERE workspace=? AND customer_id=?", (_WS, customer_id))]
        for cid in conv_ids:
            for r in db.execute(
                    "SELECT property_code,created_at FROM chat_central_suggestions "
                    "WHERE conversation_id=? ORDER BY created_at", (cid,)):
                suggested.append({"code": r["property_code"], "at": r["created_at"],
                                  "conversation_id": cid, "kind": "suggested"})
            for r in db.execute(
                    "SELECT property_code,card_json,sent_at FROM chat_property_cards "
                    "WHERE workspace=? AND conversation_id=? ORDER BY sent_at", (_WS, cid)):
                seen_cards.append({"code": r["property_code"], "at": r["sent_at"],
                                   "conversation_id": cid, "kind": "seen",
                                   "card": _loads(r["card_json"], {})})
            for r in db.execute(
                    "SELECT property_code,liked_at FROM chat_property_likes "
                    "WHERE workspace=? AND conversation_id=? ORDER BY liked_at", (_WS, cid)):
                liked.append({"code": r["property_code"], "at": r["liked_at"],
                              "conversation_id": cid, "kind": "liked"})
        liked_codes = {x["code"] for x in liked}
        for c in seen_cards:
            c["liked"] = c["code"] in liked_codes
        return {"suggested": suggested, "seen": seen_cards, "liked": liked}

    def _visits_for_customer(self, db, customer_id: str) -> list[dict]:
        amap = self._visit_assignment_map(db)
        out = []
        groups = {}
        has_groups = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                 "AND name='chat_central_visit_groups'").fetchone() is not None
        if has_groups:
            for r in db.execute(
                    "SELECT visit_id,status,created_at FROM chat_central_visit_groups "
                    "WHERE workspace=? AND customer_id=?", (_WS, customer_id)):
                groups[r["visit_id"]] = {"status": r["status"], "created_at": r["created_at"],
                                         "completed_at": None,
                                         "properties": [json.loads(x[0]) for x in db.execute(
                                             "SELECT summary_json FROM chat_central_visit_items "
                                             "WHERE visit_id=? ORDER BY selected_at,property_code",
                                             (r["visit_id"],))]}
        for r in db.execute(
                "SELECT id,conversation_id,property_code,status,advisor_tenant_id,created_at "
                "FROM chat_central_visits WHERE workspace=? AND customer_id=? ORDER BY created_at DESC",
                (_WS, customer_id)):
            g = groups.get(r["id"])
            out.append({
                "visit_id": r["id"], "conversation_id": r["conversation_id"],
                "property_code": r["property_code"], "status": r["status"],
                "request_status": (g["status"] if g else r["status"]),
                "advisor_tenant_id": r["advisor_tenant_id"],
                "created_at": r["created_at"],
                "completed_at": (g["completed_at"] if g else None),
                "properties": (g["properties"] if g else [{"code": r["property_code"]}]),
                "assignment": amap.get(r["id"]),
            })
        return out

    def _activities(self, db, customer_id: str) -> list[dict]:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                           "AND name='chat_activities'").fetchone():
            return []
        return [{"id": r["id"], "actor": r["actor"], "action": r["action"],
                 "details": _loads(r["details"], {}), "created_at": r["created_at"]}
                for r in db.execute(
                    "SELECT id,actor,action,details,created_at FROM chat_activities "
                    "WHERE workspace=? AND customer_id=? ORDER BY id DESC LIMIT 100",
                    (_WS, customer_id))]

    def demands(self, subject: str | None = None) -> dict:
        try:
            db = self._connect()
        except CRMDataUnavailable as exc:
            return {"ok": True, "source": "unavailable", "reason": str(exc), "items": []}
        try:
            if subject is None:
                ids = [r["customer_id"] for r in db.execute(
                    "SELECT DISTINCT customer_id FROM chat_conversations "
                    "WHERE workspace=? AND customer_id IS NOT NULL", (_WS,))]
            else:
                ids = self._assigned_customer_ids(subject)
            ids = [cid for cid in ids if self._consented(db, cid)]
            items = []
            for cid in ids:
                for c in db.execute(
                        "SELECT c.id,c.created_at,a.requirements,a.preferences,a.outcome,a.updated_at "
                        "FROM chat_central_cases a JOIN chat_conversations c "
                        "ON c.id=a.conversation_id WHERE c.workspace=? AND c.customer_id=?",
                        (_WS, cid)):
                    codes = [r[0] for r in db.execute(
                        "SELECT property_code FROM chat_central_suggestions "
                        "WHERE conversation_id=? AND needs_updated_at=? ORDER BY created_at,property_code",
                        (c["id"], c["updated_at"]))]
                    items.append({
                        "conversation_id": c["id"], "customer_id": cid,
                        "created_at": c["created_at"],
                        "requirements": _loads(c["requirements"], {}),
                        "preferences": _loads(c["preferences"], {}),
                        "outcome": c["outcome"], "updated_at": c["updated_at"],
                        "suggested_codes": codes, "has_matching_files": bool(codes),
                    })
            items.sort(key=lambda x: x["updated_at"] or 0, reverse=True)
            return {"ok": True, "source": "ai_chat", "items": items,
                    "without_files": [i for i in items if not i["has_matching_files"]]}
        finally:
            db.close()

    def visits(self, subject: str | None = None, arm_owner_id: int | None = None) -> dict:
        try:
            db = self._connect()
        except CRMDataUnavailable as exc:
            return {"ok": True, "source": "unavailable", "reason": str(exc), "items": []}
        try:
            amap = self._visit_assignment_map(db)
            allowed_customers = None
            if subject is not None:
                allowed_customers = set(self._assigned_customer_ids(subject))
            allowed_visits = None
            if arm_owner_id is not None:
                allowed_visits = {vid for vid, a in amap.items() if a["owner_id"] == arm_owner_id}
            items = []
            for cid in sorted({r[0] for r in db.execute(
                    "SELECT DISTINCT customer_id FROM chat_central_visits WHERE workspace=?",
                    (_WS,))}):
                if allowed_customers is not None and cid not in allowed_customers:
                    continue
                if not self._consented(db, cid):
                    continue
                for v in self._visits_for_customer(db, cid):
                    if allowed_visits is not None and v["visit_id"] not in allowed_visits:
                        continue
                    v.setdefault("customer_id", cid)
                    items.append(v)
            items.sort(key=lambda x: x["created_at"] or 0, reverse=True)
            return {"ok": True, "source": "ai_chat", "items": items}
        finally:
            db.close()

    def conversations(self, subject: str | None = None, q: str = "") -> dict:
        try:
            db = self._connect()
        except CRMDataUnavailable as exc:
            return {"ok": True, "source": "unavailable", "reason": str(exc), "items": []}
        try:
            if subject is None:
                rows = db.execute(
                    "SELECT c.id,c.customer_id,c.created_at,a.outcome,a.updated_at "
                    "FROM chat_conversations c LEFT JOIN chat_central_cases a ON a.conversation_id=c.id "
                    "WHERE c.workspace=? AND c.customer_id IS NOT NULL ORDER BY c.created_at DESC LIMIT 200",
                    (_WS,)).fetchall()
            else:
                ids = self._assigned_customer_ids(subject)
                if not ids:
                    return {"ok": True, "source": "ai_chat", "items": []}
                rows = db.execute(
                    f"SELECT c.id,c.customer_id,c.created_at,a.outcome,a.updated_at "
                    f"FROM chat_conversations c LEFT JOIN chat_central_cases a ON a.conversation_id=c.id "
                    f"WHERE c.workspace=? AND c.customer_id IN ({_qmark(ids)}) "
                    f"ORDER BY c.created_at DESC LIMIT 200", (_WS, *ids)).fetchall()
            items = []
            for r in rows:
                if not self._consented(db, r["customer_id"]):
                    continue
                items.append({"conversation_id": r["id"], "customer_id": r["customer_id"],
                              "created_at": r["created_at"], "outcome": r["outcome"],
                              "updated_at": r["updated_at"]})
            return {"ok": True, "source": "ai_chat", "items": items}
        finally:
            db.close()

    def conversation_detail(self, conversation_id: str, subject: str | None = None) -> dict:
        try:
            db = self._connect()
        except CRMDataUnavailable as exc:
            return {"ok": True, "source": "unavailable", "reason": str(exc), "detail": None}
        try:
            row = db.execute(
                "SELECT customer_id,session_id,created_at FROM chat_conversations "
                "WHERE workspace=? AND id=?", (_WS, conversation_id)).fetchone()
            if not row or not self._consented(db, row["customer_id"]):
                raise CRMDataError("not_found")
            if subject is not None and row["customer_id"] not in self._assigned_customer_ids(subject):
                raise CRMDataError("not_assigned")
            messages: list = []
            if row["session_id"]:
                s = db.execute("SELECT messages,expires FROM sessions WHERE id=?",
                               (row["session_id"],)).fetchone()
                if s:
                    raw = _loads(s["messages"], [])
                    if isinstance(raw, list):
                        messages = [{k: m[k] for k in ("id", "role", "content", "status")
                                     if isinstance(m, dict) and k in m} for m in raw
                                    if isinstance(m, dict)]
            case = db.execute(
                "SELECT requirements,preferences,outcome,updated_at FROM chat_central_cases "
                "WHERE conversation_id=?", (conversation_id,)).fetchone()
            return {"ok": True, "source": "ai_chat", "detail": {
                "conversation_id": conversation_id, "customer_id": row["customer_id"],
                "created_at": row["created_at"], "messages": messages,
                "expired_session": (not messages and row["session_id"] is None),
                "requirements": (_loads(case["requirements"], {}) if case else None),
                "preferences": (_loads(case["preferences"], {}) if case else None),
                "outcome": (case["outcome"] if case else None),
                "updated_at": (case["updated_at"] if case else None),
                "suggested_ads": self._ads_for_customer(db, row["customer_id"]),
                "visits": self._visits_for_customer(db, row["customer_id"]),
            }}
        finally:
            db.close()

    def overview(self, subject: str | None = None, arm_owner_id: int | None = None) -> dict:
        try:
            db = self._connect()
        except CRMDataUnavailable as exc:
            return {"ok": True, "source": "unavailable", "reason": str(exc),
                    "customers": 0, "demands": 0, "open_conversations": 0,
                    "visits_today": 0, "visits_total": 0, "without_files": 0}
        try:
            if subject is None and arm_owner_id is not None:
                amap = self._visit_assignment_map(db)
                allowed = {vid for vid, a in amap.items() if a["owner_id"] == arm_owner_id}
                ids = [r["customer_id"] for r in db.execute(
                    "SELECT DISTINCT customer_id FROM chat_central_visits "
                    "WHERE workspace=? AND id IN (%s) AND customer_id IS NOT NULL"
                    % _qmark(allowed), (_WS, *allowed))] if allowed else []
            elif subject is None:
                ids = [r["customer_id"] for r in db.execute(
                    "SELECT DISTINCT customer_id FROM chat_conversations "
                    "WHERE workspace=? AND customer_id IS NOT NULL", (_WS,))]
            else:
                ids = self._assigned_customer_ids(subject)
            ids = [cid for cid in ids if self._consented(db, cid)]
            ph = _qmark(ids) if ids else "''"
            params = (_WS, *ids) if ids else (_WS,)
            if ids:
                demands = db.execute(
                    f"SELECT COUNT(*) FROM chat_central_cases a JOIN chat_conversations c "
                    f"ON c.id=a.conversation_id WHERE c.workspace=? AND c.customer_id IN ({ph})",
                    params).fetchone()[0]
                without = db.execute(
                    f"SELECT COUNT(*) FROM chat_central_cases a JOIN chat_conversations c "
                    f"ON c.id=a.conversation_id WHERE c.workspace=? AND c.customer_id IN ({ph}) "
                    f"AND NOT EXISTS (SELECT 1 FROM chat_central_suggestions s "
                    f"WHERE s.conversation_id=a.conversation_id AND s.needs_updated_at=a.updated_at)",
                    params).fetchone()[0]
                convs = db.execute(
                    f"SELECT COUNT(*) FROM chat_conversations WHERE workspace=? AND customer_id IN ({ph})",
                    params).fetchone()[0]
                today0 = time.time() - (time.time() % 86400)
                visits_today = db.execute(
                    f"SELECT COUNT(*) FROM chat_central_visits WHERE workspace=? "
                    f"AND customer_id IN ({ph}) AND created_at>=?", (*params, today0)).fetchone()[0]
                visits_total = db.execute(
                    f"SELECT COUNT(*) FROM chat_central_visits WHERE workspace=? AND customer_id IN ({ph})",
                    params).fetchone()[0]
            else:
                demands = without = convs = visits_today = visits_total = 0
            return {"ok": True, "source": "ai_chat", "customers": len(ids),
                    "demands": demands, "open_conversations": convs,
                    "visits_today": visits_today, "visits_total": visits_total,
                    "without_files": without}
        finally:
            db.close()

    def report(self, subject: str | None = None, arm_owner_id: int | None = None) -> dict:
        base = self.overview(subject=subject, arm_owner_id=arm_owner_id)
        visits = self.visits(subject=subject, arm_owner_id=arm_owner_id)
        items = visits.get("items", [])
        by_status: dict = {}
        for v in items:
            by_status[v["request_status"]] = by_status.get(v["request_status"], 0) + 1
        return {"ok": True, "source": base.get("source", "ai_chat"),
                "customers": base.get("customers", 0), "demands": base.get("demands", 0),
                "open_conversations": base.get("open_conversations", 0),
                "visits_total": base.get("visits_total", 0),
                "visits_today": base.get("visits_today", 0),
                "without_files": base.get("without_files", 0),
                "visit_status_counts": by_status}

    # -- writes (panel engine only) ---------------------------------------
    def assign_customer(self, customer_id: str, advisor_subject: str,
                        advisor_username: str, assigned_by: str, now: int) -> dict:
        self.ensure_schema()
        try:
            db = self._connect()
        except CRMDataUnavailable as exc:
            raise CRMDataError("source_unavailable") from exc
        try:
            if not self._consented(db, customer_id):
                raise CRMDataError("not_found")
        finally:
            db.close()
        with self.engine.begin() as conn:
            existing = conn.execute(select(customer_assignments).where(and_(
                customer_assignments.c.customer_id == customer_id,
                customer_assignments.c.advisor_subject_hash == subject_hash(advisor_subject),
            ))).mappings().first()
            if existing:
                return {"customer_id": customer_id, "advisor_username": advisor_username,
                        "assigned_at": existing["created_at"], "duplicate": True}
            conn.execute(customer_assignments.insert().values(
                customer_id=customer_id,
                advisor_subject_hash=subject_hash(advisor_subject),
                advisor_username=advisor_username,
                assigned_by=assigned_by, created_at=now))
        return {"customer_id": customer_id, "advisor_username": advisor_username,
                "assigned_at": now, "duplicate": False}

    # -- share / suggest (suggestion writes reuse CentralCRM.suggest) -----
    def suggest_ads(self, conversation_id: str, codes: list[str], updated_at) -> dict:
        """Reuse the existing suggestion writer (version-bound)."""
        from core.ai_chat_store import ChatStore
        from core.central_customer import CentralCRM
        from core.ai_chat_crm import CRMError
        crm = CentralCRM(ChatStore(self.db_path()))
        try:
            result = crm.suggest(conversation_id, updated_at, codes)
        except CRMError as exc:
            raise CRMDataError(str(exc)) from exc
        return {"ok": True, "suggested_codes": result}

    def share_ad(self, customer_id: str, code: str, advisor_subject: str,
                 note: str, now: int) -> dict:
        code = str(code or "").strip()
        if not _CODE.fullmatch(code):
            raise CRMDataError("invalid_property_code")
        if customer_id not in self._assigned_customer_ids(advisor_subject):
            raise CRMDataError("not_assigned")
        self.ensure_schema()
        with self.engine.begin() as conn:
            conn.execute(shares.insert().values(
                advisor_subject_hash=subject_hash(advisor_subject),
                customer_id=customer_id, property_code=code,
                note=str(note or "")[:1000], created_at=now))
        return {"ok": True, "customer_id": customer_id, "property_code": code,
                "created_at": now}

    def list_shares(self, advisor_subject: str | None = None) -> dict:
        self.ensure_schema()
        stmt = select(shares).order_by(shares.c.id.desc())
        if advisor_subject is not None:
            stmt = stmt.where(shares.c.advisor_subject_hash == subject_hash(advisor_subject))
        with self.engine.begin() as conn:
            rows = [dict(r) for r in conn.execute(stmt).mappings().all()]
        return {"ok": True, "items": rows}

    # -- ARM owner links --------------------------------------------------
    def link_owner(self, panel: str, subject: str, arm_owner_id: int, now: int) -> dict:
        try:
            owner = int(arm_owner_id)
        except (TypeError, ValueError):
            raise CRMDataError("invalid_owner_id") from None
        if owner <= 0:
            raise CRMDataError("invalid_owner_id")
        self.ensure_schema()
        h = subject_hash(subject)
        with self.engine.begin() as conn:
            existing = conn.execute(select(owner_links).where(and_(
                owner_links.c.panel == panel,
                owner_links.c.subject_hash == h))).mappings().first()
            if existing:
                return {"panel": panel, "arm_owner_id": existing["arm_owner_id"]}
            conn.execute(owner_links.insert().values(
                panel=panel, subject_hash=h, arm_owner_id=owner, created_at=now))
        return {"panel": panel, "arm_owner_id": owner}

    def arm_owner_for(self, panel: str, subject: str) -> int | None:
        if self.engine is None:
            return None
        self.ensure_schema()
        stmt = select(owner_links.c.arm_owner_id).where(and_(
            owner_links.c.panel == panel,
            owner_links.c.subject_hash == subject_hash(subject)))
        with self.engine.begin() as conn:
            row = conn.execute(stmt).fetchone()
        return int(row[0]) if row else None

    # -- campaigns / link builder ----------------------------------------
    def create_campaign(self, slug: str, title: str, code: str, created_by: str, now: int) -> dict:
        slug = str(slug or "").strip().lower()
        if not _SLUG.fullmatch(slug):
            raise CRMDataError("invalid_slug")
        code = str(code or "").strip()
        if code and not _CODE.fullmatch(code):
            raise CRMDataError("invalid_code")
        self.ensure_schema()
        with self.engine.begin() as conn:
            if conn.execute(select(campaigns).where(campaigns.c.slug == slug)).fetchone():
                raise CRMDataError("slug_exists")
            conn.execute(campaigns.insert().values(
                slug=slug, title=str(title or "")[:200], code=code,
                created_by=created_by, created_at=now))
        return self.campaign(slug)

    def campaign(self, slug: str) -> dict:
        self.ensure_schema()
        out = {"ok": True, "slug": slug, "link": self.campaign_link(slug)}
        with self.engine.begin() as conn:
            row = conn.execute(select(campaigns).where(
                campaigns.c.slug == slug)).mappings().first()
        out["campaign"] = dict(row) if row else None
        return out

    def list_campaigns(self) -> dict:
        self.ensure_schema()
        with self.engine.begin() as conn:
            rows = [dict(r) for r in conn.execute(
                select(campaigns).order_by(campaigns.c.id.desc())).mappings().all()]
        return {"ok": True, "items": rows}

    def campaign_link(self, slug: str) -> str:
        base = str(self.env.get("AI_CHAT_PUBLIC_BASE_URL") or "").strip().rstrip("/")
        if not base:
            base = "https://advisor24.ir/ai-chat"
        # Patch URL built by apps/web/ai_chat_routes.py page route: /ai-chat?c=<slug>
        # (the page itself is unchanged; the slug is carried for analytics
        # / future attribution and the public flow ignores unknown params.)
        return base + "?c=" + slug
