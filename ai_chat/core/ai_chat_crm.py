"""AI Chat CRM operations. Workspace and verified proofs are server inputs, never model output."""
from contextlib import contextmanager
import hashlib
import hmac
import json
import re
import sqlite3
import time
from uuid import uuid4

from cryptography.fernet import Fernet


# Covers the full multi-category selector, including expanded aliases.
MAX_SEARCH_AREAS = 128

PURPOSES = {
    "advisor_share": "advisor",
    "phone_contact": "phone",
    "viewing": "viewing",
}

# Fields that the property-search path is allowed to receive.
SEARCH_REQUIREMENTS = {
    "transaction",
    "property_type",
    "area_ids",
    "budget_min",
    "budget_max",
    "area_min",
    "area_max",
    "rooms_min",
    "rooms_max",
    "floor_min",
    "floor_max",
    "total_floors_min",
    "total_floors_max",
    "units_min",
    "units_max",
    "construct_types",
    "deed_types",
    "elevator",
    "parking",
    "warehouse",
    "installation",
    "luxury",
    "ocasion",
    "urgent",
}

# Advisor-level fields are kept in conversation memory and can be verified
# after search, but they must not be sent blindly into select_filters.
ADVISOR_REQUIREMENTS = {
    "exclude_floors",
    "monthly_rent_max",
    "full_mortgage",
    "whole_city",
    "build_year_min",
    "presale_requested",
    "hard_constraints",
    "soft_preferences",
    "unverifiable_constraints",
}

REQUIREMENTS = SEARCH_REQUIREMENTS | ADVISOR_REQUIREMENTS

INT_RANGE_FIELDS = {
    "rooms_min",
    "rooms_max",
    "floor_min",
    "floor_max",
    "total_floors_min",
    "total_floors_max",
    "units_min",
    "units_max",
}

BOOL_FIELDS = {
    "elevator",
    "parking",
    "warehouse",
    "installation",
    "luxury",
    "ocasion",
    "urgent",
    "full_mortgage",
    "whole_city",
    "presale_requested",
}

STRING_LIST_FIELDS = {
    "construct_types",
    "deed_types",
}

TAG_LIST_FIELDS = {
    "hard_constraints",
    "soft_preferences",
    "unverifiable_constraints",
}

TAG_PATTERN = re.compile(r"[A-Za-z0-9_<>=:.\-]{1,40}")
AREA_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")

ACTIVITIES = {
    "follow_up",
    "viewing_completed",
    "viewing_cancelled",
}

BUDGET_MICROS = 2_000_000


def report_retry_delay(attempts):
    return min(3600, 30 * 2 ** min(attempts - 1, 6))


class CRMError(Exception):
    def __init__(self, code, **details):
        self.detail = {
            "code": code,
            **details,
        }
        super().__init__(code)


def available(db):
    return db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_services'"
    ).fetchone() is not None


def session_reference(db, session_id, visitor_digest, workspace):
    """Called inside the chat store transaction; never returns a credential."""
    row = db.execute(
        "SELECT id FROM chat_conversations WHERE session_id=?",
        (session_id,),
    ).fetchone()

    if row:
        return row[0]

    visitor = db.execute(
        "SELECT id FROM chat_visitors WHERE credential_digest=?",
        (visitor_digest,),
    ).fetchone()

    visitor_id = visitor[0] if visitor else uuid4().hex

    if not visitor:
        db.execute(
            "INSERT INTO chat_visitors VALUES (?,?,?)",
            (
                visitor_id,
                visitor_digest,
                time.time(),
            ),
        )

    conversation_id = uuid4().hex

    db.execute(
        """
        INSERT INTO chat_conversations(id,visitor_id,session_id,workspace,created_at)
        VALUES (?,?,?,?,?)
        """,
        (
            conversation_id,
            visitor_id,
            session_id,
            workspace,
            time.time(),
        ),
    )

    return conversation_id


def validate_requirements(requirements, *, require_transaction):
    """
    Validate a requirements dict and return a normalised copy.

    require_transaction=False:
        live conversation state. Partial information is valid because a real
        customer may give area, property type and constraints before saying
        buy/rent.

    require_transaction=True:
        lead/report creation. The transaction type must be known.
    """
    if not isinstance(requirements, dict):
        raise CRMError("invalid_requirements")

    if not requirements.keys() <= REQUIREMENTS:
        raise CRMError(
            "invalid_requirements",
            invalid_fields=sorted(str(key) for key in requirements.keys() - REQUIREMENTS),
        )

    normalised = {}

    for key, value in requirements.items():
        if value is None:
            continue

        if key == "transaction":
            if value not in ("buy", "rent", "sell"):
                raise CRMError("invalid_requirements")

        elif key == "property_type":
            if value not in ("apartment", "house", "shop", "land", "office", "other"):
                raise CRMError("invalid_requirements")

        elif key == "area_ids":
            if not isinstance(value, list) or len(value) > MAX_SEARCH_AREAS:
                raise CRMError("invalid_requirements")

            ids = []

            for item in value:
                if isinstance(item, bool):
                    raise CRMError("invalid_requirements")

                if isinstance(item, int):
                    item = str(item)

                if not isinstance(item, str):
                    raise CRMError("invalid_requirements")

                item = item.strip()

                if not AREA_ID_PATTERN.fullmatch(item):
                    raise CRMError("invalid_requirements")

                ids.append(item)

            value = list(dict.fromkeys(ids))

        elif key in ("budget_min", "budget_max", "area_min", "area_max", "monthly_rent_max"):
            if type(value) is not int or not 0 <= value <= 10**18:
                raise CRMError("invalid_requirements")

        elif key in INT_RANGE_FIELDS:
            if type(value) is not int or not 0 <= value <= 1000:
                raise CRMError("invalid_requirements")

        elif key == "build_year_min":
            # Iranian construction year.
            if type(value) is not int or not 1300 <= value <= 1500:
                raise CRMError("invalid_requirements")

        elif key == "exclude_floors":
            if not isinstance(value, list) or len(value) > 10:
                raise CRMError("invalid_requirements")

            floors = []

            for item in value:
                if type(item) is not int or not 0 <= item <= 200:
                    raise CRMError("invalid_requirements")

                floors.append(item)

            value = sorted(set(floors))

        elif key in BOOL_FIELDS:
            if type(value) is not bool:
                raise CRMError("invalid_requirements")

        elif key in STRING_LIST_FIELDS:
            if not isinstance(value, list) or len(value) > 10:
                raise CRMError("invalid_requirements")

            cleaned = []

            for item in value:
                if not isinstance(item, str):
                    raise CRMError("invalid_requirements")

                item = item.strip()

                if not item or len(item) > 60:
                    raise CRMError("invalid_requirements")

                cleaned.append(item)

            value = list(dict.fromkeys(cleaned))

        elif key in TAG_LIST_FIELDS:
            if not isinstance(value, list) or len(value) > 20:
                raise CRMError("invalid_requirements")

            cleaned = []

            for item in value:
                if not isinstance(item, str) or not TAG_PATTERN.fullmatch(item):
                    raise CRMError("invalid_requirements")

                cleaned.append(item)

            value = list(dict.fromkeys(cleaned))

        normalised[key] = value

    for field in ("area", "budget"):
        if normalised.get(field + "_min", 0) > normalised.get(field + "_max", 10**18):
            raise CRMError("invalid_requirements")

    if require_transaction and normalised.get("transaction") not in ("buy", "rent", "sell"):
        raise CRMError("invalid_requirements")

    return normalised


