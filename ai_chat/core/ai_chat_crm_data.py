"""Phase 08: real AI Chat data for the manager/advisor CRM panels.

Reads the existing AI Chat SQLite store (``chat_customers``,
``chat_conversations``, ``chat_central_cases/suggestions/visits/groups``,
``chat_property_cards/likes``, ``sessions``, ``chat_activities``) instead
of duplicating it. The central workspace ``org:melketabriz`` is the only
scope. Manager/advisor CRM panels only return data about customers who
granted the ``advisor_share`` consent (the same gate ``CentralCRM`` already
uses). The superadmin command center is company-wide and covers every
customer who has ever chatted; consent remains a per-customer flag there
(it masks phone numbers unless ``phone_contact`` is granted).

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

import bisect
import functools
import hashlib
import json
import math
import os
import re
import sqlite3
import threading
import time

from sqlalchemy import Boolean, Column, Integer, MetaData, String, Table, Text, and_, inspect, select, text as sql_text

from ai_chat.core.ai_chat_store import CENTRAL_WORKSPACE

_metadata = MetaData()
owner_links = Table(
    "ai_chat_crm_owner_links", _metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("panel", String(16), nullable=False),
    Column("subject_hash", String(64), nullable=False, index=True),
    Column("arm_owner_id", Integer, nullable=False),
    Column("arm_tenant_id", Integer, nullable=True),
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
    Column("short_id", String(40), nullable=True, index=True),
    Column("description", Text, nullable=False, server_default=""),
    Column("filters_json", Text, nullable=False, server_default="{}"),
    Column("filter_labels_json", Text, nullable=False, server_default="[]"),
    Column("category", String(40), nullable=False, server_default="", index=True),
    Column("submenu_id", Integer, nullable=True, index=True),
    Column("environment", String(20), nullable=False, server_default="production"),
    Column("status", String(24), nullable=False, server_default="draft"),
    Column("is_active", Boolean, nullable=False, server_default="1"),
    Column("created_by_subject", String(255), nullable=False, server_default=""),
    Column("created_by_name", String(200), nullable=False, server_default=""),
    Column("updated_by", String(255), nullable=False, server_default=""),
    Column("updated_at", Integer, nullable=False, server_default="0"),
    Column("cache_status", String(24), nullable=False, server_default="pending"),
    Column("cache_error", Text, nullable=True),
    Column("cache_count", Integer, nullable=False, server_default="0"),
    Column("cache_pages", Integer, nullable=False, server_default="0"),
    Column("last_cache_refresh_at", Integer, nullable=True),
    Column("last_cache_attempt_at", Integer, nullable=True),
    Column("cache_attempts", Integer, nullable=False, server_default="0"),
    Column("cache_lease_token", String(64), nullable=True),
    Column("cache_lease_until", Integer, nullable=True),
    Column("entry_count", Integer, nullable=False, server_default="0"),
    Column("chat_entry_count", Integer, nullable=False, server_default="0"),
    Column("last_entry_at", Integer, nullable=True),
    Column("deleted_at", Integer, nullable=True),
    Column("deleted_by", String(255), nullable=True),
)
campaign_history = Table(
    "ai_chat_crm_campaign_history", _metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("campaign_id", Integer, nullable=False, index=True),
    Column("action", String(40), nullable=False),
    Column("actor_subject", String(255), nullable=False, default=""),
    Column("actor_name", String(200), nullable=False, default=""),
    Column("detail", Text, nullable=False, default=""),
    Column("created_at", Integer, nullable=False),
)
campaign_entries = Table(
    "ai_chat_crm_campaign_entries", _metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("campaign_id", Integer, nullable=False, index=True),
    Column("event_type", String(24), nullable=False, default="entry"),
    Column("visitor_hash", String(64), nullable=False, default=""),
    Column("session_hash", String(64), nullable=False, default=""),
    Column("dedupe_key", String(128), nullable=False, unique=True),
    Column("created_at", Integer, nullable=False),
)
campaign_submenus = Table(
    "ai_chat_crm_campaign_submenus", _metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("category", String(40), nullable=False, default="", index=True),
    Column("parent_id", Integer, nullable=True, index=True),
    Column("title", String(200), nullable=False, default=""),
    Column("sort_order", Integer, nullable=False, server_default="0"),
    Column("is_active", Boolean, nullable=False, server_default="1"),
    Column("created_at", Integer, nullable=False, server_default="0"),
    Column("updated_at", Integer, nullable=False, server_default="0"),
)
assignment_history = Table(
    "ai_chat_crm_assignment_history", _metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("entity_type", String(24), nullable=False, index=True),
    Column("entity_id", String(255), nullable=False, index=True),
    Column("advisor_subject", String(255), nullable=False, default=""),
    Column("advisor_username", String(64), nullable=False, default=""),
    Column("assigned_by", String(64), nullable=False, default=""),
    Column("action", String(24), nullable=False, default="assign"),
    Column("created_at", Integer, nullable=False),
)
TABLES = (owner_links, customer_assignments, shares, campaigns, campaign_submenus, campaign_history, campaign_entries, assignment_history)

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
    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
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
# Mirrors SEARCH_REQUIREMENTS in ai_chat.core.ai_chat_crm (kept local so this module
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


_schema_lock = threading.Lock()
# PERF: cache the sqlite_master required-table probe per (path, mtime, size).
# Every CRMData read opens a fresh read-only connection; re-probing sqlite_master
# on each of those connections dominated short reads with real data. Keying on
# mtime_ns + size keeps correctness when the DB file is recreated/migrated.
_CONNECT_PROBE_CACHE: dict = {}
_CONNECT_PROBE_LOCK = threading.Lock()
_REQUIRED_TABLES = {"chat_customers", "chat_conversations", "chat_central_cases",
                    "chat_central_suggestions", "chat_central_visits"}
_IN_CHUNK = 850  # safe bound for SQLite IN(...) parameter lists


def ensure_campaign_schema(engine) -> None:
    # Overview and visits can be the first two requests to a new panel.
    # Serialize their check-and-create sequence, including additive migrations.
    with _schema_lock:
        _ensure_campaign_schema(engine)


def _ensure_campaign_schema(engine) -> None:
    """Create additive campaign tables/columns without touching old data."""
    _metadata.create_all(engine, tables=list(TABLES), checkfirst=True)
    # Additive migration for owner_links (arm_tenant_id) on existing databases.
    try:
        inspector = inspect(engine)
        present_ol = {col["name"] for col in inspector.get_columns("ai_chat_crm_owner_links")}
    except Exception:
        present_ol = set()
    for column in owner_links.columns:
        if column.name in present_ol:
            continue
        try:
            ddl_type = column.type.compile(dialect=engine.dialect)
        except Exception:
            ddl_type = "INTEGER"
        default = ""
        if column.server_default is not None:
            raw = getattr(column.server_default, "arg", "")
            raw_text = str(raw)
            if column.type.python_type is bool:
                truthy = raw_text in ("1", "true", "True")
                if engine.dialect.name == "postgresql":
                    default = " DEFAULT TRUE" if truthy else " DEFAULT FALSE"
                else:
                    default = " DEFAULT 1" if truthy else " DEFAULT 0"
            elif column.type.python_type is int:
                default = " DEFAULT 0"
        stmt = "ALTER TABLE ai_chat_crm_owner_links ADD COLUMN " + column.name + " " + ddl_type + default
        try:
            with engine.begin() as conn:
                conn.execute(sql_text(stmt))
        except Exception:
            pass
    try:
        inspector = inspect(engine)
        present = {col["name"] for col in inspector.get_columns("ai_chat_crm_campaigns")}
    except Exception:
        return
    for column in campaigns.columns:
        if column.name in present:
            continue
        try:
            ddl_type = column.type.compile(dialect=engine.dialect)
        except Exception:
            ddl_type = "TEXT"
        default = ""
        if column.server_default is not None:
            raw = getattr(column.server_default, "arg", "")
            raw_text = str(raw)
            if column.type.python_type is bool:
                truthy = raw_text in ("1", "true", "True")
                if engine.dialect.name == "postgresql":
                    default = " DEFAULT TRUE" if truthy else " DEFAULT FALSE"
                else:
                    default = " DEFAULT 1" if truthy else " DEFAULT 0"
            elif column.type.python_type is int:
                default = " DEFAULT 0"
            else:
                escaped = raw_text.replace("'", "''")
                default = " DEFAULT '" + escaped + "'"
        stmt = "ALTER TABLE ai_chat_crm_campaigns ADD COLUMN " + column.name + " " + ddl_type + default
        try:
            with engine.begin() as conn:
                conn.execute(sql_text(stmt))
        except Exception:
            pass


class CRMData:
    """Phase-08 read/write layer over the real AI Chat store."""

    def __init__(self, panel_engine, env=None, chat_path: str | None = None):
        self.engine = panel_engine
        self.env = os.environ if env is None else env
        self._chat_path_override = chat_path
        self._schema_ready = False

    # -- panel-engine schema -------------------------------------------
    def ensure_schema(self) -> None:
        if self.engine is not None and not self._schema_ready:
            ensure_campaign_schema(self.engine)
            self._schema_ready = True

    # -- AI Chat store connection (read-only) ----------------------------
    def db_path(self) -> str:
        return self._chat_path_override or ai_chat_db_path(self.env)

    def _connect(self) -> sqlite3.Connection:
        path = self.db_path()
        try:
            st = os.stat(path)
        except OSError:
            raise CRMDataUnavailable("ai_chat_db_missing") from None
        # PERF: avoid the full sqlite_master scan on every connection; the
        # read-only AI Chat store's required tables are keyed by file identity.
        probe_key = (path, st.st_mtime_ns, st.st_size)
        with _CONNECT_PROBE_LOCK:
            ok = _CONNECT_PROBE_CACHE.get(probe_key)
            if len(_CONNECT_PROBE_CACHE) > 64:
                _CONNECT_PROBE_CACHE.clear()
        if ok is None:
            db = sqlite3.connect("file:%s?mode=ro" % path.replace("\\", "/"), uri=True, timeout=5)
            try:
                db.row_factory = sqlite3.Row
                names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                ok = _REQUIRED_TABLES <= names
            finally:
                db.close()
            with _CONNECT_PROBE_LOCK:
                _CONNECT_PROBE_CACHE[probe_key] = ok
        if not ok:
            raise CRMDataUnavailable("ai_chat_tables_missing")
        db = sqlite3.connect("file:%s?mode=ro" % path.replace("\\", "/"), uri=True, timeout=5)
        db.row_factory = sqlite3.Row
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
        wanted = {str(c) for c in customer_ids}
        out = {}
        # PERF: for small scopes, filter in SQL rather than reading the whole
        # assignments table; for large scopes a single full scan is cheapest.
        chunks = ([list(wanted)[i:i + _IN_CHUNK] for i in range(0, len(wanted), _IN_CHUNK)]
                  if len(wanted) <= 64 else None)
        with self.engine.begin() as conn:
            if chunks is None:
                rows = conn.execute(select(customer_assignments)).mappings().all()
            else:
                rows = []
                for chunk in chunks:
                    rows.extend(conn.execute(
                        select(customer_assignments)
                        .where(customer_assignments.c.customer_id.in_(chunk))).mappings().all())
        for r in rows:
            if str(r["customer_id"]) in wanted:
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

    @staticmethod
    def _consented_set(db, customer_ids) -> set:
        """PERF: bulk replacement for N per-customer `_consented` queries.

        Same predicate as `_consented`, evaluated in chunked IN(...) queries so
        dashboards with thousands of customers issue a handful of queries
        instead of one per customer.
        """
        ids = list(dict.fromkeys(str(c) for c in customer_ids if c is not None))
        if not ids:
            return set()
        out: set = set()
        for i in range(0, len(ids), _IN_CHUNK):
            chunk = ids[i:i + _IN_CHUNK]
            ph = _qmark(chunk)
            for r in db.execute(
                    f"SELECT DISTINCT customer_id FROM chat_consents WHERE workspace=? "
                    f"AND purpose='advisor_share' AND notice_version='melketabriz-visit-v1' "
                    f"AND withdrawn_at IS NULL AND customer_id IN ({ph})", (_WS, *chunk)):
                out.add(str(r[0]))
        return out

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
                f"CASE WHEN contact_ciphertext IS NOT NULL AND verified_at > 0 THEN 1 ELSE 0 END verified, verified_at "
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
    def _advisor_contacts(self, db, subject, items):
        if subject is None or not items:
            return
        assigned = set(self._assigned_customer_ids(subject))
        ids = {row["customer_id"] for row in items} & assigned
        # PERF: one bulk consent query instead of one per customer.
        consented = self._consented_set(db, ids)
        ids = [cid for cid in ids if str(cid) in consented]
        directory = cc_directory(self, db, ids)
        for row in items:
            entry = directory.get(row["customer_id"])
            if entry:
                row["contact"] = {key: entry[key] for key in ("name", "phone", "phone_status")}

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
            # PERF: bulk consent check + bulk identity key lookup (one query
            # per chunk instead of one query per customer).
            consented = self._consented_set(db, ids)
            ids = [cid for cid in ids if str(cid) in consented]
            if q:
                ql = q.strip().lower()
                keys_by_cid: dict = {}
                for start in range(0, len(ids), _IN_CHUNK):
                    chunk = ids[start:start + _IN_CHUNK]
                    ph = _qmark(chunk)
                    for r in db.execute(
                            f"SELECT customer_id, identity_key FROM chat_identities "
                            f"WHERE workspace=? AND customer_id IN ({ph})", (_WS, *chunk)):
                        keys_by_cid.setdefault(str(r["customer_id"]), set()).add(r["identity_key"].lower())
                keep = []
                for cid in ids:
                    keys = keys_by_cid.get(str(cid), set())
                    keys.add(str(cid).lower())
                    if any(ql in k for k in keys):
                        keep.append(cid)
                ids = keep
            assignment_map = self._customer_assignment_map(ids)
            items = self._customer_rows(db, ids, assignment_map)
            self._advisor_contacts(db, subject, items)
            return {"ok": True, "source": "ai_chat", "items": items}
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
            self._advisor_contacts(db, subject, [profile])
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

    @staticmethod
    def _compose_visit_row(r, groups: dict, timing: dict, amap: dict) -> dict:
        g = groups.get(r["id"])
        return {
            "purchase_timing": timing.get(r["id"]),
            "visit_id": r["id"], "conversation_id": r["conversation_id"],
            "property_code": r["property_code"], "status": r["status"],
            "request_status": (g["status"] if g else r["status"]),
            "advisor_tenant_id": r["advisor_tenant_id"],
            "created_at": r["created_at"],
            "completed_at": (g["completed_at"] if g else None),
            "properties": (g["properties"] if g else [{"code": r["property_code"]}]),
            "assignment": amap.get(r["id"]),
        }

    @staticmethod
    def _visit_group_select(db) -> str | None:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                      "AND name='chat_central_visit_groups'").fetchone() is None:
            return None
        _gcols = {row[1] for row in db.execute("PRAGMA table_info(chat_central_visit_groups)")}
        return ("SELECT visit_id,status,created_at" +
                (",completed_at" if "completed_at" in _gcols else ",NULL AS completed_at"))

    def _visits_for_customer(self, db, customer_id: str, amap=None) -> list[dict]:
        if amap is None:
            amap = self._visit_assignment_map(db)
        groups = {}
        gsel = self._visit_group_select(db)
        if gsel:
            for r in db.execute(
                    gsel + " FROM chat_central_visit_groups "
                    "WHERE workspace=? AND customer_id=?", (_WS, customer_id)):
                groups[r["visit_id"]] = {"status": r["status"], "created_at": r["created_at"],
                                         "completed_at": r["completed_at"],
                                         "properties": [json.loads(x[0]) for x in db.execute(
                                             "SELECT summary_json FROM chat_central_visit_items "
                                             "WHERE visit_id=? ORDER BY selected_at,property_code",
                                             (r["visit_id"],))]}
        timing = {}
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='chat_central_visit_outbox'").fetchone():
            timing = {r[0]: _loads(r[1], {}).get("purchase_timing") for r in db.execute(
                "SELECT o.visit_id,o.requirements FROM chat_central_visit_outbox o "
                "JOIN chat_central_visits v ON v.id=o.visit_id WHERE v.customer_id=?", (customer_id,))}
        return [self._compose_visit_row(r, groups, timing, amap) for r in db.execute(
                "SELECT id,conversation_id,property_code,status,advisor_tenant_id,created_at "
                "FROM chat_central_visits WHERE workspace=? AND customer_id=? ORDER BY created_at DESC",
                (_WS, customer_id))]

    def _visits_for_customers(self, db, customer_ids: list[str], amap: dict) -> list[dict]:
        """PERF: bulk equivalent of `_visits_for_customer` across many customers.

        Replaces 5-6 queries per customer (including a per-group visit_items
        N+1) with a constant number of chunked IN(...) queries. Iteration order
        and row contents match calling `_visits_for_customer` for each sorted
        customer id in turn.
        """
        cids = sorted({str(c) for c in customer_ids if c is not None})
        if not cids:
            return []
        groups: dict = {}
        gsel = self._visit_group_select(db)
        if gsel:
            for start in range(0, len(cids), _IN_CHUNK):
                chunk = cids[start:start + _IN_CHUNK]
                ph = _qmark(chunk)
                for r in db.execute(
                        gsel + " FROM chat_central_visit_groups "
                        f"WHERE workspace=? AND customer_id IN ({ph})", (_WS, *chunk)):
                    groups[r["visit_id"]] = {"status": r["status"], "created_at": r["created_at"],
                                             "completed_at": r["completed_at"], "properties": []}
            vids = list(groups)
            for start in range(0, len(vids), _IN_CHUNK):
                chunk = vids[start:start + _IN_CHUNK]
                ph = _qmark(chunk)
                for r in db.execute(
                        f"SELECT visit_id,summary_json FROM chat_central_visit_items "
                        f"WHERE visit_id IN ({ph}) ORDER BY selected_at,property_code", tuple(chunk)):
                    g = groups.get(r["visit_id"])
                    if g is not None:
                        g["properties"].append(json.loads(r["summary_json"]))
        timing: dict = {}
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='chat_central_visit_outbox'").fetchone():
            for start in range(0, len(cids), _IN_CHUNK):
                chunk = cids[start:start + _IN_CHUNK]
                ph = _qmark(chunk)
                for r in db.execute(
                        "SELECT o.visit_id,o.requirements FROM chat_central_visit_outbox o "
                        f"JOIN chat_central_visits v ON v.id=o.visit_id WHERE v.customer_id IN ({ph})",
                        tuple(chunk)):
                    timing[r[0]] = _loads(r[1], {}).get("purchase_timing")
        rows_by_cid: dict = {}
        for start in range(0, len(cids), _IN_CHUNK):
            chunk = cids[start:start + _IN_CHUNK]
            ph = _qmark(chunk)
            for r in db.execute(
                    "SELECT id,customer_id,conversation_id,property_code,status,advisor_tenant_id,created_at "
                    f"FROM chat_central_visits WHERE workspace=? AND customer_id IN ({ph})",
                    (_WS, *chunk)):
                rows_by_cid.setdefault(str(r["customer_id"]), []).append(r)
        out = []
        for cid in cids:
            rows = sorted(rows_by_cid.get(cid, ()), key=lambda x: float(x["created_at"] or 0), reverse=True)
            for r in rows:
                out.append((cid, self._compose_visit_row(r, groups, timing, amap)))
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
            # PERF: the old per-customer loop scanned chat_conversations once
            # per customer (O(customers * conversations)) and issued one
            # suggestions query per case. Batch both into chunked IN(...) reads
            # while keeping the exact row order of the original queries.
            consented = self._consented_set(db, ids)
            ids = [cid for cid in ids if str(cid) in consented]
            cases_by_cid: dict = {}
            conv_ids: list = []
            for start in range(0, len(ids), _IN_CHUNK):
                chunk = ids[start:start + _IN_CHUNK]
                ph = _qmark(chunk)
                for c in db.execute(
                        f"SELECT c.customer_id,c.id,c.created_at,a.requirements,a.preferences,a.outcome,a.updated_at "
                        f"FROM chat_central_cases a JOIN chat_conversations c "
                        f"ON c.id=a.conversation_id WHERE c.workspace=? AND c.customer_id IN ({ph})",
                        (_WS, *chunk)):
                    cases_by_cid.setdefault(str(c["customer_id"]), []).append(c)
                    conv_ids.append(c["id"])
            sugg_by_key: dict = {}
            for start in range(0, len(conv_ids), _IN_CHUNK):
                chunk = conv_ids[start:start + _IN_CHUNK]
                ph = _qmark(chunk)
                for r in db.execute(
                        f"SELECT conversation_id,needs_updated_at,property_code,created_at "
                        f"FROM chat_central_suggestions WHERE conversation_id IN ({ph})", tuple(chunk)):
                    sugg_by_key.setdefault((r["conversation_id"], r["needs_updated_at"]), []).append(
                        (r["created_at"], r["property_code"]))
            items = []
            for cid in ids:
                for c in cases_by_cid.get(str(cid), ()):
                    raw_sugg = sugg_by_key.get((c["id"], c["updated_at"]), ())
                    codes = [code for _, code in sorted(
                        raw_sugg, key=lambda x: (float(x[0] or 0), str(x[1] or "")))]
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

    def _sale_scope(self, subject: str, link: dict | None) -> dict:
        """Resolve per-advisor sale ownership for one CRM subject.

        ARM owner/tenant ids are shared by every advisor of one office, so they
        cannot identify a single advisor.  The authoritative source is the CRM
        assignment history (entity_type='sale'); a sale that predates history is
        matched through its customer's latest CRM assignment.  ARM ids remain a
        legacy fallback only while that owner/tenant maps to one advisor.
        """
        scope = {"hash": subject_hash(subject), "sale_owner": {},
                 "customer_owner": {}, "shared_arm": False}
        if self.engine is None:
            return scope
        self.ensure_schema()
        with self.engine.begin() as conn:
            for r in conn.execute(
                select(assignment_history.c.entity_id, assignment_history.c.advisor_subject,
                       assignment_history.c.created_at, assignment_history.c.id)
                .where(assignment_history.c.entity_type == "sale")
                .order_by(assignment_history.c.created_at, assignment_history.c.id)
            ).fetchall():
                scope["sale_owner"][str(r[0])] = str(r[1] or "")
            for r in conn.execute(
                select(customer_assignments.c.customer_id, customer_assignments.c.advisor_subject_hash,
                       customer_assignments.c.created_at, customer_assignments.c.id)
                .order_by(customer_assignments.c.created_at, customer_assignments.c.id)
            ).fetchall():
                scope["customer_owner"][str(r[0])] = str(r[1] or "")
            if link and link.get("arm_owner_id") is not None:
                q = select(owner_links.c.subject_hash).where(and_(
                    owner_links.c.panel == "advisor",
                    owner_links.c.arm_owner_id == int(link["arm_owner_id"])))
                if link.get("arm_tenant_id") is not None:
                    q = q.where(owner_links.c.arm_tenant_id == int(link["arm_tenant_id"]))
                subjects = {str(x[0]) for x in conn.execute(q).fetchall()}
                scope["shared_arm"] = len(subjects) > 1
        return scope

    def sale_requests(self, subject=None):
        from core.central_customer import format_sale_price_text
        link = self.arm_link_for("advisor", subject) if subject else None
        tenant = link.get("arm_tenant_id") if link else None
        owner = link.get("arm_owner_id") if link else None
        scope = self._sale_scope(subject, link) if subject is not None else None
        db = self._connect()
        try:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='chat_central_sale_requests'").fetchone():
                return {"ok": False, "source": "unavailable", "items": []}
            has_assignments = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_central_sale_assignments'"
            ).fetchone() is not None
            if has_assignments:
                # Rows carry the ARM assignment record; per-advisor visibility is
                # decided below from CRM ownership (shared ARM ids are ambiguous).
                rows = db.execute("""
                    SELECT s.id,s.customer_id,s.created_at,s.advisor_tenant_id,s.workflow_status,
                           s.status,s.requirements,c.preferences,o.status AS delivery,
                           sa.owner_id AS assigned_owner_id,
                           sa.advisor_tenant_id AS assigned_tenant_id
                    FROM chat_central_sale_requests s
                    JOIN chat_consents a ON a.customer_id=s.customer_id AND a.workspace=s.workspace
                        AND a.purpose='advisor_share' AND a.notice_version='melketabriz-visit-v1'
                        AND a.withdrawn_at IS NULL
                    LEFT JOIN chat_central_cases c ON c.conversation_id=s.conversation_id
                    LEFT JOIN chat_central_sale_outbox o ON o.sale_id=s.id
                    LEFT JOIN chat_central_sale_assignments sa ON sa.sale_id=s.id
                    WHERE s.workspace=?
                    GROUP BY s.id ORDER BY s.created_at DESC
                """, (_WS,)).fetchall()
            else:
                rows = db.execute("""
                    SELECT s.id,s.customer_id,s.created_at,s.advisor_tenant_id,s.workflow_status,
                           s.status,s.requirements,c.preferences,o.status AS delivery,
                           NULL AS assigned_owner_id, NULL AS assigned_tenant_id
                    FROM chat_central_sale_requests s
                    JOIN chat_consents a ON a.customer_id=s.customer_id AND a.workspace=s.workspace
                        AND a.purpose='advisor_share' AND a.notice_version='melketabriz-visit-v1'
                        AND a.withdrawn_at IS NULL
                    LEFT JOIN chat_central_cases c ON c.conversation_id=s.conversation_id
                    LEFT JOIN chat_central_sale_outbox o ON o.sale_id=s.id
                    WHERE s.workspace=?
                    GROUP BY s.id ORDER BY s.created_at DESC
                """, (_WS,)).fetchall()
            items = []
            for row in rows:
                item = dict(row)
                item["sale_id"] = item.pop("id")
                status = str(item.pop("status", "") or "")
                assigned_tenant = item.pop("assigned_tenant_id", None)
                if subject is not None:
                    if status != "assigned":
                        continue
                    sale_id = item["sale_id"]
                    customer_id = str(item.get("customer_id") or "")
                    if sale_id in scope["sale_owner"]:
                        if scope["sale_owner"][sale_id] != subject:
                            continue
                    elif customer_id in scope["customer_owner"]:
                        if scope["customer_owner"][customer_id] != scope["hash"]:
                            continue
                    else:
                        # Legacy row without CRM ownership: only unambiguous ARM
                        # links may see it, never a shared office identity.
                        if scope["shared_arm"]:
                            continue
                        assigned_owner = item.get("assigned_owner_id")
                        if owner is not None and assigned_owner is not None:
                            if int(assigned_owner) != int(owner):
                                continue
                        elif tenant is not None and assigned_tenant is not None:
                            if int(assigned_tenant) != int(tenant):
                                continue
                        else:
                            continue
                needs = _loads(item.pop("requirements"), {})
                flow = _loads(item.pop("preferences"), {}).get("flow_answers") or {}
                item["sale"] = needs
                item["price"] = format_sale_price_text(needs)
                if needs.get("source_path") == "buy_sell" and flow.get("selected_path") == "buy_sell":
                    item["purchase"] = {k: flow.get(k) for k in ("property_type","area_name","area_names","budget_max","timing","motivation")}
                items.append(item)
            self._advisor_contacts(db, subject, items)
            return {"ok": True, "items": items}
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
            cids = sorted({r[0] for r in db.execute(
                    "SELECT DISTINCT customer_id FROM chat_central_visits WHERE workspace=?",
                    (_WS,))})
            if allowed_customers is not None:
                cids = [cid for cid in cids if cid in allowed_customers]
            # PERF: bulk consent check + bulk visit assembly.
            consented = self._consented_set(db, cids)
            cids = [cid for cid in cids if str(cid) in consented]
            items = []
            for cid, v in self._visits_for_customers(db, cids, amap):
                if allowed_visits is not None and v["visit_id"] not in allowed_visits:
                    continue
                v.setdefault("customer_id", cid)
                items.append(v)
            items.sort(key=lambda x: x["created_at"] or 0, reverse=True)
            self._advisor_contacts(db, subject, items)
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
            # PERF: bulk consent check instead of one query per row.
            consented = self._consented_set(db, [r["customer_id"] for r in rows])
            items = []
            for r in rows:
                if str(r["customer_id"]) not in consented:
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
            # Prefer persistent chat_messages (survives session expiry/cleanup).
            try:
                exists = db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_messages'"
                ).fetchone()
                if exists:
                    mrows = db.execute(
                        "SELECT message_json FROM chat_messages WHERE conversation_id=? ORDER BY seq, created_at",
                        (conversation_id,),
                    ).fetchall()
                    loaded = []
                    for (raw,) in mrows:
                        try:
                            loaded.append(json.loads(raw))
                        except (TypeError, ValueError):
                            continue
                    if loaded:
                        messages = [{k: m[k] for k in ("id", "role", "content", "status")
                                     if isinstance(m, dict) and k in m} for m in loaded
                                    if isinstance(m, dict)]
            except Exception:
                messages = []
            # Fallback to session messages for legacy rows.
            if not messages and row["session_id"]:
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
            # One consent query instead of one per customer; dashboards used to
            # issue an N+1 query here, which dominated load time with real data.
            consented_ids = {str(r[0]) for r in db.execute(
                "SELECT DISTINCT customer_id FROM chat_consents WHERE workspace=? "
                "AND purpose='advisor_share' AND notice_version='melketabriz-visit-v1' "
                "AND withdrawn_at IS NULL", (_WS,))}
            ids = [cid for cid in ids if str(cid) in consented_ids]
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
            stats = self._visit_stats(db, ids, subject)
            return {"ok": True, "source": "ai_chat", "customers": len(ids),
                    "demands": demands, "open_conversations": convs,
                    "visits_today": visits_today, "visits_total": visits_total,
                    "without_files": without, **stats}
        finally:
            db.close()

    def _visit_stats(self, db, ids, subject=None) -> dict:
        """Visit-request statistics for dashboards (requests vs completed visits).

        The old implementation called ``_visits_for_customer`` once per
        customer; that helper rebuilt the whole assignment map on every call.
        Pull only the two fields the dashboard needs in three bulk queries.
        """
        statuses: dict = {}
        items = []
        try:
            if ids:
                ph = _qmark(ids)
                params = (_WS, *ids)
                group_status: dict = {}
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                              "AND name='chat_central_visit_groups'").fetchone() is not None:
                    for row in db.execute(
                            f"SELECT visit_id,status FROM chat_central_visit_groups "
                            f"WHERE workspace=? AND customer_id IN ({ph})", params):
                        group_status[row["visit_id"]] = row["status"]
                for row in db.execute(
                        f"SELECT id,status,created_at FROM chat_central_visits "
                        f"WHERE workspace=? AND customer_id IN ({ph})", params):
                    st = str(group_status.get(row["id"]) or row["status"] or "unknown").lower()
                    statuses[st] = statuses.get(st, 0) + 1
                    items.append({"request_status": st, "created_at": row["created_at"]})
        except Exception:
            items = []
            statuses = {}
        def _count(*names):
            return sum(statuses.get(n, 0) for n in names)
        total = len(items)
        new = _count("pending_assignment", "unassigned", "pending", "new")
        pending = _count("pending_assignment", "unassigned", "pending", "assigned", "scheduled")
        scheduled = _count("scheduled", "assigned")
        completed = _count("completed", "done", "visited")
        cancelled = _count("cancelled", "canceled", "no_show", "no_answer")
        no_result = _count("no_result", "no_outcome", "unknown")
        rate = round((completed / total) * 100) if total else 0
        # last 7 days series from visit creation timestamps
        import datetime as _dt
        now = time.time()
        day_keys = []
        for offset in range(6, -1, -1):
            d = _dt.date.fromtimestamp(now) - _dt.timedelta(days=offset)
            day_keys.append(d.isoformat())
        daily = {k: 0 for k in day_keys}
        for v in items:
            try:
                day = _dt.date.fromtimestamp(float(v.get("created_at") or 0)).isoformat()
            except Exception:
                continue
            if day in daily:
                daily[day] += 1
        return {
            "visit_status_counts": statuses,
            "visits_new": new,
            "visits_pending": pending,
            "visits_scheduled": scheduled,
            "visits_completed": completed,
            "visits_cancelled": cancelled,
            "visits_no_result": no_result,
            "visit_results_recorded": completed,
            "visit_conversion_rate": rate,
            "visits_daily": [{"day": k, "count": v} for k, v in daily.items()],
        }

    def report(self, subject: str | None = None, arm_owner_id: int | None = None) -> dict:
        base = self.overview(subject=subject, arm_owner_id=arm_owner_id)
        visits = self.visits(subject=subject, arm_owner_id=arm_owner_id)
        items = visits.get("items", [])
        by_status: dict = {}
        for v in items:
            by_status[v["request_status"]] = by_status.get(v["request_status"], 0) + 1
        try:
            sales_total = len(self.sale_requests(subject=subject).get("items") or [])
        except Exception:
            sales_total = 0
        return {"ok": True, "source": base.get("source", "ai_chat"),
                "customers": base.get("customers", 0), "demands": base.get("demands", 0),
                "open_conversations": base.get("open_conversations", 0),
                "visits_total": base.get("visits_total", 0),
                "visits_today": base.get("visits_today", 0),
                "without_files": base.get("without_files", 0),
                "sales_total": sales_total,
                "visit_status_counts": by_status}

    # -- writes (panel engine only) ---------------------------------------
    def assign_customer(self, customer_id: str, advisor_subject: str,
                        advisor_username: str, assigned_by: str, now: int) -> dict:
        _bump_snapshot_cache()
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
            # A customer belongs to one advisor at a time: reassigning moves the
            # customer (and removes the previous advisor's scope) instead of
            # leaving a second row that keeps the old advisor seeing them.
            conn.execute(customer_assignments.delete().where(and_(
                customer_assignments.c.customer_id == customer_id,
                customer_assignments.c.advisor_subject_hash != subject_hash(advisor_subject),
            )))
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
        _bump_snapshot_cache()
        from ai_chat.core.ai_chat_store import ChatStore
        from core.central_customer import CentralCRM
        from ai_chat.core.ai_chat_crm import CRMError
        crm = CentralCRM(ChatStore(self.db_path()))
        try:
            result = crm.suggest(conversation_id, updated_at, codes)
        except CRMError as exc:
            raise CRMDataError(str(exc)) from exc
        return {"ok": True, "suggested_codes": result}

    def share_ad(self, customer_id: str, code: str, advisor_subject: str,
                 note: str, now: int) -> dict:
        _bump_snapshot_cache()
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

    def list_shares(self, advisor_subject: str | None = None, *, managed_subjects=None) -> dict:
        self.ensure_schema()
        stmt = select(shares).order_by(shares.c.id.desc())
        if advisor_subject is not None:
            stmt = stmt.where(shares.c.advisor_subject_hash == subject_hash(advisor_subject))
        if managed_subjects is not None:
            stmt = stmt.where(shares.c.advisor_subject_hash.in_(
                [subject_hash(subject) for subject in managed_subjects]))
            stmt = stmt.with_only_columns(shares.c.property_code, shares.c.customer_id, shares.c.created_at)
        with self.engine.begin() as conn:
            rows = [dict(r) for r in conn.execute(stmt).mappings().all()]
        return {"ok": True, "items": rows}

    # -- ARM owner links --------------------------------------------------
    def link_owner(self, panel: str, subject: str, arm_owner_id: int, now: int,
                   arm_tenant_id: int | None = None) -> dict:
        _bump_snapshot_cache()
        try:
            owner = int(arm_owner_id)
        except (TypeError, ValueError):
            raise CRMDataError("invalid_owner_id") from None
        if owner <= 0:
            raise CRMDataError("invalid_owner_id")
        tenant = None
        if arm_tenant_id is not None and str(arm_tenant_id).strip() != "":
            try:
                tenant = int(arm_tenant_id)
            except (TypeError, ValueError):
                raise CRMDataError("invalid_tenant_id") from None
            if tenant <= 0:
                raise CRMDataError("invalid_tenant_id")
        self.ensure_schema()
        h = subject_hash(subject)
        with self.engine.begin() as conn:
            existing = conn.execute(select(owner_links).where(and_(
                owner_links.c.panel == panel,
                owner_links.c.subject_hash == h))).mappings().first()
            if existing:
                # Update tenant if provided.
                if tenant is not None:
                    conn.execute(owner_links.update().where(owner_links.c.id == existing["id"]).values(
                        arm_tenant_id=tenant))
                return {"panel": panel, "arm_owner_id": existing["arm_owner_id"],
                        "arm_tenant_id": tenant if tenant is not None else existing.get("arm_tenant_id")}
            conn.execute(owner_links.insert().values(
                panel=panel, subject_hash=h, arm_owner_id=owner,
                arm_tenant_id=tenant, created_at=now))
        return {"panel": panel, "arm_owner_id": owner, "arm_tenant_id": tenant}

    def authoritative_arm_identity(self) -> tuple[int, int]:
        """Resolve the CRM-visible owner/tenant from authoritative local records.

        Never accepts a guessed or hard-coded value: the owner comes from the
        verified organization identity and the tenant must be the single
        verified advisor tenant owned by that owner.
        """
        from core.db import session_scope
        from core.models import Owner, Tenant
        from core.org_core import ORG_ID, Organization
        with session_scope() as db:
            org = db.get(Organization, ORG_ID)
            owner = db.get(Owner, org.owner_id) if org and org.owner_id else None
            if owner is None or not owner.is_active or owner.role != "owner":
                raise CRMDataError("authoritative_owner_missing")
            tenants = db.scalars(select(Tenant).where(and_(
                Tenant.bot_type == "advisor",
                Tenant.owner_id == owner.id,
                Tenant.status.in_(("connection_verified", "active")),
            )).order_by(Tenant.id)).all()
            if len(tenants) != 1:
                raise CRMDataError("authoritative_tenant_ambiguous")
            return int(owner.id), int(tenants[0].id)

    def ensure_advisor_arm_link(self, subject: str, now: int) -> dict:
        """Return a usable advisor link, filling only genuinely missing values.

        Existing owner/tenant values are never overwritten. New advisors get
        the authoritative organization owner and verified advisor tenant, so
        no manager or advisor has to type these identifiers.
        """
        link = self.arm_link_for("advisor", subject)
        owner = int(link["arm_owner_id"]) if link and link.get("arm_owner_id") else None
        tenant = int(link["arm_tenant_id"]) if link and link.get("arm_tenant_id") else None
        if owner and tenant:
            return link
        auth_owner, auth_tenant = self.authoritative_arm_identity()
        if (owner and owner != auth_owner) or (tenant and tenant != auth_tenant):
            raise CRMDataError("advisor_workspace_mismatch")
        if owner is None:
            return self.link_owner("advisor", subject, auth_owner, now, arm_tenant_id=auth_tenant)
        if tenant is None:
            return self.link_owner("advisor", subject, owner, now, arm_tenant_id=auth_tenant)
        return link

    def central_visit_owner(self, visit_id: str) -> int | None:
        """Read the authoritative internal owner assigned to a central visit."""
        db = self._connect()
        try:
            row = db.execute(
                "SELECT owner_id FROM chat_central_assignments WHERE visit_id=?", (visit_id,)).fetchone()
            return int(row[0]) if row and row[0] is not None else None
        finally:
            db.close()

    def arm_owner_for(self, panel: str, subject: str) -> int | None:
        link = self.arm_link_for(panel, subject)
        return link["arm_owner_id"] if link else None

    def record_assignment(self, entity_type: str, entity_id: str, advisor_subject: str,
                         advisor_username: str, assigned_by: str, action: str, now: int) -> None:
        _bump_snapshot_cache()
        self.ensure_schema()
        with self.engine.begin() as conn:
            conn.execute(assignment_history.insert().values(
                entity_type=str(entity_type), entity_id=str(entity_id),
                advisor_subject=str(advisor_subject or ""),
                advisor_username=str(advisor_username or ""),
                assigned_by=str(assigned_by or ""), action=str(action or "assign"),
                created_at=int(now)))

    def arm_link_for(self, panel: str, subject: str) -> dict | None:
        if self.engine is None:
            return None
        self.ensure_schema()
        stmt = select(owner_links.c.arm_owner_id, owner_links.c.arm_tenant_id).where(and_(
            owner_links.c.panel == panel,
            owner_links.c.subject_hash == subject_hash(subject)))
        with self.engine.begin() as conn:
            row = conn.execute(stmt).fetchone()
        if not row:
            return None
        return {"arm_owner_id": int(row[0]), "arm_tenant_id": (int(row[1]) if row[1] is not None else None)}

    # -- campaigns / link builder ----------------------------------------
    def create_campaign(self, slug: str, title: str, code: str, created_by: str, now: int) -> dict:
        _bump_snapshot_cache()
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
        # Patch URL built by ai_chat/web/ai_chat_routes.py page route: /ai-chat?c=<slug>
        # (the page itself is unchanged; the slug is carried for analytics
        # / future attribution and the public flow ignores unknown params.)
        return base + "?c=" + slug
# ============================================================================
# Command-center presentation layer (superadmin). Read-only over the real
# AI Chat store; every label is Persian and no raw id is needed by the UI.
# ============================================================================
_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
_IRAN_OFFSET = 12600


def _fa(value) -> str:
    return str(value).translate(_FA_DIGITS)


def _fa_int(value) -> str:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return "—"
    return _fa(f"{n:,}".replace(",", "٬"))


def _num(value) -> str:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(v):
        return "—"
    if abs(v - round(v)) < 1e-9:
        return _fa(int(round(v)))
    return _fa(f"{v:.1f}".rstrip("0").rstrip("."))


def cc_toman(value):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(v) or v <= 0:
        return None
    if v >= 1_000_000_000:
        return _num(v / 1_000_000_000) + " میلیارد تومان"
    if v >= 1_000_000:
        return _num(v / 1_000_000) + " میلیون تومان"
    return _fa_int(round(v)) + " تومان"


def cc_toman_range(lo, hi):
    try:
        a = float(lo) if lo not in (None, "") else 0.0
    except (TypeError, ValueError):
        a = 0.0
    try:
        b = float(hi) if hi not in (None, "") else 0.0
    except (TypeError, ValueError):
        b = 0.0
    a = a if math.isfinite(a) and a > 0 else 0.0
    b = b if math.isfinite(b) and b > 0 else 0.0
    if a and b and abs(a - b) > 1:
        if a >= 1e9 and b >= 1e9:
            return f"{_num(a / 1e9)} تا {_num(b / 1e9)} میلیارد تومان"
        if a >= 1e6 and b >= 1e6:
            return f"{_num(a / 1e6)} تا {_num(b / 1e6)} میلیون تومان"
        return f"{cc_toman(a)} تا {cc_toman(b)}"
    if b:
        return ("حداکثر " + cc_toman(b)) if a else cc_toman(b)
    if a:
        return "حداقل " + cc_toman(a)
    return None


def _measure_range(lo, hi, unit="متر"):
    try:
        a = float(lo) if lo not in (None, "") else 0.0
    except (TypeError, ValueError):
        a = 0.0
    try:
        b = float(hi) if hi not in (None, "") else 0.0
    except (TypeError, ValueError):
        b = 0.0
    a = a if math.isfinite(a) and a > 0 else 0.0
    b = b if math.isfinite(b) and b > 0 else 0.0
    if a and b and abs(a - b) > 1:
        return f"{_num(a)} تا {_num(b)} {unit}"
    if b:
        return ("حداکثر " + _num(b) + " " + unit) if a else (_num(b) + " " + unit)
    if a:
        return "حداقل " + _num(a) + " " + unit
    return None


PROPERTY_TYPE_FA = {
    "apartment": "آپارتمان", "villa": "ویلا", "house": "خانه ویلایی",
    "land": "زمین", "shop": "مغازه", "store": "مغازه", "office": "دفتر کار",
    "warehouse": "انبار", "suite": "سوئیت", "garden_villa": "ویلایی",
    "residential": "مسکونی", "commercial": "تجاری", "pre_sale": "پیش‌فروش",
    "penthouse": "پنت‌هاوس", "building": "ساختمان",
}
TRANSACTION_FA = {
    "buy": "خرید", "rent": "اجاره", "sale": "فروش", "mortgage": "رهن",
    "pre_sale": "پیش‌فروش", "rent_to_own": "اجاره به شرط تملیک",
}
OUTCOME_FA = {
    "call": "تماس", "visit": "بازدید", "negotiation": "مذاکره", "deal": "معامله",
    "closed": "بسته‌شده", "cancelled": "لغوشده", "done": "انجام‌شده",
}
VISIT_STATUS_FA = {
    "pending_assignment": "در انتظار تخصیص", "pending": "در انتظار بررسی",
    "assigned": "تخصیص‌یافته", "scheduled": "زمان‌بندی‌شده",
    "completed": "انجام‌شده", "done": "انجام‌شده", "cancelled": "لغوشده",
    "rejected": "ردشده", "failed": "ناموفق", "expired": "منقضی‌شده",
}
NOTE_KIND_FA = {
    "note": "یادداشت", "call_result": "نتیجه تماس", "visit_result": "نتیجه بازدید",
    "followup": "پیگیری",
}
ACTION_FA = {
    "identity_verified": "تأیید هویت مشتری",
    "customer_linked": "اتصال گفتگو به مشتری",
    "contact_registered": "ثبت اطلاعات تماس",
    "consent_granted": "ثبت رضایت مشتری",
    "visit_selection_added": "انتخاب فایل برای بازدید",
    "visit_requested": "درخواست بازدید",
    "visit_assigned": "تخصیص بازدید به مشاور",
    "visit_completed": "ثبت نتیجه بازدید",
    "properties_suggested": "معرفی فایل ملکی",
    "search_failed": "خطا در جستجوی فایل",
    "search_error": "خطا در جستجوی فایل",
    "property_liked": "پسندیدن فایل توسط مشتری",
    "conversation_started": "شروع گفتگو",
}
AMENITY_FA = {
    "elevator": "آسانسور", "parking": "پارکینگ", "warehouse": "انباری",
    "installation": "تأسیسات کامل", "luxury": "لوکس", "ocasion": "مناسبتی",
    "urgent": "فوری", "balcony": "بالکن", "pool": "استخر", "sauna": "سونا",
    "jacuzzi": "جکوزی", "central_ac": "تهویه مرکزی", "floor_heating": "گرمایش از کف",
}


def _fa_from_map(mapping, key, fallback="نامشخص"):
    if key in (None, ""):
        return fallback
    k = str(key).strip().lower()
    return mapping.get(k, mapping.get(str(key), fallback))


@functools.lru_cache(maxsize=40000)
def cc_short_code(prefix, *parts):
    # PERF: pure hash+format helper recomputed many times per customer across
    # snapshot sections; memoize by arguments (bounded, thread-safe).
    raw = "|".join(str(p or "") for p in parts)
    n = int(hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8], 16) % 10000
    return prefix + "-" + _fa(f"{n:04d}")


_AREA_CACHE: dict = {}


def cc_area_names(data) -> dict:
    key = str(data.env.get("BOT_ENVIRONMENT") or "") + "|" + str(data.db_path())
    if key in _AREA_CACHE:
        return _AREA_CACHE[key]
    names: dict = {}
    try:
        from bot.areas import AREA_NAMES_MAP
        names.update({str(k): str(v) for k, v in AREA_NAMES_MAP.items()})
    except Exception:
        pass
    roots = set()
    dbdir = os.path.dirname(data.db_path())
    if dbdir and os.path.isdir(dbdir):
        roots.add(dbdir)
    try:
        from core.settings import BASE_DIR
        roots.add(os.path.join(str(BASE_DIR), "runtime_data"))
    except Exception:
        pass
    for root in list(roots):
        if not os.path.isdir(root):
            continue
        base_depth = root.rstrip("/\\").count(os.sep)
        for base, dirs, files in os.walk(root):
            if base.count(os.sep) - base_depth > 4:
                dirs[:] = []
                continue
            if os.path.basename(base) != "areas":
                continue
            for fn in files:
                if not (fn.startswith("snapshot-") and fn.endswith(".json")):
                    continue
                try:
                    with open(os.path.join(base, fn), encoding="utf-8") as fh:
                        val = json.load(fh)
                    for a in val.get("areas") or []:
                        if a.get("id") and a.get("name"):
                            names.setdefault(str(a["id"]), str(a["name"]).strip())
                except Exception:
                    pass
    _AREA_CACHE[key] = names
    return names


_FERNET_CACHE: dict = {}
_FERNET_LOCK = threading.Lock()


def _cc_decrypt(cipher, data):
    if not cipher:
        return None
    key = str(data.env.get("AI_CHAT_CONTACT_ENCRYPTION_KEY") or "").strip()
    if not key:
        try:
            from core.settings import AI_CHAT_CONTACT_ENCRYPTION_KEY
            key = str(AI_CHAT_CONTACT_ENCRYPTION_KEY or "").strip()
        except Exception:
            key = ""
    if not key:
        return None
    try:
        # PERF: Fernet(key) validates/derives the signing and encryption keys
        # on every instantiation; cc_directory decrypts one cipher per customer.
        with _FERNET_LOCK:
            fer = _FERNET_CACHE.get(key)
            if fer is None:
                from cryptography.fernet import Fernet
                fer = Fernet(key.encode())
                if len(_FERNET_CACHE) > 16:
                    _FERNET_CACHE.clear()
                _FERNET_CACHE[key] = fer
        return fer.decrypt(str(cipher).encode()).decode()
    except Exception:
        return None


def cc_format_phone(raw):
    if not raw:
        return None
    digits = re.sub(r"\D", "", str(raw))
    if digits.startswith("0098"):
        digits = "0" + digits[4:]
    elif digits.startswith("98") and len(digits) == 12:
        digits = "0" + digits[2:]
    elif digits.startswith("9") and len(digits) == 10:
        digits = "0" + digits
    if not re.fullmatch(r"09\d{9}", digits):
        return None
    return _fa(f"{digits[:4]} {digits[4:7]} {digits[7:]}")


def _cc_has_table(db, name: str) -> bool:
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                      (name,)).fetchone() is not None


def cc_consented_ids(db) -> list:
    return [r[0] for r in db.execute(
        "SELECT DISTINCT customer_id FROM chat_consents WHERE workspace=? "
        "AND purpose='advisor_share' AND notice_version='melketabriz-visit-v1' "
        "AND withdrawn_at IS NULL", (_WS,))]


def cc_directory(data, db, customer_ids, allow_phone_view=False) -> dict:
    ids = [str(c) for c in customer_ids if c]
    out = {}
    if not ids:
        return out
    requested = set(ids)
    consents: dict = {}
    if _cc_has_table(db, "chat_consents"):
        for r in db.execute(
                "SELECT customer_id, purpose FROM chat_consents WHERE workspace=? "
                "AND withdrawn_at IS NULL", (_WS,)):
            consents.setdefault(str(r[0]), set()).add(str(r[1]))
    names: dict = {}
    if _cc_has_table(db, "chat_customer_intake"):
        for r in db.execute(
                "SELECT customer_id, name_ciphertext FROM chat_customer_intake "
                "WHERE workspace=? ORDER BY recorded_at", (_WS,)):
            if str(r[0]) not in requested:
                continue
            plain = _cc_decrypt(r[1], data)
            if plain and plain.strip():
                names[str(r[0])] = plain.strip()
    mobiles: dict = {}
    if _cc_has_table(db, "chat_identities"):
        for r in db.execute(
                "SELECT customer_id, identity_kind, contact_ciphertext, verified_at "
                "FROM chat_identities WHERE workspace=?", (_WS,)):
            if str(r[1]) != "mobile":
                continue
            info = mobiles.setdefault(str(r[0]), {"cipher": None, "verified": False})
            if r[2]:
                info["cipher"] = r[2]
                info["verified"] = bool(r[3])
    for cid in ids:
        code = cc_short_code("م", cid)
        name = names.get(cid)
        phone = None
        phone_status = "not_recorded"
        info = mobiles.get(cid)
        if info and info.get("cipher"):
            if allow_phone_view:
                raw = _cc_decrypt(info["cipher"], data)
                phone = cc_format_phone(raw)
                phone_status = "registered" if phone else "invalid"
            elif "phone_contact" not in consents.get(cid, set()):
                phone_status = "restricted"
            else:
                raw = _cc_decrypt(info["cipher"], data)
                phone = cc_format_phone(raw)
                phone_status = "registered" if phone else "invalid"
        out[cid] = {
            "customer_id": cid,
            "customer_code": code,
            "name": name,
            "display_name": name if name else ("مشتری ناشناس " + code),
            "is_anonymous": not bool(name),
            "phone": phone,
            "phone_status": phone_status,
            "mobile_verified": bool(info and info.get("verified")),
            "consents": sorted(consents.get(cid, set())),
        }
    return out


def cc_staff_directory(data) -> dict:
    out = {}
    try:
        from ai_chat.core.ai_chat_crm_advisors import AdvisorRepository
        for a in AdvisorRepository(data.engine).list(""):
            nm = (str(a.get("first_name") or "") + " " + str(a.get("last_name") or "")).strip()
            out[str(a.get("username") or "")] = {
                "name": nm or str(a.get("username") or ""),
                "username": a.get("username") or "",
                "status": a.get("status") or "",
                "subject": a.get("keycloak_subject") or "",
                "mobile": a.get("mobile") or "",
            }
    except Exception:
        pass
    return out


def cc_advisor_arm_map(data, staff: dict | None = None) -> dict:
    """ARM owner id -> advisor display name (for visit assignments).

    ``staff`` may be passed to reuse an already-built ``cc_staff_directory`` so
    the advisor table is loaded only once per snapshot. All owner links are
    fetched in one query instead of one engine transaction per advisor.
    """
    out = {}
    try:
        if data.engine is None:
            return out
        staff = cc_staff_directory(data) if staff is None else staff
        if not staff:
            return out
        data.ensure_schema()
        with data.engine.begin() as conn:
            links = {str(r[0]): r[1] for r in conn.execute(
                select(owner_links.c.subject_hash, owner_links.c.arm_owner_id)
                .where(owner_links.c.panel == "advisor")).fetchall()}
        for st in staff.values():
            subj = st.get("subject") or ""
            if not subj:
                continue
            owner = links.get(subject_hash(subj))
            if owner:
                out[int(owner)] = {"name": st["name"], "username": st.get("username") or ""}
    except Exception:
        pass
    return out


def cc_all_notes(data) -> list:
    if data.engine is None:
        return []
    try:
        from sqlalchemy import select as _sel
        from ai_chat.core.ai_chat_crm_advisor_work import AdvisorWorkRepository as _WR, notes_table as _nt
        _WR(data.engine).ensure_schema()
        with data.engine.begin() as conn:
            rows = conn.execute(_sel(_nt).order_by(_nt.c.id.desc()).limit(2000)).mappings().all()
        return [{"id": r["id"], "advisor_subject": r["advisor_subject"],
                 "customer_ref": r["customer_ref"], "kind": r["kind"],
                 "body": r["body"], "next_followup_at": r["next_followup_at"],
                 "created_at": r["created_at"]} for r in rows]
    except Exception:
        return []


def _cc_clean_note_body(body: str) -> tuple:
    text = str(body or "").strip()
    m = re.match(r"^\[(call|visit|negotiation|deal)\]\s*(.*)$", text, re.S)
    if m:
        rest = re.sub(r"^\[id:[^\]]+\]\s*", "", m.group(2).strip())
        return _fa_from_map(OUTCOME_FA, m.group(1), "یادداشت"), rest
    return None, text


def cc_visit_cards(db, visits):
    codes = {str(v.get("property_code") or "") for v in visits}
    codes.update(str(p.get("code") or "") for v in visits
                 for p in (v.get("properties") or []) if isinstance(p, dict))
    codes.discard("")
    return cc_cards_map(db, codes)[0]


def cc_cards_map(db, codes=None) -> tuple:
    cards: dict = {}
    if (codes is not None and not codes) or not _cc_has_table(db, "chat_property_cards"):
        return cards, set()
    # Rank narrow rows before reading the potentially large JSON payload.
    # Preserve the last inserted card when timestamps tie, plus legacy
    # rows whose code is only available in the JSON.
    args = [_WS]
    condition = ""
    if codes is not None and len(codes) <= 900:
        condition = f" AND (property_code IN ({_qmark(codes)}) OR property_code='')"
        args.extend(codes)
    for r in db.execute(
            "WITH ranked AS (SELECT rowid AS rid, property_code, sent_at, "
            "ROW_NUMBER() OVER (PARTITION BY property_code ORDER BY sent_at DESC, rowid DESC) AS pos "
            "FROM chat_property_cards WHERE workspace=?" + condition + ") "
            "SELECT c.property_code, c.card_json FROM ranked r "
            "JOIN chat_property_cards c ON c.rowid=r.rid "
            "WHERE r.pos=1 OR r.property_code='' ORDER BY r.sent_at, r.rid", args):
        card = _loads(r[1], {}) or {}
        code = str(r[0] or card.get("code") or "")
        if not code or (codes is not None and code not in codes):
            continue
        images = card.get("images") or []
        price = card.get("price")
        space = card.get("space")
        cards[code] = {
            "code": code,
            "title": str(card.get("title") or "فایل ملکی").strip(),
            "area": str(card.get("area_name") or card.get("area") or "").strip(),
            "price": price,
            "price_text": cc_toman(price) or (str(card.get("price_text") or "").strip() or "قیمت ثبت نشده"),
            "image": images[0] if images else None,
            "images": [str(x) for x in images if str(x or "").strip()][:12],
            "rooms": card.get("rooms"),
            "space": space,
            "space_text": _measure_range(space, space) or (str(card.get("space_text") or "").strip() or None),
            "build_type": card.get("build_type") or "",
            "floor_text": card.get("floor_text") or "",
        }
    liked = set()
    if codes is None and _cc_has_table(db, "chat_property_likes"):
        for r in db.execute("SELECT DISTINCT property_code FROM chat_property_likes WHERE workspace=?", (_WS,)):
            liked.add(str(r[0]))
    return cards, liked


def _budget_bucket(lo, hi) -> str:
    try:
        a = float(lo or 0)
    except (TypeError, ValueError):
        a = 0.0
    try:
        b = float(hi or 0)
    except (TypeError, ValueError):
        b = 0.0
    value = b if b > 0 else a
    if value <= 0:
        return "ثبت نشده"
    if value < 5e9:
        return "زیر ۵ میلیارد تومان"
    if value < 1e10:
        return "۵ تا ۱۰ میلیارد تومان"
    if value < 2e10:
        return "۱۰ تا ۲۰ میلیارد تومان"
    if value < 4e10:
        return "۲۰ تا ۴۰ میلیارد تومان"
    if value < 7e10:
        return "۴۰ تا ۷۰ میلیارد تومان"
    return "۷۰ میلیارد تومان و بیشتر"


def _area_bucket(lo, hi) -> str:
    try:
        a = float(lo or 0)
    except (TypeError, ValueError):
        a = 0.0
    try:
        b = float(hi or 0)
    except (TypeError, ValueError):
        b = 0.0
    value = b if b > 0 else a
    if value <= 0:
        return "ثبت نشده"
    if value < 80:
        return "زیر ۸۰ متر"
    if value < 120:
        return "۸۰ تا ۱۲۰ متر"
    if value < 160:
        return "۱۲۰ تا ۱۶۰ متر"
    if value < 200:
        return "۱۶۰ تا ۲۰۰ متر"
    return "۲۰۰ متر و بیشتر"


def cc_enrich_demands(data, db, items, directory, cards, notes, assignments, staff, area_names) -> list:
    latest_note: dict = {}
    for n in notes:
        cid = n.get("customer_ref") or ""
        if cid and cid not in latest_note:
            latest_note[cid] = n
    visits_by_customer: dict = {}
    if _cc_has_table(db, "chat_central_visits"):
        for r in db.execute(
                "SELECT customer_id, COUNT(*) FROM chat_central_visits WHERE workspace=? GROUP BY customer_id",
                (_WS,)):
            visits_by_customer[str(r[0])] = int(r[1])
    dup_counts: dict = {}
    prepared = []
    for it in items or []:
        cid = str(it.get("customer_id") or "")
        req = it.get("requirements") or {}
        tx = req.get("transaction")
        pt = req.get("property_type")
        area_ids = [str(a) for a in (req.get("area_ids") or [])]
        key = (cid, str(tx or ""), str(pt or ""), tuple(sorted(area_ids)),
               str(req.get("budget_min") or ""), str(req.get("budget_max") or ""),
               str(req.get("area_min") or ""), str(req.get("area_max") or ""),
               str(req.get("rooms_min") or ""), str(req.get("rooms_max") or ""))
        dup_counts[key] = dup_counts.get(key, 0) + 1
        prepared.append((it, cid, req, tx, pt, area_ids, key))
    out = []
    for it, cid, req, tx, pt, area_ids, key in prepared:
        info = directory.get(cid) or {
            "customer_code": cc_short_code("م", cid), "display_name": "مشتری ناشناس " + cc_short_code("م", cid),
            "name": None, "phone": None, "phone_status": "not_recorded"}
        names = [area_names.get(a) for a in area_ids]
        names = [n for n in names if n]
        if names:
            areas_text = "، ".join(names)
        elif req.get("whole_city"):
            areas_text = "کل شهر تبریز"
        else:
            areas_text = "ثبت نشده"
        tx_fa = _fa_from_map(TRANSACTION_FA, tx)
        pt_fa = _fa_from_map(PROPERTY_TYPE_FA, pt)
        budget_text = cc_toman_range(req.get("budget_min"), req.get("budget_max"))
        area_text = _measure_range(req.get("area_min"), req.get("area_max"))
        rooms_text = _measure_range(req.get("rooms_min"), req.get("rooms_max"), "اتاق")
        if rooms_text:
            rooms_text = rooms_text.replace("متر", "اتاق")
        amenities = []
        for k, label in AMENITY_FA.items():
            v = req.get(k)
            if v is True or (isinstance(v, str) and v.lower() in ("true", "1", "yes")):
                amenities.append(label)
        missing = []
        if tx in (None, ""):
            missing.append("نوع معامله")
        if pt in (None, ""):
            missing.append("نوع ملک")
        if not budget_text:
            missing.append("بودجه")
        if not names and not req.get("whole_city"):
            missing.append("محله")
        if not area_text:
            missing.append("متراژ")
        codes = [str(c) for c in (it.get("suggested_codes") or [])]
        card_list = [dict(cards[c], likes=1) for c in codes if c in cards]
        for c in codes:
            if c not in cards:
                card_list.append({"code": c, "title": "فایل ملکی " + _fa(c), "area": "",
                                  "price": None, "price_text": "قیمت ثبت نشده", "image": None})
        asg = assignments.get(cid)
        advisor_name = None
        if asg:
            st = staff.get(str(asg.get("advisor_username") or ""))
            advisor_name = st["name"] if st else (asg.get("advisor_username") or None)
        note = latest_note.get(cid)
        updated = float(it.get("updated_at") or 0)
        if note and float(note.get("created_at") or 0) >= updated:
            followup_fa = "پیگیری‌شده"
        elif asg:
            followup_fa = "در انتظار پیگیری"
        else:
            followup_fa = "بدون مسئول"
        parts = []
        if tx_fa != "نامشخص" or pt_fa != "نامشخص":
            parts.append(f"{tx_fa} {pt_fa}".strip())
        if areas_text != "ثبت نشده":
            parts.append("در " + areas_text)
        if budget_text:
            parts.append("بودجه " + budget_text)
        if area_text:
            parts.append("متراژ " + area_text)
        summary = " · ".join(parts) if parts else "جزئیات نیاز ثبت نشده است"
        out.append({
            "demand_code": cc_short_code("ت", it.get("conversation_id"), it.get("updated_at")),
            "conversation_id": it.get("conversation_id"),
            "customer_id": cid,
            "customer_code": info["customer_code"],
            "customer_label": info["display_name"],
            "customer_name": info.get("name"),
            "phone": info.get("phone"),
            "phone_status": info.get("phone_status"),
            "transaction": tx, "transaction_fa": tx_fa,
            "property_type": pt, "property_type_fa": pt_fa,
            "areas": names, "areas_text": areas_text,
            "budget_min": req.get("budget_min"), "budget_max": req.get("budget_max"),
            "budget_text": budget_text or "ثبت نشده",
            "area_min": req.get("area_min"), "area_max": req.get("area_max"),
            "area_text": area_text or "ثبت نشده",
            "rooms_text": rooms_text or "ثبت نشده",
            "amenities": amenities, "amenities_text": "، ".join(amenities) if amenities else "ثبت نشده",
            "summary": summary,
            "is_complete": not missing,
            "missing_fields": missing,
            "completeness_fa": "کامل" if not missing else ("ناقص — کم: " + "، ".join(missing)),
            "has_matching_files": bool(codes),
            "suggested_count": len(codes),
            "suggested_cards": card_list[:12],
            "possible_duplicate": dup_counts.get(key, 0) > 1,
            "duplicate_hint": "تقاضای مشابه دیگر برای همین مشتری وجود دارد" if dup_counts.get(key, 0) > 1 else None,
            "status_fa": "دارای فایل مناسب" if codes else "بدون فایل مناسب",
            "followup_status_fa": followup_fa,
            "assigned_to": advisor_name,
            "outcome_fa": _fa_from_map(OUTCOME_FA, it.get("outcome"), "نتیجه ثبت نشده"),
            "visits_count": visits_by_customer.get(cid, 0),
            "budget_bucket": _budget_bucket(req.get("budget_min"), req.get("budget_max")),
            "area_bucket": _area_bucket(req.get("area_min"), req.get("area_max")),
            "updated_at": it.get("updated_at"),
            "created_at": it.get("created_at"),
        })
    return out


def cc_visit_schedules(data) -> dict:
    """visit_id -> {scheduled_at, note} from the panel-side schedule table (if present)."""
    if data.engine is None:
        return {}
    try:
        from sqlalchemy import text as _text
        with data.engine.begin() as conn:
            rows = conn.execute(_text(
                "SELECT visit_id, scheduled_at, note FROM ai_chat_crm_visit_schedules"
            )).mappings().all()
        return {str(r["visit_id"]): {"scheduled_at": int(r["scheduled_at"] or 0),
                                     "note": r["note"] or ""} for r in rows}
    except Exception:
        return {}


def cc_enrich_visits(data, db, items, directory, cards, notes, staff, arm_map, schedules=None) -> list:
    result_notes: dict = {}
    visit_notes: dict = {}
    for n in notes:
        cid = n.get("customer_ref") or ""
        if n.get("kind") == "visit_result" or str(n.get("body") or "").startswith("[visit]"):
            _vm = re.match(r"^\[(?:call|visit|negotiation|deal)\]\s*\[id:([^\]]+)\]", str(n.get("body") or ""))
            if _vm:
                key = (cid, _vm.group(1).strip())
                if key not in visit_notes:
                    visit_notes[key] = n
            elif cid and cid not in result_notes:
                result_notes[cid] = n
    out = []
    for v in items or []:
        vid = str(v.get("visit_id") or "")
        cid = str(v.get("customer_id") or "")
        info = directory.get(cid) or {
            "customer_code": cc_short_code("م", cid), "display_name": "مشتری ناشناس " + cc_short_code("م", cid),
            "name": None, "phone": None, "phone_status": "not_recorded"}
        raw_status = str(v.get("request_status") or v.get("status") or "")
        code = str(v.get("property_code") or "")
        props = v.get("properties") or []
        if not code and props and isinstance(props[0], dict):
            code = str(props[0].get("code") or "")
        card = cards.get(code) or {}
        first = props[0] if props and isinstance(props[0], dict) else {}
        title = card.get("title") or first.get("title") or "فایل ملکی"
        area = card.get("area") or first.get("area_name") or first.get("area") or ""
        price = card.get("price") or first.get("price")
        price_text = card.get("price_text") or cc_toman(price) or (str(first.get("price_text") or "") or "قیمت ثبت نشده")
        image = card.get("image")
        if not image:
            imgs = first.get("images") or []
            image = imgs[0] if imgs else None
        asg = v.get("assignment") or {}
        owner_id = asg.get("owner_id")
        owner_label = None
        if owner_id is not None:
            arm = arm_map.get(int(owner_id))
            owner_label = arm["name"] if arm else None
        note = visit_notes.get((cid, vid))
        if note is None:
            _legacy = result_notes.get(cid)
            if _legacy is not None and float(_legacy.get("created_at") or 0) >= float(v.get("created_at") or 0) - 5:
                note = _legacy
        outcome_label, outcome_body = (None, None)
        completed_at = v.get("completed_at")
        if note:
            outcome_label, outcome_body = _cc_clean_note_body(note.get("body"))
            outcome_label = outcome_label or "نتیجه بازدید"
            if raw_status not in ("cancelled", "rejected", "failed", "expired"):
                raw_status = "completed"
                if not completed_at:
                    completed_at = note.get("created_at")
        sch = (schedules or {}).get(vid) or {}
        out.append({
            "visit_code": cc_short_code("ب", vid),
            "visit_id": vid,
            "customer_id": cid,
            "customer_label": info["display_name"],
            "customer_code": info["customer_code"],
            "phone": info.get("phone"),
            "phone_status": info.get("phone_status"),
            "property_code": code,
            "property_title": title,
            "property_area": area or "منطقه نامشخص",
            "property_price_text": price_text,
            "property_image": image,
            "status": raw_status,
            "status_fa": _fa_from_map(VISIT_STATUS_FA, raw_status, "نامشخص"),
            "requested_at": v.get("created_at"),
            "scheduled_at": sch.get("scheduled_at") or None,
            "schedule_note": sch.get("note") or "",
            "completed_at": completed_at,
            "owner_label": owner_label or "تخصیص نیافته",
            "owner_id": owner_id,
            "assigned_tenant_id": v.get("advisor_tenant_id"),
            "result_fa": outcome_label if outcome_label else "نتیجه ثبت نشده",
            "result_body": outcome_body or "",
            "next_followup_at": (note.get("next_followup_at") if note else 0) or 0,
            "assignable": raw_status in ("pending_assignment", "pending", ""),
            "completable": raw_status == "assigned",
        })
    return out


def _percent(part, whole):
    if not whole:
        return None
    return round(100.0 * part / whole, 1)


def cc_market_from_demands(demands: list) -> dict:
    def _agg(field_getter, skip_missing=True):
        buckets: dict = {}
        for d in demands:
            labels = field_getter(d)
            if isinstance(labels, str):
                labels = [labels]
            for label in labels or []:
                if skip_missing and label in (None, "", "ثبت نشده", "نامشخص"):
                    continue
                b = buckets.setdefault(label, {"label": label, "demands": 0, "customers": set()})
                b["demands"] += 1
                b["customers"].add(d["customer_id"])
        rows = []
        for b in buckets.values():
            rows.append({"label": b["label"], "demands": b["demands"],
                         "customers": len(b["customers"])})
        rows.sort(key=lambda x: (-x["demands"], -x["customers"]))
        total = max(sum(r["demands"] for r in rows), 1)
        for r in rows:
            r["percent"] = round(100.0 * r["demands"] / total, 1)
        return rows

    unique_customers = len({d["customer_id"] for d in demands})
    without = [d for d in demands if not d["has_matching_files"]]
    without_customers = len({d["customer_id"] for d in without})
    clusters: dict = {}
    for d in without:
        key = (d["areas_text"], d["budget_bucket"], d["area_bucket"],
               d["property_type_fa"], d["transaction_fa"])
        c = clusters.setdefault(key, {
            "areas_text": d["areas_text"], "budget_bucket": d["budget_bucket"],
            "area_bucket": d["area_bucket"], "property_type_fa": d["property_type_fa"],
            "transaction_fa": d["transaction_fa"], "demands": 0, "customers": set(),
            "demand_codes": [], "sample_customers": [],
        })
        c["demands"] += 1
        c["customers"].add(d["customer_id"])
        c["demand_codes"].append(d["demand_code"])
        if d["customer_label"] not in c["sample_customers"] and len(c["sample_customers"]) < 4:
            c["sample_customers"].append(d["customer_label"])
    opportunities = []
    for c in clusters.values():
        c["customer_count"] = len(c["customers"])
        c.pop("customers", None)
        need = f"{c['transaction_fa']} {c['property_type_fa']} در {c['areas_text']}".replace("نامشخص ", "")
        c["need_text"] = (need + f" · بودجه {c['budget_bucket']} · متراژ {c['area_bucket']}")
        opportunities.append(c)
    opportunities.sort(key=lambda x: (-x["customer_count"], -x["demands"]))
    intersections: dict = {}
    for d in demands:
        key = (d["areas_text"], d["budget_bucket"], d["area_bucket"])
        b = intersections.setdefault(key, {"areas_text": key[0], "budget_bucket": key[1],
                                           "area_bucket": key[2], "demands": 0, "customers": set(),
                                           "without_files": 0})
        b["demands"] += 1
        b["customers"].add(d["customer_id"])
        if not d["has_matching_files"]:
            b["without_files"] += 1
    inter_rows = []
    for b in intersections.values():
        b["customer_count"] = len(b.pop("customers"))
        b["label"] = f"{b['areas_text']} · {b['budget_bucket']} · {b['area_bucket']}"
        inter_rows.append(b)
    inter_rows.sort(key=lambda x: (-x["customer_count"], -x["demands"]))
    return {
        "total_demands": len(demands),
        "unique_customers": unique_customers,
        "without_files": len(without),
        "without_files_customers": without_customers,
        "complete_demands": sum(1 for d in demands if d["is_complete"]),
        "incomplete_demands": sum(1 for d in demands if not d["is_complete"]),
        "areas": _agg(lambda d: d["areas"]),
        "property_types": _agg(lambda d: d["property_type_fa"]),
        "transactions": _agg(lambda d: d["transaction_fa"]),
        "budgets": _agg(lambda d: d["budget_bucket"]),
        "area_ranges": _agg(lambda d: d["area_bucket"]),
        "rooms": _agg(lambda d: d["rooms_text"]),
        "amenities": _agg(lambda d: d["amenities"], skip_missing=True),
        "amenities_available": any(d["amenities"] for d in demands),
        "intersections": inter_rows[:12],
        "opportunities": opportunities[:12],
        "supply": {"available": False,
                   "note": "داده عرضه مستقل (کل فایل‌های موجود بازار) در این سامانه ثبت نمی‌شود؛ مقایسه عرضه و تقاضا با داده معتبر در دسترس نیست."},
    }


def cc_latest_demand_visit(db, customer_ids) -> tuple[dict, dict]:
    """PERF: bulk replacement for per-customer latest-demand/visit N+1 loops.

    Returns ``(customer_id -> requirements_json, customer_id -> visit_row)``,
    keeping the first row seen on timestamp ties to match the original
    ``ORDER BY ... DESC LIMIT 1`` over SQLite's scan order.
    """
    ids = [c for c in dict.fromkeys(customer_ids) if c is not None]
    demand: dict = {}
    visit: dict = {}
    for start in range(0, len(ids), _IN_CHUNK):
        chunk = ids[start:start + _IN_CHUNK]
        ph = _qmark(chunk)
        for r in db.execute(
                f"SELECT c.customer_id,a.requirements,a.updated_at FROM chat_central_cases a "
                f"JOIN chat_conversations c ON c.id=a.conversation_id "
                f"WHERE c.workspace=? AND c.customer_id IN ({ph})", (_WS, *chunk)):
            ts = float(r["updated_at"] or 0)
            prev = demand.get(r["customer_id"])
            if prev is None or ts > prev[0]:
                demand[r["customer_id"]] = (ts, r["requirements"])
        for r in db.execute(
                f"SELECT customer_id,id,property_code,status,created_at FROM chat_central_visits "
                f"WHERE workspace=? AND customer_id IN ({ph})", (_WS, *chunk)):
            ts = float(r["created_at"] or 0)
            prev = visit.get(r["customer_id"])
            if prev is None or ts > prev["created_at"]:
                visit[r["customer_id"]] = {**dict(r), "created_at": ts}
    return ({cid: v[1] for cid, v in demand.items()}, visit)


def cc_parse_range(range_key, date_from="", date_to="", now=None) -> dict:
    now = time.time() if now is None else float(now)
    key = str(range_key or "all").strip().lower()
    if key not in ("today", "yesterday", "7d", "30d", "all", "custom"):
        key = "all"
    today_start = (int((now + _IRAN_OFFSET) // 86400) * 86400) - _IRAN_OFFSET
    start = end = None
    label = "کل دوره"
    if key == "today":
        start, end, label = float(today_start), None, "امروز"
    elif key == "yesterday":
        start, end, label = float(today_start - 86400), float(today_start), "دیروز"
    elif key == "7d":
        start, label = float(today_start - 6 * 86400), "۷ روز اخیر"
    elif key == "30d":
        start, label = float(today_start - 29 * 86400), "۳۰ روز اخیر"
    elif key == "custom":
        def _parse(s, end_day=False):
            try:
                from datetime import datetime, timezone
                d = datetime.strptime(str(s), "%Y-%m-%d").replace(tzinfo=timezone.utc)
                ts = d.timestamp() - _IRAN_OFFSET
                return ts + (86400 if end_day else 0)
            except Exception:
                return None
        start = _parse(date_from)
        end = _parse(date_to, True)
        label = "بازه دلخواه"
        if start is None and end is None:
            key, label = "all", "کل دوره"
    return {"key": key, "start": start, "end": end, "label": label, "now": now}


def _in_range(ts, start, end) -> bool:
    try:
        v = float(ts or 0)
    except (TypeError, ValueError):
        return False
    if start is not None and v < start:
        return False
    if end is not None and v >= end:
        return False
    return True


def _trend_buckets(rng) -> list:
    now = rng["now"]
    today_start = (int((now + _IRAN_OFFSET) // 86400) * 86400) - _IRAN_OFFSET
    start, end = rng["start"], rng["end"]
    if rng["key"] in ("today", "yesterday") and start is not None:
        base = start
        return [(base + i * 3 * 3600, base + (i + 1) * 3 * 3600) for i in range(8)]
    if start is None:
        start = today_start - 29 * 86400
    if end is None:
        end = today_start + 86400
    days = max(int((end - start) // 86400), 1)
    if days > 60:
        step = 7 if days <= 240 else 30
        buckets = []
        cur = start
        while cur < end:
            buckets.append((cur, cur + step * 86400))
            cur += step * 86400
        return buckets
    return [(start + i * 86400, start + (i + 1) * 86400) for i in range(days)]


def _bucket_label(ts, hourly=False) -> str:
    from datetime import datetime, timezone, timedelta
    dt = datetime.fromtimestamp(float(ts) + _IRAN_OFFSET, tz=timezone.utc)
    if hourly:
        return _fa(f"{dt.hour:02d}:{dt.minute:02d}")
    return _fa(f"{dt.month}/{dt.day}")


def cc_build_properties(db, conv_customer: dict, consented: set, cards: dict) -> list:
    stats: dict = {}
    def _bump(code, key):
        code = str(code or "")
        if not code:
            return
        s = stats.setdefault(code, {"code": code, "suggested": 0, "seen": 0, "liked": 0, "customers": set()})
        s[key] += 1
    if _cc_has_table(db, "chat_central_suggestions"):
        for r in db.execute("SELECT conversation_id, property_code FROM chat_central_suggestions"):
            cid = conv_customer.get(str(r[0]))
            if cid in consented:
                _bump(r[1], "suggested")
                stats[str(r[1])]["customers"].add(cid)
    if _cc_has_table(db, "chat_property_cards"):
        for r in db.execute("SELECT conversation_id, property_code FROM chat_property_cards WHERE workspace=?", (_WS,)):
            cid = conv_customer.get(str(r[0]))
            if cid in consented:
                _bump(r[1], "seen")
    if _cc_has_table(db, "chat_property_likes"):
        for r in db.execute("SELECT conversation_id, property_code FROM chat_property_likes WHERE workspace=?", (_WS,)):
            cid = conv_customer.get(str(r[0]))
            if cid in consented:
                _bump(r[1], "liked")
    out = []
    for s in stats.values():
        card = cards.get(s["code"]) or {}
        out.append({
            "property_code": s["code"],
            "title": card.get("title") or "فایل ملکی",
            "area": card.get("area") or "منطقه نامشخص",
            "price_text": card.get("price_text") or "قیمت ثبت نشده",
            "image": card.get("image"),
            "rooms": card.get("rooms"),
            "space_text": card.get("space_text"),
            "suggested": s["suggested"],
            "seen": s["seen"],
            "liked": s["liked"],
            "customers": len(s["customers"]),
        })
    out.sort(key=lambda x: (-x["suggested"], -x["seen"], -x["liked"], x["property_code"]))
    return out


def cc_build_followups(notes: list, directory: dict, staff: dict) -> list:
    # PERF: build the subject -> display-name lookup once instead of scanning
    # the whole staff dict for every note.
    subject_author: dict = {}
    for st in staff.values():
        subject_author.setdefault(st.get("subject"), st["name"])
    out = []
    for n in notes:
        cid = str(n.get("customer_ref") or "")
        info = directory.get(cid) or {}
        subject = str(n.get("advisor_subject") or "")
        author = "سوپرادمین" if subject.startswith("superadmin:") else "مشاور"
        if subject in subject_author:
            author = subject_author[subject]
        kind_fa = _fa_from_map(NOTE_KIND_FA, n.get("kind"), "یادداشت")
        outcome, body = _cc_clean_note_body(n.get("body"))
        if outcome:
            kind_fa = outcome
        nxt = int(n.get("next_followup_at") or 0)
        out.append({
            "id": n.get("id"), "customer_id": cid,
            "customer_label": info.get("display_name") or "مشتری ناشناس",
            "customer_code": info.get("customer_code") or "",
            "phone": info.get("phone"),
            "kind_fa": kind_fa, "body": body or "—",
            "author": author, "next_followup_at": nxt,
            "created_at": n.get("created_at"),
        })
    return out


def cc_build_alerts(active_customers, customers_without_followup, dem_range, visit_range, now) -> list:
    alerts = []
    without = [d for d in dem_range if not d["has_matching_files"]]
    if without:
        cust = len({d["customer_id"] for d in without})
        alerts.append({
            "id": "demands_without_files", "severity": "high", "severity_fa": "بالا",
            "title": "تقاضای بدون فایل مناسب",
            "cause": f"{_fa(len(without))} تقاضا برای {_fa(cust)} مشتری فایل منطبق ندارد",
            "related_page": "opportunities", "related_label": "فرصت‌های بازار",
            "related_ref": "", "customer_label": "", "owner_label": "تیم تأمین فایل",
            "time": max((float(d.get("updated_at") or 0) for d in without), default=0),
            "action_label": "بررسی فرصت‌ها",
        })
    if customers_without_followup:
        alerts.append({
            "id": "customers_without_followup", "severity": "high", "severity_fa": "بالا",
            "title": "مشتریان بدون پیگیری",
            "cause": f"{_fa(len(customers_without_followup))} مشتری بعد از ثبت تقاضا هنوز پیگیری نشده‌اند",
            "related_page": "customers", "related_label": "مشتریان",
            "related_ref": customers_without_followup[0].get("customer_id") or "",
            "customer_label": "، ".join(x["customer_label"] for x in customers_without_followup[:3]),
            "owner_label": "مدیر فروش",
            "time": max((float(x.get("last_demand_at") or 0) for x in customers_without_followup), default=now),
            "action_label": "بررسی مشتریان",
        })
    pending = [v for v in visit_range if v["assignable"]]
    if pending:
        alerts.append({
            "id": "visits_pending_assignment", "severity": "medium", "severity_fa": "متوسط",
            "title": "بازدید در انتظار تخصیص",
            "cause": f"{_fa(len(pending))} درخواست بازدید هنوز به مشاور تخصیص نیافته است",
            "related_page": "visits", "related_label": "بازدیدها",
            "related_ref": pending[0].get("visit_id") or "",
            "customer_label": pending[0].get("customer_label") or "",
            "owner_label": "مدیر بازدید",
            "time": max((float(v.get("requested_at") or 0) for v in pending), default=now),
            "action_label": "بررسی بازدیدها",
        })
    stale = [v for v in visit_range if v["status"] == "assigned" and
             (now - float(v.get("requested_at") or now)) > 3 * 86400 and v["result_fa"] == "نتیجه ثبت نشده"]
    if stale:
        alerts.append({
            "id": "visits_without_result", "severity": "medium", "severity_fa": "متوسط",
            "title": "بازدید تخصیص‌یافته بدون نتیجه",
            "cause": f"{_fa(len(stale))} بازدید بیش از ۳ روز در وضعیت تخصیص‌یافته مانده و نتیجه ثبت نشده است",
            "related_page": "visits", "related_label": "بازدیدها",
            "related_ref": stale[0].get("visit_id") or "",
            "customer_label": stale[0].get("customer_label") or "",
            "owner_label": stale[0].get("owner_label") or "مشاور مسئول",
            "time": max((float(v.get("requested_at") or 0) for v in stale), default=now),
            "action_label": "بررسی بازدیدها",
        })
    incomplete = [d for d in dem_range if not d["is_complete"]]
    if incomplete:
        alerts.append({
            "id": "incomplete_demands", "severity": "low", "severity_fa": "پایین",
            "title": "تقاضاهای ناقص",
            "cause": f"{_fa(len(incomplete))} تقاضا اطلاعات ضروری (محله، بودجه یا متراژ) را کامل ندارد",
            "related_page": "demands", "related_label": "تقاضاها",
            "related_ref": incomplete[0].get("conversation_id") or "",
            "customer_label": incomplete[0].get("customer_label") or "",
            "owner_label": "تیم فروش",
            "time": max((float(d.get("updated_at") or 0) for d in incomplete), default=now),
            "action_label": "بررسی تقاضاها",
        })
    alerts.sort(key=lambda a: ({"high": 0, "medium": 1, "low": 2}.get(a["severity"], 3), -float(a.get("time") or 0)))
    return alerts


_CC_SNAP_CACHE: dict = {}
_CC_SNAP_LOCK = threading.Lock()
_CC_SNAP_VERSION = 0
_CC_SNAP_CACHE_TTL = 0.75  # seconds; bound staleness for concurrent panel requests


def _bump_snapshot_cache() -> None:
    """Invalidate cached command-center snapshots after a panel write."""
    global _CC_SNAP_VERSION
    with _CC_SNAP_LOCK:
        _CC_SNAP_VERSION += 1
        _CC_SNAP_CACHE.clear()


def _cc_fingerprint(data) -> str:
    """Cheap file-identity fingerprint for both SQLite stores."""
    parts = []
    engine_url = getattr(getattr(data.engine, "url", None), "database", None)
    for p in (data.db_path(), engine_url):
        try:
            if p and os.path.isfile(str(p)):
                st = os.stat(str(p))
                parts.extend([str(p), str(st.st_mtime_ns), str(st.st_size)])
                wal = str(p) + "-wal"
                if os.path.isfile(wal):
                    wst = os.stat(wal)
                    parts.extend([str(wst.st_mtime_ns), str(wst.st_size)])
        except OSError:
            pass
    return "|".join(parts)


def cc_snapshot(data, range_key="all", date_from="", date_to="", now=None) -> dict:
    """Cached entry point for the superadmin command-center aggregation.

    Every superadmin read endpoint (overview, sections, market-intelligence,
    funnel, analytics, customer/conversation detail) calls this function, so a
    short-lived cache keyed on both SQLite store fingerprints lets a burst of
    parallel panel requests share one computation. Write methods bump the
    cache version, and file mtimes/sizes guard against external writes.
    """
    now = time.time() if now is None else float(now)
    ttl = _CC_SNAP_CACHE_TTL
    key = None
    if ttl > 0:
        key = (data.db_path(), _cc_fingerprint(data), str(range_key or "all"),
               str(date_from or ""), str(date_to or ""),
               int((now + _IRAN_OFFSET) // 86400), _CC_SNAP_VERSION)
        with _CC_SNAP_LOCK:
            entry = _CC_SNAP_CACHE.get(key)
            if entry and entry[0] > time.monotonic():
                rng = cc_parse_range(range_key, date_from, date_to, now)
                out = dict(entry[1])
                out["generated_at"] = int(now)
                out["range"] = {"key": rng["key"], "label": rng["label"],
                                "from": rng["start"], "to": rng["end"]}
                return out
    result = _cc_snapshot_impl(data, range_key, date_from, date_to, now)
    if key is not None:
        with _CC_SNAP_LOCK:
            if len(_CC_SNAP_CACHE) > 8:
                _CC_SNAP_CACHE.clear()
            _CC_SNAP_CACHE[key] = (time.monotonic() + ttl, result)
    return result


def _cc_snapshot_impl(data, range_key="all", date_from="", date_to="", now=None) -> dict:
    rng = cc_parse_range(range_key, date_from, date_to, now)
    start, end, now = rng["start"], rng["end"], rng["now"]
    base = {"ok": True, "generated_at": int(now),
            "range": {"key": rng["key"], "label": rng["label"],
                      "from": start, "to": end}}
    try:
        db = data._connect()
    except CRMDataUnavailable as exc:
        return {**base, "source": "unavailable", "reason": str(exc),
                "customers": [], "demands": [], "visits": [], "conversations": [],
                "campaigns": [], "properties": [], "followups": [],
                "funnel": {"stages": [], "cohort": 0, "empty": True, "unit": "مشتری یکتا"},
                "market": {"total_demands": 0, "unique_customers": 0, "without_files": 0,
                           "areas": [], "budgets": [], "area_ranges": [], "property_types": [],
                           "transactions": [], "rooms": [], "amenities": [], "amenities_available": False,
                           "intersections": [], "opportunities": [], "supply": {"available": False, "note": "داده در دسترس نیست."}},
                "trend": [], "alerts": [], "recent_activity": [],
                "kpis": {"customers": 0, "new_customers": 0, "conversations": 0, "demands": 0,
                         "demand_customers": 0, "visit_requests": 0, "visits_done": 0,
                         "demands_without_files": 0, "customers_without_followup": 0,
                         "conversion_rate": None, "visit_completion_rate": None},
                "analytics": {"acquisition": [], "behavior": {}, "ai": {"response_time_available": False},
                              "advisors": [], "followups": {}, "messages_available": False,
                              "attribution": {"available": False, "note": "منبع جذب مشتری در CRM ثبت نمی‌شود."}}}
    try:
        consented = set(cc_consented_ids(db))
        # The superadmin command center covers every customer who has ever
        # chatted, not only those who already granted ``advisor_share``
        # (which is only requested on visit/sale submission). Otherwise new
        # users never appear on the dashboard until they request a visit.
        # Consent stays a per-customer flag: it still masks phone numbers in
        # ``cc_directory`` and still gates the manager/advisor CRM panels.
        scoped = {str(r[0]) for r in db.execute(
            "SELECT DISTINCT customer_id FROM chat_conversations "
            "WHERE workspace=? AND customer_id IS NOT NULL", (_WS,))}
        if _cc_has_table(db, "chat_customers"):
            scoped |= {str(r[0]) for r in db.execute("SELECT id FROM chat_customers")}
        directory = cc_directory(data, db, sorted(scoped))
        staff = cc_staff_directory(data)
        arm_map = cc_advisor_arm_map(data, staff)
        notes = cc_all_notes(data)
        assignments = data._customer_assignment_map(sorted(scoped))
        cards, liked_codes = cc_cards_map(db)
        area_names = cc_area_names(data)
        raw_demands = data.demands(subject=None).get("items") or []
        demands = cc_enrich_demands(data, db, raw_demands, directory, cards, notes,
                                    assignments, staff, area_names)
        raw_visits = data.visits(subject=None).get("items") or []
        visit_schedules = cc_visit_schedules(data)
        visits = cc_enrich_visits(data, db, raw_visits, directory, cards, notes, staff, arm_map, visit_schedules)
        all_convs = [dict(r) for r in db.execute(
            "SELECT c.id,c.customer_id,c.created_at,c.session_id,a.outcome FROM chat_conversations c "
            "LEFT JOIN chat_central_cases a ON a.conversation_id=c.id "
            "WHERE c.workspace=? AND c.customer_id IS NOT NULL ORDER BY c.created_at DESC", (_WS,))]
        all_convs = [c for c in all_convs if str(c["customer_id"]) in scoped]
        conv_customer = {str(c["id"]): str(c["customer_id"]) for c in all_convs}
        conv_msg_stats: dict = {}
        session_msg_stats: dict = {}
        has_conv_messages = _cc_has_table(db, "chat_messages")
        has_sessions = _cc_has_table(db, "sessions")
        messages_available = has_conv_messages or has_sessions
        if has_conv_messages:
            try:
                # Aggregate in SQLite instead of pulling every message into
                # Python on each superadmin request.
                for r in db.execute(
                        "SELECT m.conversation_id, COUNT(*) AS c, "
                        "SUM(CASE WHEN m.role='user' THEN 1 ELSE 0 END) AS u, "
                        "SUM(CASE WHEN m.role IN ('assistant','ai','bot') THEN 1 ELSE 0 END) AS a, "
                        "(SELECT m2.role FROM chat_messages m2 "
                        " WHERE m2.conversation_id=m.conversation_id "
                        " ORDER BY m2.seq DESC, m2.created_at DESC LIMIT 1) AS last_role "
                        "FROM chat_messages m GROUP BY m.conversation_id"):
                    conv_msg_stats[str(r[0] or "")] = {
                        "count": int(r[1] or 0), "user": int(r[2] or 0),
                        "assistant": int(r[3] or 0), "last_role": r[4],
                    }
            except Exception:
                conv_msg_stats = {}
        if has_sessions:
            # Only load legacy sessions referenced by the conversations we are
            # rendering; the table can contain every anonymous chat ever seen.
            session_ids = [str(c["session_id"]) for c in all_convs if c.get("session_id")]
            if session_ids:
                ph = _qmark(session_ids)
                for r in db.execute(
                        f"SELECT id,messages FROM sessions WHERE id IN ({ph})", tuple(session_ids)):
                    raw = _loads(r[1], []) or []
                    if not isinstance(raw, list):
                        raw = []
                    roles = [m.get("role") for m in raw if isinstance(m, dict)]
                    last = raw[-1] if raw and isinstance(raw[-1], dict) else None
                    session_msg_stats[str(r[0])] = {
                        "count": len(raw),
                        "user": sum(1 for x in roles if x == "user"),
                        "assistant": sum(1 for x in roles if x in ("assistant", "ai", "bot")),
                        "last_role": last.get("role") if last else None,
                    }

        def _conv_ms(conv_row):
            """Message stats per conversation: persistent chat_messages first, legacy session fallback."""
            cms = conv_msg_stats.get(str(conv_row.get("id") or ""))
            if cms and cms.get("count"):
                return cms
            return session_msg_stats.get(str(conv_row.get("session_id") or ""), {})
        conv_range = [c for c in all_convs if _in_range(c["created_at"], start, end)]
        dem_range = [d for d in demands if _in_range(d.get("updated_at") or d.get("created_at"), start, end)]
        visit_range = [v for v in visits if _in_range(v.get("requested_at"), start, end)]
        active_customers = sorted({str(c["customer_id"]) for c in conv_range})
        active_set = set(active_customers)
        first_conv: dict = {}
        convs_by_customer: dict = {}
        for c in all_convs:
            cid = str(c["customer_id"])
            convs_by_customer.setdefault(cid, []).append(c)
            ts = float(c["created_at"] or 0)
            if cid not in first_conv or ts < first_conv[cid]:
                first_conv[cid] = ts
        demands_by_customer: dict = {}
        for d in demands:
            demands_by_customer.setdefault(str(d["customer_id"]), []).append(d)
        visits_by_customer: dict = {}
        for v in visits:
            visits_by_customer.setdefault(str(v["customer_id"]), []).append(v)
        latest_note: dict = {}
        notes_by_customer: dict = {}
        for n in notes:
            cid = str(n.get("customer_ref") or "")
            if cid in scoped:
                notes_by_customer.setdefault(cid, []).append(n)
                if cid not in latest_note:
                    latest_note[cid] = n
        customers_out = []
        for cid in sorted(scoped):
            info = directory.get(cid) or {}
            cl = convs_by_customer.get(cid, [])
            dl = sorted(demands_by_customer.get(cid, []), key=lambda x: float(x.get("updated_at") or 0), reverse=True)
            vl = visits_by_customer.get(cid, [])
            nl = notes_by_customer.get(cid, [])
            asg = assignments.get(cid)
            advisor_name = None
            if asg:
                st = staff.get(str(asg.get("advisor_username") or ""))
                advisor_name = st["name"] if st else (asg.get("advisor_username") or None)
            last_activity = max([float(c.get("created_at") or 0) for c in cl] +
                                [float(d.get("updated_at") or 0) for d in dl] +
                                [float(v.get("requested_at") or 0) for v in vl] +
                                [float(n.get("created_at") or 0) for n in nl] + [0])
            if vl:
                status_fa = "دارای بازدید"
            elif nl:
                status_fa = "پیگیری‌شده"
            elif asg:
                status_fa = "در حال پیگیری"
            else:
                status_fa = "بدون پیگیری"
            primary = dl[0] if dl else None
            customers_out.append({
                "customer_id": cid,
                "customer_code": info.get("customer_code") or cc_short_code("م", cid),
                "customer_label": info.get("display_name") or ("مشتری ناشناس " + cc_short_code("م", cid)),
                "customer_name": info.get("name"),
                "phone": info.get("phone"),
                "phone_status": info.get("phone_status") or "not_recorded",
                "primary_need": primary["summary"] if primary else "تقاضایی ثبت نشده است",
                "budget_text": primary["budget_text"] if primary else "ثبت نشده",
                "areas_text": primary["areas_text"] if primary else "ثبت نشده",
                "conversations": len(cl),
                "demands": len(dl),
                "visits": len(vl),
                "status_fa": status_fa,
                "assigned_to": advisor_name or "تخصیص نیافته",
                "advisor_username": (asg or {}).get("advisor_username") or "",
                "last_conversation_at": max([float(c.get("created_at") or 0) for c in cl], default=None),
                "last_activity_at": last_activity or None,
                "is_active_in_range": cid in active_set,
            })
        customers_out.sort(key=lambda x: -(float(x.get("last_activity_at") or 0)))
        # conversations list (latest 300) enriched
        demand_by_conv = {str(d.get("conversation_id")): d for d in demands}
        conversations_out = []
        for c in all_convs[:300]:
            cid = str(c["customer_id"])
            info = directory.get(cid) or {}
            ms = _conv_ms(c)
            d = demand_by_conv.get(str(c["id"]))
            outcome = c.get("outcome")
            conversations_out.append({
                "conversation_id": c["id"],
                "conversation_code": cc_short_code("گ", c["id"]),
                "customer_id": cid,
                "customer_label": info.get("display_name") or ("مشتری ناشناس " + cc_short_code("م", cid)),
                "customer_code": info.get("customer_code") or "",
                "phone": info.get("phone"),
                "created_at": c.get("created_at"),
                "in_range": _in_range(c.get("created_at"), start, end),
                "message_count": ms.get("count") if messages_available else None,
                "messages_available": messages_available,
                "unanswered": ms.get("last_role") == "user",
                "topic": d["summary"] if d else "نیاز استخراج نشده است",
                "requirements_summary": d["summary"] if d else None,
                "has_requirements": bool(d),
                "suggested_count": d["suggested_count"] if d else 0,
                "has_matching_files": bool(d and d["has_matching_files"]),
                "suggested_cards": d["suggested_cards"] if d else [],
                "outcome_fa": _fa_from_map(OUTCOME_FA, outcome, "نتیجه ثبت نشده"),
                "visit_count": len(visits_by_customer.get(cid, [])),
            })
        properties = cc_build_properties(db, conv_customer, scoped, cards)
        followups = cc_build_followups(notes, directory, staff)
        campaigns = []
        try:
            for c in data.list_campaigns().get("items") or []:
                campaigns.append({"slug": c.get("slug"), "title": c.get("title") or c.get("slug"),
                                  "code": c.get("code") or "", "created_by": c.get("created_by") or "",
                                  "created_at": c.get("created_at"),
                                  "link": data.campaign_link(str(c.get("slug") or ""))})
        except Exception:
            campaigns = []
        # ---- funnel: one unit (unique customers), cohort by first conversation ----
        cohort = set(scoped) if rng["key"] == "all" else {
            cid for cid in scoped if cid in first_conv and _in_range(first_conv[cid], start, end)}
        started = {cid for cid in cohort if any(
            (_conv_ms(c).get("count") or 0) > 0
            for c in convs_by_customer.get(cid, []))}
        need = {cid for cid in cohort if demands_by_customer.get(cid)}
        intro = {cid for cid in cohort if any(d["has_matching_files"] for d in demands_by_customer.get(cid, []))}
        visit_req = {cid for cid in cohort if visits_by_customer.get(cid)}
        visit_done = {cid for cid in cohort if any(
            v["status"] in ("completed", "done") for v in visits_by_customer.get(cid, []))}
        neg_customers, deal_customers = set(), set()
        for n in notes:
            cid = str(n.get("customer_ref") or "")
            body = str(n.get("body") or "")
            if cid in cohort:
                if body.startswith("[negotiation]"):
                    neg_customers.add(cid)
                if body.startswith("[deal]"):
                    deal_customers.add(cid)
        for d in demands:
            cid = str(d["customer_id"])
            if cid in cohort:
                if str(d.get("outcome") or "").lower() == "negotiation":
                    neg_customers.add(cid)
                if str(d.get("outcome") or "").lower() == "deal":
                    deal_customers.add(cid)
        stage_defs = [
            ("entry", "ورود مشتری", cohort),
            ("conversation", "شروع گفتگو", started),
            ("need", "شناسایی نیاز", need),
            ("property_intro", "معرفی ملک", intro),
            ("visit_request", "درخواست بازدید", visit_req),
            ("visit_done", "بازدید انجام‌شده", visit_done),
            ("negotiation", "مذاکره", neg_customers),
            ("deal", "معامله", deal_customers),
        ]
        entry_n = len(cohort)
        stages = []
        prev_n = None
        for key, label, group in stage_defs:
            n = len(group)
            drop = (prev_n - n) if prev_n is not None else 0
            if prev_n is None:
                drop_rate = None
            elif prev_n == 0:
                drop_rate = None
            else:
                drop_rate = round(100.0 * max(drop, 0) / prev_n, 1)
            stages.append({
                "key": key, "label": label, "count": n, "available": True,
                "conversion_from_start": _percent(n, entry_n),
                "conversion_from_prev": (None if prev_n is None else _percent(n, prev_n)),
                "drop_from_prev": drop if prev_n is not None else None,
                "drop_rate": drop_rate,
                "hint": ("ثبت نتیجه توسط مشاور یا مدیر" if key in ("negotiation", "deal") else None),
            })
            prev_n = n
        funnel = {"stages": stages, "cohort": entry_n, "unit": "مشتری یکتا",
                  "empty": entry_n == 0,
                  "cohort_note": "گروه ورودی: مشتریانی که اولین گفتگوی آن‌ها در بازه انتخابی شکل گرفته است."
                                 if rng["key"] != "all" else "گروه ورودی: همه مشتریان دارای گفتگو."}
        market = cc_market_from_demands(dem_range)
        # ---- trend ----
        # PERF: assign every record to its bucket once via binary search
        # instead of repeatedly scanning all conversations / demands / visits /
        # customers for each of the (up to ~60) time buckets.
        buckets = _trend_buckets(rng)
        hourly = rng["key"] in ("today", "yesterday")
        b_starts = [b[0] for b in buckets]
        b_ends = [b[1] for b in buckets]
        tb_conv: list = [[] for _ in buckets]
        tb_dem: list = [[] for _ in buckets]
        tb_vis: list = [[] for _ in buckets]
        tb_new = [0] * len(buckets)

        def _bucket_idx(ts) -> int:
            try:
                v = float(ts or 0)
            except (TypeError, ValueError):
                return -1
            i = bisect.bisect_right(b_starts, v) - 1
            if i < 0 or v >= b_ends[i]:
                return -1
            return i

        for c in all_convs:
            i = _bucket_idx(c.get("created_at"))
            if i >= 0:
                tb_conv[i].append(c)
        for d in demands:
            i = _bucket_idx(d.get("updated_at") or d.get("created_at"))
            if i >= 0:
                tb_dem[i].append(d)
        for v in visits:
            i = _bucket_idx(v.get("requested_at"))
            if i >= 0:
                tb_vis[i].append(v)
        for cid, ts in first_conv.items():
            if cid in scoped:
                i = _bucket_idx(ts)
                if i >= 0:
                    tb_new[i] += 1
        trend = []
        for idx, (b_start, _b_end) in enumerate(buckets):
            bc = tb_conv[idx]
            trend.append({
                "label": _bucket_label(b_start, hourly),
                "customers": len({str(c["customer_id"]) for c in bc}),
                "new_customers": tb_new[idx],
                "conversations": len(bc),
                "demands": len(tb_dem[idx]),
                "visits": len(tb_vis[idx]),
            })
        # ---- customers without follow-up (in range) ----
        no_follow = []
        for cid in active_customers:
            dl = demands_by_customer.get(cid, [])
            if not dl:
                continue
            last_dem = max(float(d.get("updated_at") or 0) for d in dl)
            last_note = max([float(n.get("created_at") or 0) for n in notes_by_customer.get(cid, [])] + [0])
            if last_note < last_dem:
                info = directory.get(cid) or {}
                no_follow.append({"customer_id": cid,
                                  "customer_label": info.get("display_name") or ("مشتری ناشناس " + cc_short_code("م", cid)),
                                  "last_demand_at": last_dem})
        dem_customers = len({d["customer_id"] for d in dem_range})
        visit_customers = len({v["customer_id"] for v in visit_range})
        visit_done_n = sum(1 for v in visit_range if v["status"] in ("completed", "done"))
        without_n = sum(1 for d in dem_range if not d["has_matching_files"])
        kpis = {
            "customers": len(active_customers),
            "total_customers": len(consented),
            "new_customers": sum(1 for cid in scoped if cid in first_conv and _in_range(first_conv[cid], start, end)) if rng["key"] != "all" else len(scoped),
            "conversations": len(conv_range),
            "demands": len(dem_range),
            "demand_customers": dem_customers,
            "visit_requests": len(visit_range),
            "visits_done": visit_done_n,
            "demands_without_files": without_n,
            "customers_without_followup": len(no_follow),
            "conversion_rate": _percent(visit_customers, len(active_customers)),
            "visit_completion_rate": _percent(visit_done_n, len(visit_range)),
        }
        alerts = cc_build_alerts(active_customers, no_follow, dem_range, visit_range, now)
        # ---- recent activity ----
        recent = []
        acts_ok = _cc_has_table(db, "chat_activities")
        if acts_ok:
            for r in db.execute(
                    "SELECT action, details, customer_id, created_at FROM chat_activities "
                    "WHERE workspace=? ORDER BY id DESC LIMIT 300", (_WS,)):
                cid = str(r[2] or "")
                if cid not in scoped:
                    continue
                if not _in_range(r[3], start, end):
                    continue
                info = directory.get(cid) or {}
                action = str(r[0] or "")
                det = _loads(r[1], {}) or {}
                detail = ""
                if action == "visit_selection_added" and det.get("property_code"):
                    detail = "فایل " + _fa(det.get("property_code"))
                elif action == "customer_linked":
                    detail = "گفتگو به مشتری متصل شد"
                recent.append({
                    "kind": "activity", "icon": "lucide:activity",
                    "title": _fa_from_map(ACTION_FA, action, "فعالیت مشتری"),
                    "detail": detail, "customer_id": cid,
                    "customer_label": info.get("display_name") or ("مشتری ناشناس " + cc_short_code("م", cid)),
                    "time": r[3],
                })
        for n in notes[:120]:
            cid = str(n.get("customer_ref") or "")
            if cid not in scoped or not _in_range(n.get("created_at"), start, end):
                continue
            info = directory.get(cid) or {}
            outcome, body = _cc_clean_note_body(n.get("body"))
            recent.append({
                "kind": "note", "icon": "lucide:sticky-note",
                "title": (outcome or _fa_from_map(NOTE_KIND_FA, n.get("kind"), "یادداشت")) + " ثبت شد",
                "detail": (body or "")[:140], "customer_id": cid,
                "customer_label": info.get("display_name") or ("مشتری ناشناس " + cc_short_code("م", cid)),
                "time": n.get("created_at"),
            })
        for cid in scoped:
            dl = demands_by_customer.get(cid, [])
            if dl:
                info = directory.get(cid) or {}
                latest = max(dl, key=lambda x: float(x.get("updated_at") or 0))
                if _in_range(latest.get("updated_at"), start, end):
                    recent.append({
                        "kind": "demand", "icon": "lucide:clipboard-list",
                        "title": "تقاضای جدید ثبت شد", "detail": latest["summary"],
                        "customer_id": cid,
                        "customer_label": info.get("display_name") or ("مشتری ناشناس " + cc_short_code("م", cid)),
                        "time": latest.get("updated_at"),
                    })
        for v in visit_range[:40]:
            recent.append({
                "kind": "visit", "icon": "lucide:calendar-range",
                "title": "درخواست بازدید — " + v["status_fa"],
                "detail": (v.get("property_title") or "فایل ملکی") + ((" · " + v["property_area"]) if v.get("property_area") else ""),
                "customer_id": v["customer_id"], "customer_label": v["customer_label"],
                "time": v.get("requested_at"),
            })
        recent.sort(key=lambda x: -float(x.get("time") or 0))
        recent = recent[:20]
        # ---- analytics ----
        active_convs = [c for c in all_convs if str(c["customer_id"]) in active_set]
        conv_msgs = 0
        with_msgs = 0
        unanswered = 0
        user_msgs = 0
        assistant_msgs = 0
        for c in conv_range:
            ms = _conv_ms(c)
            if not ms:
                continue
            if ms["count"] > 0:
                with_msgs += 1
            conv_msgs += ms["count"]
            user_msgs += ms["user"]
            assistant_msgs += ms["assistant"]
            if ms["last_role"] == "user":
                unanswered += 1
        suggested_total = sum(d["suggested_count"] for d in dem_range)
        search_errors = 0
        if acts_ok:
            for r in db.execute("SELECT action, created_at FROM chat_activities WHERE workspace=?", (_WS,)):
                if str(r[0]) in ("search_failed", "search_error") and _in_range(r[1], start, end):
                    search_errors += 1
        note_due = sum(1 for n in notes if n.get("next_followup_at") and int(n["next_followup_at"]) <= now)
        note_upcoming = sum(1 for n in notes if n.get("next_followup_at") and int(n["next_followup_at"]) > now)
        note_no_next = sum(1 for n in notes if not n.get("next_followup_at"))
        asg_counts: dict = {}
        for cid, a in assignments.items():
            u = str(a.get("advisor_username") or "")
            asg_counts[u] = asg_counts.get(u, 0) + 1
        note_counts: dict = {}
        subj_to_username = {v.get("subject"): k for k, v in staff.items() if v.get("subject")}
        for n in notes:
            u = subj_to_username.get(str(n.get("advisor_subject") or ""), "")
            if u:
                note_counts[u] = note_counts.get(u, 0) + 1
        visit_counts: dict = {}
        for v in visits:
            owner = str(v.get("owner_label") or "")
            if owner and owner != "تخصیص نیافته":
                visit_counts[owner] = visit_counts.get(owner, 0) + 1
        advisors_perf = []
        for uname, st in staff.items():
            advisors_perf.append({
                "name": st["name"], "username": uname,
                "status_fa": ("فعال" if st.get("status") == "active" else
                              "در انتظار فعال‌سازی" if st.get("status") == "pending_activation" else
                              "غیرفعال" if st.get("status") == "disabled" else (st.get("status") or "نامشخص")),
                "assigned_customers": asg_counts.get(uname, 0),
                "notes": note_counts.get(uname, 0),
                "visits": visit_counts.get(st["name"], 0),
            })
        advisors_perf.sort(key=lambda x: (-x["assigned_customers"], -x["notes"], x["name"]))
        analytics = {
            "acquisition": trend,
            "behavior": {
                "customers": len(active_customers),
                "avg_conversations": round(len(active_convs) / len(active_customers), 1) if active_customers else None,
                "avg_demands": round(len([d for d in demands if str(d["customer_id"]) in active_set]) / len(active_customers), 1) if active_customers else None,
                "demands_with_files_rate": _percent(sum(1 for d in dem_range if d["has_matching_files"]), len(dem_range)),
                "liked_files": len(liked_codes),
                "seen_cards": sum(p["seen"] for p in properties),
            },
            "ai": {
                "conversations": len(conv_range),
                "with_messages": with_msgs,
                "messages": conv_msgs if messages_available else None,
                "user_messages": user_msgs if messages_available else None,
                "assistant_messages": assistant_msgs if messages_available else None,
                "unanswered": unanswered if messages_available else None,
                "demands": len(dem_range),
                "suggestions": suggested_total,
                "visit_requests": len(visit_range),
                "search_errors": search_errors,
                "messages_available": messages_available,
                "response_time_available": False,
                "response_time_note": "زمان پاسخ‌گویی دستیار در CRM ثبت نمی‌شود.",
            },
            "advisors": advisors_perf,
            "followups": {"total": len(notes), "due": note_due, "upcoming": note_upcoming,
                          "without_next": note_no_next, "items": followups},
            "attribution": {"available": False,
                            "note": "منبع جذب مشتری و انتساب به کمپین در دیتابیس AI Chat ثبت نمی‌شود؛ فقط فهرست کمپین‌ها و لینک‌های ساخته‌شده موجود است."},
        }
        return {**base, "source": "ai_chat",
                "customers": customers_out, "demands": demands,
                "visits": visits, "conversations": conversations_out,
                "campaigns": campaigns, "properties": properties, "followups": followups,
                "funnel": funnel, "market": market, "trend": trend,
                "alerts": alerts, "recent_activity": recent,
                "kpis": kpis, "analytics": analytics,
                "staff": list(staff.values())}
    finally:
        db.close()


_CC_PHONE_RE = re.compile(r"(?<!\d)(?:\+98|0098|98|0)[\s-]*9(?:[\s-]*\d){9}(?!\d)")
_CC_EMAIL_RE = re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")


def _cc_redact(text) -> str:
    s = "" if text is None else str(text)
    s = _CC_PHONE_RE.sub("[شماره تماس حذف شد]", s)
    return _CC_EMAIL_RE.sub("[شناسه حذف شد]", s)


def cc_customer_detail(data, customer_id: str) -> dict:
    snap = cc_snapshot(data, "all")
    if snap.get("source") != "ai_chat":
        return {"ok": True, "source": snap.get("source"), "profile": None,
                "advisors": snap.get("staff") or []}
    cust = next((c for c in snap.get("customers") or [] if c["customer_id"] == customer_id), None)
    if cust is None:
        raise CRMDataError("not_found")
    try:
        db = data._connect()
        try:
            cards, liked = cc_cards_map(db)
            profile_raw = data.customer_profile(customer_id, subject=None).get("profile") or {}
            directory = cc_directory(data, db, [customer_id])
            info = directory.get(customer_id) or {}
            acts = [{"action_fa": _fa_from_map(ACTION_FA, a.get("action"), "فعالیت مشتری"),
                     "time": a.get("created_at"),
                     "details": a.get("details") or {}} for a in (profile_raw.get("activities") or [])]
        finally:
            db.close()
    except CRMDataUnavailable:
        profile_raw, info, acts = {}, {}, []
        cards, liked = {}, set()
    demands = [d for d in snap.get("demands") or [] if d["customer_id"] == customer_id]
    visits = [v for v in snap.get("visits") or [] if v["customer_id"] == customer_id]
    convs = [c for c in snap.get("conversations") or [] if c["customer_id"] == customer_id]
    followups = [f for f in snap.get("followups") or [] if f["customer_id"] == customer_id]
    ads = profile_raw.get("suggested_ads") or {}
    def _card_entry(item):
        c = cards.get(str(item.get("code") or "")) or {}
        return {**item, "title": c.get("title") or "فایل ملکی",
                "area": c.get("area") or "منطقه نامشخص",
                "price_text": c.get("price_text") or "قیمت ثبت نشده",
                "image": c.get("image"),
                "liked_flag": str(item.get("code")) in liked}
    suggested_ads = {
        "suggested": [_card_entry(x) for x in ads.get("suggested") or []],
        "seen": [_card_entry(x) for x in ads.get("seen") or []],
        "liked": [_card_entry(x) for x in ads.get("liked") or []],
    }
    timeline = []
    for a in acts:
        timeline.append({"time": a.get("time"), "icon": "lucide:activity",
                         "title": a.get("action_fa"), "detail": ""})
    for n in followups:
        timeline.append({"time": n.get("created_at"), "icon": "lucide:sticky-note",
                         "title": n.get("kind_fa") + " توسط " + str(n.get("author") or ""),
                         "detail": n.get("body") if n.get("body") != "—" else ""})
    for c in convs:
        timeline.append({"time": c.get("created_at"), "icon": "lucide:messages-square",
                         "title": "گفتگوی " + str(c.get("conversation_code") or ""),
                         "detail": c.get("topic") or ""})
    for d in demands:
        timeline.append({"time": d.get("updated_at"), "icon": "lucide:clipboard-list",
                         "title": "تقاضای " + str(d.get("demand_code") or ""),
                         "detail": d.get("summary") or ""})
    for v in visits:
        timeline.append({"time": v.get("requested_at"), "icon": "lucide:calendar-range",
                         "title": "بازدید " + str(v.get("visit_code") or "") + " — " + str(v.get("status_fa") or ""),
                         "detail": (v.get("property_title") or "")})
    timeline.sort(key=lambda x: -float(x.get("time") or 0))
    profile = {
        **cust,
        "phone": info.get("phone"),
        "phone_status": info.get("phone_status") or cust.get("phone_status"),
        "consents": info.get("consents") or [],
        "demands_list": demands,
        "visits_list": visits,
        "conversations_list": convs,
        "followups": followups,
        "suggested_ads": suggested_ads,
        "timeline": timeline[:120],
        "activities": acts,
    }
    return {"ok": True, "source": "ai_chat", "profile": profile,
            "advisors": snap.get("staff") or []}


def cc_conversation_detail(data, conversation_id: str) -> dict:
    snap = cc_snapshot(data, "all")
    if snap.get("source") != "ai_chat":
        return {"ok": True, "source": snap.get("source"), "detail": None}
    conv = next((c for c in snap.get("conversations") or []
                 if str(c.get("conversation_id")) == str(conversation_id)), None)
    try:
        raw_res = data.conversation_detail(conversation_id, subject=None)
        raw = raw_res.get("detail") or {}
    except CRMDataError:
        raise
    if conv is None and not raw:
        raise CRMDataError("not_found")
    messages = []
    for m in raw.get("messages") or []:
        role = str(m.get("role") or "")
        role_fa = "مشتری" if role == "user" else ("دستیار هوشمند" if role in ("assistant", "ai", "bot") else "سامانه")
        messages.append({"role": role, "role_fa": role_fa,
                         "content": _cc_redact(m.get("content") or ""),
                         "status": m.get("status") or ""})
    demand = next((d for d in snap.get("demands") or []
                   if str(d.get("conversation_id")) == str(conversation_id)), None)
    detail = {
        **(conv or {}),
        "messages": messages,
        "expired_session": bool(raw.get("expired_session")) or (not messages and raw.get("source") == "ai_chat"),
        "messages_available": bool(messages),
        "has_requirements": bool(demand),
        "requirements_summary": demand["summary"] if demand else None,
        "topic": demand["summary"] if demand else "نیاز استخراج نشده است",
        "suggested_cards": demand["suggested_cards"] if demand else (conv or {}).get("suggested_cards") or [],
        "suggested_count": demand["suggested_count"] if demand else 0,
        "outcome_actual_fa": _fa_from_map(OUTCOME_FA, raw.get("outcome"), "نتیجه ثبت نشده"),
    }
    return {"ok": True, "source": "ai_chat", "detail": detail}