def conversation_requirements(requirements):
    """Lenient validation for live needs-assessment state."""
    return validate_requirements(
        requirements or {},
        require_transaction=False,
    )


def merge_requirements(current, changes):
    """
    Merge a validated partial update into the current conversation state.

    Rules:
    - A new value replaces the old one.
    - Missing fields are left untouched.
    - A new area list replaces the old one.
    - Constraint tag lists are unioned so hard constraints never disappear silently.
    - whole_city=True clears area_ids; a new area list clears whole_city.
    """
    merged = dict(conversation_requirements(current or {}))
    changes = conversation_requirements(changes or {})

    for key, value in changes.items():
        if key in TAG_LIST_FIELDS:
            merged[key] = list(dict.fromkeys((merged.get(key) or []) + value))
        else:
            merged[key] = value

    if changes.get("whole_city"):
        merged.pop("area_ids", None)

    if changes.get("area_ids"):
        merged["whole_city"] = False

    return conversation_requirements(merged)


def search_requirements(requirements):
    """Return only fields supported by the property-search path."""
    checked = conversation_requirements(requirements or {})

    return {
        key: value
        for key, value in checked.items()
        if key in SEARCH_REQUIREMENTS
    }


class ChatCRM:
    def __init__(self, store):
        self.store = store

    @contextmanager
    def transaction(self, *, write=True):
        with self.store.connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")

            if not available(db):
                raise CRMError("migration_required")

            yield db

    @staticmethod
    def _activity(db, workspace, actor, action, *, lead=None, customer=None, **details):
        db.execute(
            """
            INSERT INTO chat_activities(workspace,lead_id,customer_id,actor,action,details,created_at)
            VALUES (?,?,?,?,?,?,?)
            """,
            (
                workspace,
                lead,
                customer,
                actor,
                action,
                json.dumps(details, ensure_ascii=False),
                time.time(),
            ),
        )

    def _conversation(self, db, token, workspace):
        from ai_chat.core.ai_chat_store import CENTRAL_WORKSPACE, central_available

        if workspace == CENTRAL_WORKSPACE:
            if not central_available(db):
                raise CRMError("conversation_unavailable")
            row = db.execute(
                """SELECT c.* FROM chat_conversations c JOIN sessions s ON s.id=c.session_id
                   WHERE s.id=? AND s.expires>? AND c.workspace=?""",
                (self.store.digest(token), time.time(), workspace),
            ).fetchone()
        else:
            row = db.execute(
                """
                SELECT c.* FROM chat_conversations c JOIN sessions s ON s.id=c.session_id
                JOIN chat_services owner ON owner.id=c.workspace
                WHERE s.id=? AND s.expires>? AND owner.id=? AND owner.enabled=1 AND owner.link_enabled=1
                """,
                (self.store.digest(token), time.time(), workspace),
            ).fetchone()

        if not row:
            raise CRMError("conversation_unavailable")

        return row

    def link_verified_identity(self, workspace, token, kind, verified_subject, *, encryption_key, index_key):
        """Trusted callback only, after external verification binds the subject to this session."""
        if not workspace or len(index_key) < 32 or kind not in {"mobile", "bale"}:
            raise CRMError("invalid_identity")

        if not re.fullmatch(r"09[0-9]{9}" if kind == "mobile" else r"[0-9]{1,32}", verified_subject):
            raise CRMError("invalid_identity")

        identity_key = hmac.new(
            index_key,
            json.dumps(
                [
                    workspace,
                    kind,
                    verified_subject,
                ],
                ensure_ascii=False,
            ).encode(),
            hashlib.sha256,
        ).hexdigest()

        ciphertext = (
            Fernet(encryption_key).encrypt(verified_subject.encode()).decode()
            if kind == "mobile"
            else None
        )

        with self.transaction() as db:
            conversation = self._conversation(db, token, workspace)

            if conversation["workspace"] not in (None, workspace):
                raise CRMError("identity_conflict")

            prior = db.execute(
                """
                SELECT customer_id FROM chat_identities WHERE workspace=? AND identity_kind=? AND identity_key=?
                """,
                (
                    workspace,
                    kind,
                    identity_key,
                ),
            ).fetchone()

            customer = prior["customer_id"] if prior else conversation["customer_id"] or uuid4().hex

            if conversation["customer_id"] not in (None, customer):
                # Allow upgrade when the current customer is unverified (no trusted
                # identity). A trusted verification (Bale) may then reassign the
                # conversation to the verified customer without data loss.
                current_verified = db.execute(
                    "SELECT 1 FROM chat_identities WHERE workspace=? AND customer_id=? AND verified_at > 0",
                    (workspace, conversation["customer_id"]),
                ).fetchone()
                if current_verified:
                    raise CRMError("identity_conflict")
                # Reassign conversation from unverified customer to verified customer.
                db.execute(
                    "UPDATE chat_conversations SET customer_id=? WHERE id=?",
                    (customer, conversation["id"]),
                )

            if not prior:
                if conversation["customer_id"]:
                    if db.execute(
                        """
                        SELECT 1 FROM chat_identities WHERE workspace=? AND customer_id=? AND identity_kind=?
                        """,
                        (
                            workspace,
                            customer,
                            kind,
                        ),
                    ).fetchone():
                        raise CRMError("identity_conflict")
                else:
                    db.execute(
                        "INSERT INTO chat_customers VALUES (?,?,?)",
                        (
                            customer,
                            workspace,
                            time.time(),
                        ),
                    )

                db.execute(
                    "INSERT INTO chat_identities VALUES (?,?,?,?,?,?)",
                    (
                        workspace,
                        customer,
                        kind,
                        identity_key,
                        ciphertext,
                        time.time(),
                    ),
                )

                self._activity(
                    db,
                    workspace,
                    "verified_channel",
                    "identity_verified",
                    customer=customer,
                    kind=kind,
                )
            else:
                # Trusted verification confirms a previously registered identity;
                # mark it as verified so cross-device recovery can use it.
                db.execute(
                    "UPDATE chat_identities SET verified_at=?, contact_ciphertext=? "
                    "WHERE workspace=? AND identity_kind=? AND identity_key=?",
                    (time.time(), ciphertext, workspace, kind, identity_key),
                )

            if not conversation["customer_id"]:
                db.execute(
                    "UPDATE chat_conversations SET customer_id=? WHERE id=?",
                    (
                        customer,
                        conversation["id"],
                    ),
                )

                self._activity(
                    db,
                    workspace,
                    "verified_channel",
                    "customer_linked",
                    customer=customer,
                    conversation=conversation["id"],
                )

            return {
                "customer_id": customer,
                "conversation_id": conversation["id"],
            }

    @staticmethod
    def _normalize_contact_name(value) -> str:
        text = " ".join(str(value or "").split())
        return text.replace("ي", "ی").replace("ك", "ک").replace("\u200c", "").strip()

    def register_chat_contact(self, workspace, token, name, mobile, *, encryption_key, index_key, edit=False):
        """Register an asserted (unverified) name + mobile.

        Product policy: public AI Chat identifies visitors by exact normalised
        name + mobile, without OTP. A returning visitor (new device or new
        conversation) must resolve to the same stable customer so all history,
        likes and visits stay attached to one CRM file. Conflicting records are
        never merged blindly; the conflict is recorded for audit.
        """
        from core.user_directory import normalize_mobile
        raw_name = " ".join(str(name or "").split())
        if not re.fullmatch(r"[^\x00-\x1f<>]{2,120}", raw_name):
            raise CRMError("invalid_name")
        normalized_name = self._normalize_contact_name(raw_name)
        mobile = normalize_mobile(mobile)
        if not mobile or not encryption_key or len(index_key or b"") < 32:
            raise CRMError("invalid_contact")
        if isinstance(index_key, str):
            index_key = index_key.encode()
        # Contact registration is NOT proof of mobile ownership. verified_at
        # stays 0 until trusted verification (Bale) upgrades the identity row.
        ciphertext = Fernet(encryption_key).encrypt(raw_name.encode()).decode()
        mobile_ciphertext = Fernet(encryption_key).encrypt(mobile.encode()).decode()
        mobile_key = hmac.new(
            index_key,
            json.dumps([workspace, "mobile", mobile], ensure_ascii=False).encode(),
            hashlib.sha256,
        ).hexdigest()

        def decrypt_name(value) -> str:
            if not value:
                return ""
            try:
                return self._normalize_contact_name(
                    Fernet(encryption_key).decrypt(str(value).encode()).decode()
                )
            except Exception:
                return ""

        with self.transaction() as db:
            conversation = self._conversation(db, token, workspace)
            current_customer = conversation["customer_id"]
            prior = db.execute(
                "SELECT customer_id FROM chat_identities WHERE workspace=? AND identity_kind='mobile' "
                "AND identity_key=?",
                (workspace, mobile_key),
            ).fetchone()
            matched_customer = None
            conflict = False
            if prior:
                prior_cid = prior["customer_id"]
                prior_name_row = db.execute(
                    "SELECT name_ciphertext FROM chat_customer_intake WHERE workspace=? AND customer_id=? "
                    "ORDER BY recorded_at LIMIT 1",
                    (workspace, prior_cid),
                ).fetchone()
                prior_name = decrypt_name(prior_name_row[0]) if prior_name_row else ""
                if prior_name and normalized_name and prior_name == normalized_name:
                    matched_customer = prior_cid
                elif not prior_name:
                    matched_customer = prior_cid
                else:
                    # Same number with a different asserted name: never merge.
                    conflict = True

            if edit:
                if not current_customer or (prior and prior["customer_id"] != current_customer):
                    raise CRMError("contact_conflict")
                identity = db.execute(
                    "SELECT identity_key,verified_at FROM chat_identities WHERE workspace=? AND customer_id=? AND identity_kind='mobile'",
                    (workspace, current_customer),
                ).fetchone()
                changed = not identity or identity[0] != mobile_key
                if changed and identity and identity[1]:
                    raise CRMError("verified_mobile")
                if not db.execute("UPDATE chat_customer_intake SET name_ciphertext=? WHERE workspace=? AND customer_id=?",
                                  (ciphertext, workspace, current_customer)).rowcount:
                    raise CRMError("contact_conflict")
                conflict = False
                self._activity(db, workspace, "public_chat", "contact_updated", customer=current_customer,
                               conversation=conversation["id"], mobile_changed=changed)

            customer_id = None
            if current_customer:
                cur_intake = db.execute(
                    "SELECT 1 FROM chat_customer_intake WHERE workspace=? AND customer_id=?",
                    (workspace, current_customer),
                ).fetchone()
                if matched_customer and matched_customer != current_customer and not cur_intake:
                    customer_id = matched_customer
                    db.execute(
                        "UPDATE chat_conversations SET customer_id=? WHERE id=?",
                        (customer_id, conversation["id"]),
                    )
                else:
                    customer_id = current_customer
            else:
                customer_id = matched_customer or uuid4().hex
                if not matched_customer:
                    db.execute(
                        "INSERT OR IGNORE INTO chat_customers VALUES (?,?,?)",
                        (customer_id, workspace, time.time()),
                    )
                db.execute(
                    "UPDATE chat_conversations SET customer_id=? WHERE id=?",
                    (customer_id, conversation["id"]),
                )

            if not db.execute(
                "SELECT 1 FROM chat_customer_intake WHERE workspace=? AND customer_id=?",
                (workspace, customer_id),
            ).fetchone():
                db.execute(
                    "INSERT INTO chat_customer_intake VALUES (?,?,?,?,?,?)",
                    (workspace, customer_id, conversation["id"], ciphertext, "AI Chat", time.time()),
                )
                self._activity(
                    db, workspace, "public_chat", "contact_registered",
                    customer=customer_id, conversation=conversation["id"],
                    source="AI Chat", identity="asserted",
                    matched_existing=bool(matched_customer),
                )
            elif matched_customer and matched_customer == customer_id:
                self._activity(
                    db, workspace, "public_chat", "contact_matched",
                    customer=customer_id, conversation=conversation["id"],
                    identity="asserted" if not conflict else "conflict",
                )
            if conflict:
                self._activity(
                    db, workspace, "public_chat", "contact_conflict",
                    customer=customer_id, conversation=conversation["id"],
                    reason="same_mobile_different_name",
                )
            # Attach the asserted mobile identity (verified_at stays 0).
            own_identity = db.execute(
                "SELECT identity_key FROM chat_identities WHERE workspace=? AND customer_id=? "
                "AND identity_kind='mobile'",
                (workspace, customer_id),
            ).fetchone()
            if not conflict:
                if own_identity is None:
                    db.execute(
                        """INSERT OR IGNORE INTO chat_identities (workspace, customer_id, identity_kind, identity_key,
                           contact_ciphertext, verified_at) VALUES (?,?,?,?,?,?)""",
                        (workspace, customer_id, "mobile", mobile_key, mobile_ciphertext, 0),
                    )
                elif edit and prior is None and own_identity[0] != mobile_key:
                    db.execute(
                        "UPDATE chat_identities SET identity_key=?, contact_ciphertext=? "
                        "WHERE workspace=? AND customer_id=? AND identity_kind='mobile'",
                        (mobile_key, mobile_ciphertext, workspace, customer_id),
                    )
            elif own_identity is None:
                # Same mobile with a different asserted name: never claim the
                # primary mobile identity key (that would let one name hijack
                # the other's CRM file). But leaving the new customer with no
                # identity at all produced phantom "no phone" duplicates in
                # the superadmin directory. Store a conflict-scoped key so
                # the asserted number stays visible and auditable.
                conflict_key = hmac.new(
                    index_key,
                    json.dumps([workspace, "mobile_conflict", mobile, customer_id],
                               ensure_ascii=False).encode(),
                    hashlib.sha256,
                ).hexdigest()
                db.execute(
                    """INSERT OR IGNORE INTO chat_identities (workspace, customer_id, identity_kind, identity_key,
                       contact_ciphertext, verified_at) VALUES (?,?,?,?,?,?)""",
                    (workspace, customer_id, "mobile", conflict_key, mobile_ciphertext, 0),
                )
            if edit:
                return {"ok": True, "mobile_changed": changed}
            return {"ok": True, "contact_required": False,
                    "identity_state": "asserted", "conflict": conflict}

    def consent(self, workspace, token, purpose, notice_version, *, grant):
        """Called for an explicit customer action, not inferred from transcript text."""
        if purpose not in PURPOSES or not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", notice_version):
            raise CRMError("invalid_consent")

        with self.transaction() as db:
            conversation = self._conversation(db, token, workspace)
            customer = conversation["customer_id"]

            if conversation["workspace"] != workspace or not customer:
                raise CRMError("identity_required")

            changed = db.execute(
                """
                UPDATE chat_consents SET withdrawn_at=? WHERE workspace=? AND customer_id=?
                AND purpose=? AND withdrawn_at IS NULL AND (notice_version<>? OR ?=0)
                """,
                (
                    time.time(),
                    workspace,
                    customer,
                    purpose,
                    notice_version,
                    grant,
                ),
            ).rowcount

            if grant:
                inserted = db.execute(
                    """
                    INSERT INTO chat_consents VALUES (?,?,?,?,?,?,?,NULL)
                    ON CONFLICT DO NOTHING
                    """,
                    (
                        workspace,
                        customer,
                        purpose,
                        PURPOSES[purpose],
                        notice_version,
                        conversation["id"],
                        time.time(),
                    ),
                ).rowcount

                changed = changed or inserted

            if changed:
                self._activity(
                    db,
                    workspace,
                    "customer",
                    "consent_granted" if grant else "consent_withdrawn",
                    customer=customer,
                    purpose=purpose,
                    conversation=conversation["id"],
                )

    @staticmethod
    def _has_consent(db, workspace, customer, purpose):
        return db.execute(
            """
            SELECT 1 FROM chat_consents WHERE workspace=? AND customer_id=? AND purpose=?
            AND withdrawn_at IS NULL
            """,
            (
                workspace,
                customer,
                purpose,
            ),
        ).fetchone() is not None

    @staticmethod
    def _requirements(requirements):
        """Strict validation for lead/report creation."""
        normalised = validate_requirements(
            requirements,
            require_transaction=True,
        )

        return json.dumps(
            normalised,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )

    def create_or_update_lead(self, workspace, token, request_id, requirements):
        if not re.fullmatch(r"[A-Za-z0-9_-]{12,80}", request_id):
            raise CRMError("invalid_request_id")

        payload = self._requirements(requirements)
        fingerprint = self.store.digest(payload)

        with self.transaction() as db:
            if not self._has_report_outbox(db):
                raise CRMError("report_migration_required")

            conversation = self._conversation(db, token, workspace)
            customer = conversation["customer_id"]
            ref = conversation["id"]

            if conversation["workspace"] != workspace or not customer:
                raise CRMError("identity_required")

            prior = db.execute(
                """
                SELECT conversation_id,fingerprint,lead_id FROM chat_intake_requests
                WHERE workspace=? AND request_id=?
                """,
                (
                    workspace,
                    request_id,
                ),
            ).fetchone()

            if prior:
                if (
                    prior["conversation_id"],
                    prior["fingerprint"],
                ) != (
                    ref,
                    fingerprint,
                ):
                    raise CRMError("idempotency_conflict")

                return prior["lead_id"]

            if not self._has_consent(db, workspace, customer, "advisor_share"):
                raise CRMError("consent_required")

            lead = db.execute(
                """
                SELECT id,conversation_id FROM chat_leads WHERE workspace=? AND customer_id=? AND closed_at IS NULL
                """,
                (
                    workspace,
                    customer,
                ),
            ).fetchone()

            lead_id = lead["id"] if lead else uuid4().hex

            if not lead:
                stage = db.execute(
                    """
                    SELECT id FROM chat_stages WHERE workspace=? AND terminal=0 ORDER BY position,id LIMIT 1
                    """,
                    (workspace,),
                ).fetchone()

                if not stage:
                    raise CRMError("stage_configuration_required")

                db.execute(
                    """
                    INSERT INTO chat_leads(id,workspace,customer_id,conversation_id,stage,created_at)
                    VALUES (?,?,?,?,?,?)
                    """,
                    (
                        lead_id,
                        workspace,
                        customer,
                        ref,
                        stage["id"],
                        time.time(),
                    ),
                )

            db.execute(
                "INSERT INTO chat_intake_requests VALUES (?,?,?,?,?)",
                (
                    workspace,
                    request_id,
                    ref,
                    fingerprint,
                    lead_id,
                ),
            )

            db.execute(
                "INSERT INTO chat_requirements VALUES (?,?,?,?,?)",
                (
                    workspace,
                    lead_id,
                    ref,
                    payload,
                    time.time(),
                ),
            )

            self._activity(
                db,
                workspace,
                "customer",
                "requirements_updated" if lead else "lead_created",
                lead=lead_id,
                customer=customer,
                conversation=ref,
            )

            now = time.time()

            db.execute(
                """
                INSERT OR IGNORE INTO chat_report_outbox
                (id,workspace,lead_id,customer_id,conversation_id,next_attempt_at,created_at,updated_at)
                VALUES (?,?,?,?,?,?,?,?)
                """,
                (
                    uuid4().hex,
                    workspace,
                    lead_id,
                    customer,
                    lead["conversation_id"] if lead else ref,
                    now,
                    now,
                    now,
                ),
            )

            return lead_id

    @staticmethod
    def _has_report_outbox(db):
        return db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_report_outbox'"
        ).fetchone() is not None

    def claim_report(self, *, now=None):
        """Atomically lease a due report. Only the exact lease may complete it."""
        now = time.time() if now is None else now

        with self.transaction() as db:
            if not self._has_report_outbox(db):
                raise CRMError("report_migration_required")

            row = db.execute(
                """
                SELECT o.* FROM chat_report_outbox o JOIN chat_services s ON s.id=o.workspace
                WHERE ((o.status IN ('pending','failed') AND o.next_attempt_at<=?)
                   OR (o.status='processing' AND o.updated_at<=?)) AND o.attempts<5
                  AND s.enabled=1
                ORDER BY o.next_attempt_at,o.created_at LIMIT 1
                """,
                (
                    now,
                    now - 600,
                ),
            ).fetchone()

            if not row:
                return None

            lease = uuid4().hex

            db.execute(
                """
                UPDATE chat_report_outbox SET status='processing',lease_id=?,attempts=attempts+1,
                    last_error=NULL,updated_at=? WHERE id=?
                """,
                (
                    lease,
                    now,
                    row["id"],
                ),
            )

            return {
                **dict(row),
                "lease_id": lease,
                "attempts": row["attempts"] + 1,
            }

    def report_payload(self, workspace, lead_id, *, encryption_key=None):
        """Return minimum report facts; reveal phone only with both live consents."""
        with self.transaction(write=False) as db:
            service = self._service(db, workspace)

            if not service["enabled"]:
                raise CRMError("service_disabled")

            lead = self._lead(db, workspace, lead_id)

            requirements = db.execute(
                """
                SELECT payload FROM chat_requirements WHERE workspace=? AND lead_id=?
                ORDER BY rowid DESC LIMIT 1
                """,
                (
                    workspace,
                    lead_id,
                ),
            ).fetchone()

            if not requirements or not self._has_consent(db, workspace, lead["customer_id"], "advisor_share"):
                raise CRMError("consent_required")

            phone = None

            if encryption_key and self._has_consent(db, workspace, lead["customer_id"], "phone_contact"):
                identity = db.execute(
                    """
                    SELECT contact_ciphertext FROM chat_identities
                    WHERE workspace=? AND customer_id=? AND identity_kind='mobile'
                    """,
                    (
                        workspace,
                        lead["customer_id"],
                    ),
                ).fetchone()

                if identity and identity[0]:
                    phone = Fernet(encryption_key).decrypt(identity[0].encode()).decode()

            return {
                "service_id": workspace,
                "owner_advisor_id": service["owner_id"],
                "owner_id": service["owner_id"],
                "assistant_id": service["assistant_id"],
                "assistant_bot_id": service["assistant_bot_id"],
                "bale_bot_id": service["bale_bot_id"],
                "customer_id": lead["customer_id"],
                "conversation_id": lead["conversation_id"],
                "lead_id": lead_id,
                "requirements": json.loads(requirements[0]),
                "phone": phone,
            }

    def finish_report(self, report_id, lease_id, *, sent, error=None, now=None):
        now = time.time() if now is None else now

        with self.transaction() as db:
            row = db.execute(
                """
                SELECT * FROM chat_report_outbox WHERE id=? AND lease_id=? AND status='processing'
                """,
                (
                    report_id,
                    lease_id,
                ),
            ).fetchone()

            if not row:
                raise CRMError("report_lease_lost")

            status = "sent" if sent else "failed"
            delay = 0 if sent else report_retry_delay(row["attempts"])

            db.execute(
                """
                UPDATE chat_report_outbox SET status=?,lease_id=NULL,last_error=?,next_attempt_at=?,
                    updated_at=?,sent_at=? WHERE id=?
                """,
                (
                    status,
                    None if sent else (error or "reporter_unavailable")[:100],
                    now + delay,
                    now,
                    now if sent else None,
                    report_id,
                ),
            )

            self._activity(
                db,
                row["workspace"],
                "reporter.worker",
                "report_sent" if sent else "report_failed",
                lead=row["lead_id"],
                customer=row["customer_id"],
                attempts=row["attempts"],
                error=None if sent else (error or "reporter_unavailable")[:100],
            )

    def configure_stage(self, workspace, actor, stage, label, position, terminal):
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", stage) or not 1 <= len(label.strip()) <= 64:
            raise CRMError("invalid_stage")

        if not 0 <= position <= 1000:
            raise CRMError("invalid_stage")

        with self.transaction() as db:
            self._service(db, workspace)

            if db.execute(
                """
                SELECT 1 FROM chat_leads WHERE workspace=? AND stage=? AND (closed_at IS NOT NULL)<>?
                """,
                (
                    workspace,
                    stage,
                    terminal,
                ),
            ).fetchone():
                raise CRMError("stage_in_use")

            db.execute(
                """
                INSERT INTO chat_stages(workspace,id,label,position,terminal) VALUES (?,?,?,?,?)
                ON CONFLICT(workspace,id) DO UPDATE SET label=excluded.label,position=excluded.position,
                    terminal=excluded.terminal
                """,
                (
                    workspace,
                    stage,
                    label.strip(),
                    position,
                    terminal,
                ),
            )

            self._activity(
                db,
                workspace,
                actor,
                "stage_configured",
                stage=stage,
            )

    def _lead(self, db, workspace, lead_id):
        self._service(db, workspace)

        lead = db.execute(
            "SELECT * FROM chat_leads WHERE workspace=? AND id=?",
            (
                workspace,
                lead_id,
            ),
        ).fetchone()

        if not lead:
            raise CRMError("lead_not_found")

        return lead

    def move_lead(self, workspace, actor, lead_id, stage, reason):
        with self.transaction() as db:
            lead = self._lead(db, workspace, lead_id)

            target = db.execute(
                "SELECT terminal FROM chat_stages WHERE workspace=? AND id=?",
                (
                    workspace,
                    stage,
                ),
            ).fetchone()

            if not target or lead["closed_at"] is not None or reason not in (
                {"lost", "finalized"} if target["terminal"] else {"progress"}
            ):
                raise CRMError("invalid_transition")

            if lead["stage"] != stage:
                db.execute(
                    "UPDATE chat_leads SET stage=?,closed_at=? WHERE workspace=? AND id=?",
                    (
                        stage,
                        time.time() if target["terminal"] else None,
                        workspace,
                        lead_id,
                    ),
                )

                self._activity(
                    db,
                    workspace,
                    actor,
                    "stage_changed",
                    lead=lead_id,
                    previous_stage=lead["stage"],
                    stage=stage,
                    reason=reason,
                )

    def record_activity(self, workspace, actor, lead_id, action):
        if action not in ACTIVITIES:
            raise CRMError("invalid_activity")

        with self.transaction() as db:
            if self._lead(db, workspace, lead_id)["closed_at"]:
                raise CRMError("invalid_transition")

            self._activity(
                db,
                workspace,
                actor,
                action,
                lead=lead_id,
            )

    def reveal_phone(self, workspace, actor, lead_id, *, encryption_key):
        with self.transaction() as db:
            lead = self._lead(db, workspace, lead_id)
            customer = lead["customer_id"]

            phone = db.execute(
                """
                SELECT contact_ciphertext FROM chat_identities WHERE workspace=? AND customer_id=? AND identity_kind='mobile'
                """,
                (
                    workspace,
                    customer,
                ),
            ).fetchone()

            if not phone or not phone[0] or lead["closed_at"]:
                raise CRMError("contact_unavailable")

            if not all(
                self._has_consent(db, workspace, customer, purpose)
                for purpose in ("advisor_share", "phone_contact")
            ):
                raise CRMError("consent_required")

            contact = Fernet(encryption_key).decrypt(phone[0].encode()).decode()

            self._activity(
                db,
                workspace,
                actor,
                "contact_revealed",
                lead=lead_id,
            )

            return contact

    def report_reference(self, workspace, lead_id):
        """Data-only Reporter handoff. Caller must authorize the service through the live directory."""
        with self.transaction(write=False) as db:
            service = self._service(db, workspace)
            lead = self._lead(db, workspace, lead_id)

            return {
                "service_id": service["id"],
                "owner_advisor_id": service["owner_id"],
                "assistant_id": service["assistant_id"],
                "assistant_bot_id": service["assistant_bot_id"],
                "bale_bot_id": service["bale_bot_id"],
                "customer_id": lead["customer_id"],
                "conversation_id": lead["conversation_id"],
                "lead_id": lead["id"],
            }

    def report_delivery(self, workspace, lead_id):
        with self.transaction(write=False) as db:
            self._lead(db, workspace, lead_id)

            if not self._has_report_outbox(db):
                return None

            row = db.execute(
                """
                SELECT status,attempts,last_error,next_attempt_at,sent_at
                FROM chat_report_outbox WHERE workspace=? AND lead_id=?
                """,
                (
                    workspace,
                    lead_id,
                ),
            ).fetchone()

            return dict(row) if row else None

    def snapshot(self, workspace, *, page=1):
        with self.transaction(write=False) as db:
            self._service(db, workspace)
            offset = (page - 1) * 100

            if self._has_report_outbox(db):
                report_fields = (
                    "o.status AS report_status,o.attempts AS report_attempts,"
                    "o.last_error AS report_error,o.next_attempt_at AS report_next_attempt_at"
                )
                report_join = (
                    "LEFT JOIN chat_report_outbox o ON o.workspace=l.workspace AND o.lead_id=l.id"
                )
            else:
                report_fields = (
                    "NULL AS report_status,NULL AS report_attempts,NULL AS report_error,"
                    "NULL AS report_next_attempt_at"
                )
                report_join = ""

            leads = [
                dict(row)
                for row in db.execute(
                    f"""
                    SELECT l.id,l.stage,l.closed_at,l.customer_id,l.conversation_id,
                         {report_fields},
                         (SELECT r.payload FROM chat_requirements r WHERE r.workspace=l.workspace AND r.lead_id=l.id
                          ORDER BY r.rowid DESC LIMIT 1) AS requirements
                    FROM chat_leads l {report_join} WHERE l.workspace=?
                    ORDER BY l.created_at DESC,l.id DESC LIMIT 101 OFFSET ?
                    """,
                    (
                        workspace,
                        offset,
                    ),
                )
            ]

            customers = [
                dict(row)
                for row in db.execute(
                    """
                    SELECT c.id, (SELECT group_concat(i.identity_kind, ', ') FROM chat_identities i
                        WHERE i.workspace=c.workspace AND i.customer_id=c.id) AS identities,
                        (SELECT count(*) FROM chat_conversations v
                         WHERE v.workspace=c.workspace AND v.customer_id=c.id) AS conversations,
                        (SELECT group_concat(s.purpose, ', ') FROM chat_consents s
                         WHERE s.workspace=c.workspace AND s.customer_id=c.id
                         AND s.withdrawn_at IS NULL) AS consents
                    FROM chat_customers c WHERE c.workspace=?
                    ORDER BY c.created_at DESC,c.id DESC LIMIT 101 OFFSET ?
                    """,
                    (
                        workspace,
                        offset,
                    ),
                )
            ]

            activities = [
                dict(row)
                for row in db.execute(
                    """
                    SELECT * FROM chat_activities WHERE workspace=? ORDER BY id DESC LIMIT 101 OFFSET ?
                    """,
                    (
                        workspace,
                        offset,
                    ),
                )
            ]

            return {
                "leads": leads[:100],
                "customers": customers[:100],
                "activities": activities[:100],
                "has_more": any(len(rows) > 100 for rows in (leads, customers, activities)),
                "stages": [
                    dict(row)
                    for row in db.execute(
                        """
                        SELECT id,label,position,terminal FROM chat_stages WHERE workspace=? ORDER BY position,id
                        """,
                        (workspace,),
                    )
                ],
            }

    def reserve_usage(self, workspace, token, attempt_id, billing_month, model, upper_bound):
        """Reserve a verified worst-case bound before any future paid transport."""
        # Usage records must use the same canonical model id as the transport.
        # Older callers supplied the OpenAI-style provider prefix.
        model = str(model or "").strip().removeprefix("openai/")
        if not model:
            raise CRMError("invalid_reservation")
        if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", billing_month) or not 0 < upper_bound <= BUDGET_MICROS:
            raise CRMError("invalid_reservation")

        with self.transaction() as db:
            conversation = self._conversation(db, token, workspace)

            if conversation["workspace"] != workspace:
                raise CRMError("conversation_unavailable")

            if db.execute("SELECT 1 FROM chat_usage WHERE id=?", (attempt_id,)).fetchone():
                raise CRMError("attempt_exists")

            used = db.execute(
                """
                SELECT COALESCE(sum(COALESCE(reconciled_usd_micros,
                        max(reserved_usd_micros,COALESCE(reported_usd_micros,0)))),0)
                FROM chat_usage WHERE billing_month=? AND chargeable=1
                """,
                (billing_month,),
            ).fetchone()[0]

            if used + upper_bound > BUDGET_MICROS:
                raise CRMError("budget_exhausted")

            db.execute(
                """
                INSERT INTO chat_usage(id,workspace,conversation_id,billing_month,model,reserved_usd_micros)
                VALUES (?,?,?,?,?,?)
                """,
                (
                    attempt_id,
                    workspace,
                    conversation["id"],
                    billing_month,
                    model,
                    upper_bound,
                ),
            )

    def record_usage(
        self,
        workspace,
        attempt_id,
        *,
        input_tokens=None,
        output_tokens=None,
        cached_tokens=None,
        provider_request_id=None,
        estimated=None,
        reported=None,
        reconciled=None,
        never_dispatched=False,
    ):
        """Trusted billing evidence only. Missing or estimated usage does not release a hold."""
        amounts = (
            input_tokens,
            output_tokens,
            cached_tokens,
            estimated,
            reported,
            reconciled,
        )

        if any(value is not None and (type(value) is not int or not 0 <= value <= 10**12) for value in amounts):
            raise CRMError("invalid_usage")

        with self.transaction() as db:
            self._service(db, workspace)

            row = db.execute(
                "SELECT * FROM chat_usage WHERE workspace=? AND id=?",
                (
                    workspace,
                    attempt_id,
                ),
            ).fetchone()

            if not row:
                raise CRMError("attempt_not_found")

            if never_dispatched:
                if any(
                    value is not None
                    for value in (
                        *amounts,
                        provider_request_id,
                        row["input_tokens"],
                        row["output_tokens"],
                        row["cached_tokens"],
                        row["provider_request_id"],
                        row["estimated_usd_micros"],
                        row["reported_usd_micros"],
                        row["reconciled_usd_micros"],
                    )
                ):
                    raise CRMError("usage_conflict")

                db.execute(
                    "UPDATE chat_usage SET chargeable=0 WHERE id=?",
                    (attempt_id,),
                )

                return

            if not row["chargeable"]:
                raise CRMError("usage_conflict")

            db.execute(
                """
                UPDATE chat_usage SET input_tokens=COALESCE(?,input_tokens),
                    output_tokens=COALESCE(?,output_tokens),cached_tokens=COALESCE(?,cached_tokens),
                    provider_request_id=COALESCE(?,provider_request_id),
                    estimated_usd_micros=COALESCE(?,estimated_usd_micros),
                    reported_usd_micros=CASE WHEN ? IS NULL THEN reported_usd_micros
                        ELSE max(?,COALESCE(reported_usd_micros,0)) END,
                    reconciled_usd_micros=COALESCE(?,reconciled_usd_micros) WHERE id=?
                """,
                (
                    input_tokens,
                    output_tokens,
                    cached_tokens,
                    provider_request_id,
                    estimated,
                    reported,
                    reported,
                    reconciled,
                    attempt_id,
                ),
            )

    @staticmethod
    def _service(db, workspace):
        row = db.execute(
            "SELECT * FROM chat_services WHERE id=?",
            (workspace,),
        ).fetchone()

        if not row:
            raise CRMError("service_not_found")

        return row

    def service_for_assistant(self, assistant_id):
        with self.transaction(write=False) as db:
            row = db.execute(
                "SELECT * FROM chat_services WHERE assistant_id=?",
                (assistant_id,),
            ).fetchone()

            return dict(row) if row else None

    def service_catalog(self):
        with self.transaction(write=False) as db:
            return [
                dict(row)
                for row in db.execute(
                    """
                    SELECT id,assistant_bot_id,bale_bot_id,owner_id,enabled,link_enabled
                    FROM chat_services ORDER BY assistant_bot_id
                    """
                )
            ]

    def public_service(self, public_key):
        with self.transaction(write=False) as db:
            row = db.execute(
                """
                SELECT * FROM chat_services WHERE public_key=? AND enabled=1 AND link_enabled=1
                """,
                (public_key,),
            ).fetchone()

            return dict(row) if row else None

    def configure_service(self, assistant_id, assistant_bot_id, bale_bot_id, owner_id, actor, *, enabled, link_enabled):
        """Only an authorized management handler may supply the verified directory tuple."""
        with self.transaction() as db:
            row = db.execute(
                "SELECT * FROM chat_services WHERE assistant_id=?",
                (assistant_id,),
            ).fetchone()

            if row and (
                row["owner_id"],
                row["assistant_bot_id"],
                row["bale_bot_id"],
            ) != (
                owner_id,
                assistant_bot_id,
                bale_bot_id,
            ):
                raise CRMError("ownership_changed")

            if not row:
                if db.execute(
                    "SELECT 1 FROM chat_services WHERE owner_id=?",
                    (owner_id,),
                ).fetchone():
                    raise CRMError("owner_already_has_service")

                workspace = uuid4().hex

                db.execute(
                    "INSERT INTO chat_services VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        workspace,
                        assistant_id,
                        assistant_bot_id,
                        bale_bot_id,
                        owner_id,
                        uuid4().hex,
                        enabled,
                        link_enabled,
                        time.time(),
                    ),
                )

                db.execute(
                    "INSERT INTO chat_stages(workspace,id,label,position,terminal) VALUES (?,?,?,?,?)",
                    (
                        workspace,
                        "new",
                        "جدید",
                        0,
                        0,
                    ),
                )

            else:
                workspace = row["id"]

                db.execute(
                    "UPDATE chat_services SET enabled=?,link_enabled=? WHERE id=?",
                    (
                        enabled,
                        link_enabled,
                        workspace,
                    ),
                )

            self._activity(
                db,
                workspace,
                actor,
                "service_configured",
                enabled=enabled,
                link_enabled=link_enabled,
            )

            return dict(self._service(db, workspace))

    def usage_summary(self, workspace):
        with self.transaction(write=False) as db:
            self._service(db, workspace)

            return [
                dict(row)
                for row in db.execute(
                    """
                    SELECT billing_month, count(*) AS attempts, sum(input_tokens) AS input_tokens,
                           sum(output_tokens) AS output_tokens, sum(cached_tokens) AS cached_tokens,
                           sum(estimated_usd_micros) AS estimated, sum(reported_usd_micros) AS reported,
                           sum(reconciled_usd_micros) AS reconciled,
                           sum(CASE WHEN chargeable=1 AND reconciled_usd_micros IS NULL
                               THEN max(reserved_usd_micros,COALESCE(reported_usd_micros,0)) ELSE 0 END) AS held
                    FROM chat_usage WHERE workspace=? GROUP BY billing_month ORDER BY billing_month DESC LIMIT 12
                    """,
                    (workspace,),
                )
            ]

    def service_stats(self, workspace):
        with self.transaction(write=False) as db:
            self._service(db, workspace)

            return dict(
                db.execute(
                    """
                    SELECT
                        (SELECT count(*) FROM chat_conversations WHERE workspace=?) AS conversations,
                        (SELECT count(*) FROM chat_customers WHERE workspace=?) AS customers,
                        (SELECT count(*) FROM chat_leads WHERE workspace=?) AS leads
                    """,
                    (
                        workspace,
                        workspace,
                        workspace,
                    ),
                ).fetchone()
            )
