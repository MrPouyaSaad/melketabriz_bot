"""Organization-only intake using the existing AI Chat identity and consent store."""
import json
import hashlib
import os
import re
import sqlite3
import time
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken

from ai_chat.core.ai_chat_crm import (
    ChatCRM,
    CRMError,
    PURPOSES,
    conversation_requirements,
    merge_requirements,
    report_retry_delay,
    search_requirements,
)
from ai_chat.core.ai_chat_store import CENTRAL_WORKSPACE, central_available


VISIT_REPORT_MAX_ATTEMPTS = 5
VISIT_REPORT_LEASE_SECONDS = 600

DEFAULT_PREFERENCES = {
    "contact_method": "chat",
    "priorities": [],
}

NOTICE = "melketabriz-visit-v1"

NOTICE_TEXT = {
    "advisor_share": (
        "اجازه می‌دهم نیازهای ثبت‌شده‌ام برای بررسی این درخواست "
        "در اختیار تیم مجاز ملک تبریز قرار گیرد."
    ),
    "phone_contact": (
        "اجازه می‌دهم مالک مجاز ملک تبریز برای هماهنگی همین درخواست "
        "از شمارهٔ تأییدشده‌ام استفاده کند."
    ),
    "viewing": (
        "اجازه می‌دهم درخواست بازدید صریح من در صندوق ملک تبریز ثبت "
        "و برای هماهنگی بررسی شود."
    ),
}


def visit_outbox_available(db):
    return db.execute(
        """
        SELECT 1 FROM sqlite_master
        WHERE type='table' AND name='chat_central_visit_outbox'
        """
    ).fetchone() is not None


def summarize_visit_needs(payload):
    """Return a minimum, privacy-safe visit summary."""
    if not isinstance(payload, dict):
        return {}

    summary = {
        key: payload[key]
        for key in (
            "transaction",
            "property_type",
            "budget_min",
            "budget_max",
            "area_min",
            "area_max",
            "monthly_rent_max",
            "full_mortgage",
            "whole_city",
        )
        if key in payload
    }

    summary["area_count"] = len(payload.get("area_ids", []))
    summary["hard_constraint_count"] = len(
        payload.get("hard_constraints", [])
    )

    return summary


SALE_WORKFLOW_STATUSES = (
    "submitted",
    "awaiting_acceptance",
    "accepted",
    "contact_pending",
    "contacted",
    "valuation_pending",
    "valuation_done",
    "legal_pending",
    "price_pending",
    "file_approval",
    "published",
    "marketing",
    "negotiation",
    "deal",
    "seller_cancelled",
    "sold_externally",
    "suspended",
)

# Persian labels for the seller form categories. Mirrors
# ai_chat.core.ai_chat_flow.SALE_PROPERTY_LABELS_FA; kept local so the CRM
# write path never imports the chat flow.
SALE_PROPERTY_LABELS_FA = {
    "apartment": "آپارتمان مسکونی",
    "house": "حیاط ویلایی",
    "land": "زمین / ملک کلنگی",
    "old_property": "ملک کلنگی",
    "building": "ساختمان یکجا",
    "villa_garden": "ویلا / زمین ویلایی",
    "garden_farm": "باغ / زمین کشاورزی",
    "shop": "مغازه / تجاری",
    "office": "دفتر کار",
    "industrial": "کارخانه",
    "concrete_industrial": "سوله / صنعتی",
    "presale": "پیش فروش",
    "other": "سایر املاک",
}
# CRM workflow statuses (section 10 of the seller management spec).
SALE_WORKFLOW_FA = {
    "submitted": "درخواست فروش ثبت شده",
    "awaiting_acceptance": "در انتظار پذیرش",
    "accepted": "پذیرفته شده",
    "contact_pending": "تماس برقرار نشده",
    "contacted": "تماس موفق",
    "valuation_pending": "در انتظار کارشناسی",
    "valuation_done": "کارشناسی انجام شده",
    "legal_pending": "در انتظار بررسی حقوقی",
    "price_pending": "در انتظار توافق قیمت",
    "file_approval": "در انتظار تأیید فایل",
    "published": "تأیید و منتشر شده",
    "marketing": "در حال بازاریابی",
    "negotiation": "در مرحله مذاکره",
    "deal": "معامله شده",
    "seller_cancelled": "انصراف فروشنده",
    "sold_externally": "فروخته شده خارج از مجموعه",
    "suspended": "متوقف یا تعلیق شده",
}
SALE_REQUIREMENT_KEYS = (
    "sell_property_type",
    "sell_property_label",
    "sell_area",
    "sell_area_names",
    "sell_price_min",
    "sell_price_max",
    "sell_price_unknown",
    "sell_price_text",
    "sell_specs",
    "sell_specs_list",
    "sell_timing",
    "sell_budget_min",
    "sell_budget_max",
    "source_path",
    "flow_conversation_id",
)


def sale_outbox_available(db):
    return db.execute(
        """
        SELECT 1 FROM sqlite_master
        WHERE type='table' AND name='chat_central_sale_outbox'
        """
    ).fetchone() is not None


def sale_requests_available(db):
    return db.execute(
        """
        SELECT 1 FROM sqlite_master
        WHERE type='table' AND name='chat_central_sale_requests'
        """
    ).fetchone() is not None


def _sale_text(value, limit=500):
    if value is None:
        return None
    text = str(value).strip()
    return text[:limit] if text else None


def _sale_amount(value):
    if type(value) is int and value >= 0:
        return value
    return None


def _sale_short_amount(amount):
    """39,500,000,000 -> «۳۹٫۵ میلیارد تومان» for owner-facing reports."""
    if not isinstance(amount, (int, float)) or amount <= 0:
        return ""
    trillion = amount / 1_000_000_000_000
    billion = amount / 1_000_000_000

    def _trim(number):
        return f"{number:.2f}".rstrip("0").rstrip(".").replace(".", "٫")

    if amount >= 1_000_000_000_000:
        return f"{_trim(trillion)} تریلیون تومان"
    if amount >= 1_000_000_000:
        return f"{_trim(billion)} میلیارد تومان"
    if amount >= 1_000_000:
        return f"{_trim(amount / 1_000_000)} میلیون تومان"
    return f"{amount:,} تومان"


def format_sale_price_text(payload):
    """Human readable asking price of a sale request snapshot (or None)."""
    if not isinstance(payload, dict):
        return None
    low = _sale_amount(payload.get("sell_price_min"))
    high = _sale_amount(payload.get("sell_price_max"))
    if low is not None and high is not None:
        if low == high:
            return _sale_short_amount(low) or None
        return f"{_sale_short_amount(low)} تا {_sale_short_amount(high)}"
    if low is not None:
        return f"از {_sale_short_amount(low)}"
    if high is not None:
        return f"تا {_sale_short_amount(high)}"
    if payload.get("sell_price_unknown"):
        return payload.get("sell_price_text") or "نیازمند کارشناسی قیمت"
    budget_low = _sale_amount(payload.get("sell_budget_min"))
    budget_high = _sale_amount(payload.get("sell_budget_max"))
    if budget_low is not None and budget_high is not None:
        return _sale_short_amount(budget_low) if budget_low == budget_high else (
            f"{_sale_short_amount(budget_low)} تا {_sale_short_amount(budget_high)}")
    if payload.get("sell_price_text"):
        return payload.get("sell_price_text")
    return None


def normalize_sale_payload(payload):
    """Keep only whitelisted, bounded sale-file fields for storage."""
    if not isinstance(payload, dict):
        raise CRMError("invalid_requirements")
    clean = {}
    property_type = _sale_text(payload.get("sell_property_type"), 64)
    if not property_type or not re.fullmatch(r"[a-z_]{2,64}", property_type):
        raise CRMError("invalid_requirements")
    clean["sell_property_type"] = property_type
    label = _sale_text(payload.get("sell_property_label"), 120)
    if label:
        clean["sell_property_label"] = label
    area = _sale_text(payload.get("sell_area"), 200)
    if area:
        clean["sell_area"] = area
    names = payload.get("sell_area_names")
    if isinstance(names, list):
        names = [_sale_text(name, 80) for name in names]
        names = [name for name in names if name][:20]
        if names:
            clean["sell_area_names"] = names
    low = _sale_amount(payload.get("sell_price_min"))
    high = _sale_amount(payload.get("sell_price_max"))
    if low is not None:
        clean["sell_price_min"] = low
    if high is not None:
        clean["sell_price_max"] = high
    if payload.get("sell_price_unknown") is True:
        clean["sell_price_unknown"] = True
    price_text = _sale_text(payload.get("sell_price_text"), 120)
    if price_text:
        clean["sell_price_text"] = price_text
    specs = _sale_text(payload.get("sell_specs"), 600)
    if specs:
        clean["sell_specs"] = specs
    specs_list = payload.get("sell_specs_list")
    if isinstance(specs_list, list):
        specs_list = list({_sale_text(item, 120) for item in specs_list})
        specs_list = sorted(item for item in specs_list if item)[:12]
        if specs_list:
            clean["sell_specs_list"] = specs_list
    timing = _sale_text(payload.get("sell_timing"), 80)
    if timing:
        clean["sell_timing"] = timing
    budget_low = _sale_amount(payload.get("sell_budget_min"))
    budget_high = _sale_amount(payload.get("sell_budget_max"))
    if budget_low is not None:
        clean["sell_budget_min"] = budget_low
    if budget_high is not None:
        clean["sell_budget_max"] = budget_high
    source = _sale_text(payload.get("source_path"), 32)
    if source:
        clean["source_path"] = source
    conversation = _sale_text(payload.get("flow_conversation_id"), 120)
    if conversation:
        clean["flow_conversation_id"] = conversation
    return clean


def summarize_sale_needs(payload):
    """Minimum privacy-safe sale summary for owner-facing listings."""
    if not isinstance(payload, dict):
        return {}
    return {
        key: payload[key]
        for key in SALE_REQUIREMENT_KEYS
        if key in payload
    }


class CentralCRM(ChatCRM):
    def _conversation(self, db, token, workspace):
        if workspace != CENTRAL_WORKSPACE or not central_available(db):
            raise CRMError("conversation_unavailable")

        row = db.execute(
            """
            SELECT c.*
            FROM chat_conversations c
            JOIN sessions s ON s.id=c.session_id
            WHERE s.id=? AND s.expires>? AND c.workspace=?
            """,
            (
                self.store.digest(token),
                time.time(),
                CENTRAL_WORKSPACE,
            ),
        ).fetchone()

        if row is None:
            raise CRMError("conversation_unavailable")

        return row

    def _conversation_any_owner(self, db, token, workspace):
        """Like _conversation, but also accepts a conversation whose customer
        is not linked yet (the session cookie is the only credential there)."""
        if workspace != CENTRAL_WORKSPACE or not central_available(db):
            raise CRMError("conversation_unavailable")

        row = db.execute(
            """
            SELECT c.*
            FROM chat_conversations c
            JOIN sessions s ON s.id=c.session_id
            WHERE s.id=? AND s.expires>? AND c.workspace=?
            """,
            (
                self.store.digest(token),
                time.time(),
                CENTRAL_WORKSPACE,
            ),
        ).fetchone()

        if row is None:
            raise CRMError("conversation_unavailable")

        return row

    def reference(self, token):
        with self.transaction(write=False) as db:
            return self._conversation(
                db,
                token,
                CENTRAL_WORKSPACE,
            )["id"]

    @staticmethod
    def _load_case(db, conversation_id):
        return db.execute(
            """
            SELECT *
            FROM chat_central_cases
            WHERE conversation_id=?
            """,
            (conversation_id,),
        ).fetchone()

    @staticmethod
    def _preferences(case):
        if not case or not case["preferences"]:
            return dict(DEFAULT_PREFERENCES)

        try:
            saved = json.loads(case["preferences"])
        except (TypeError, ValueError):
            saved = {}

        if not isinstance(saved, dict):
            saved = {}

        priorities = saved.get("priorities")

        if not isinstance(priorities, list):
            priorities = []

        contact_method = saved.get("contact_method")

        if contact_method not in {"chat", "phone"}:
            contact_method = "chat"

        return {
            **DEFAULT_PREFERENCES,
            **saved,
            "contact_method": contact_method,
            "priorities": list(
                dict.fromkeys(
                    item
                    for item in priorities
                    if item
                    in {
                        "price",
                        "location",
                        "size",
                        "parking",
                        "elevator",
                        "condition",
                    }
                )
            ),
        }

    def save_needs(self, token, requirements, preferences):
        """
        Save an explicit intake form.

        Unlike live conversation memory, the explicit intake form must include
        a valid transaction type.
        """
        payload = self._requirements(requirements)
        preferences = {
            **DEFAULT_PREFERENCES,
            **(preferences or {}),
        }

        if preferences.get("contact_method") not in {"chat", "phone"}:
            raise CRMError("invalid_preferences")

        priorities = preferences.get("priorities", [])

        if (
            not isinstance(priorities, list)
            or len(priorities) > 6
            or any(
                item
                not in {
                    "price",
                    "location",
                    "size",
                    "parking",
                    "elevator",
                    "condition",
                }
                for item in priorities
            )
        ):
            raise CRMError("invalid_preferences")

        preferences["priorities"] = list(dict.fromkeys(priorities))

        with self.transaction() as db:
            row = self._conversation(
                db,
                token,
                CENTRAL_WORKSPACE,
            )

            now = time.time()

            db.execute(
                """
                INSERT INTO chat_central_cases(
                    conversation_id,
                    requirements,
                    preferences,
                    updated_at
                )
                VALUES (?,?,?,?)
                ON CONFLICT(conversation_id) DO UPDATE SET
                    requirements=excluded.requirements,
                    preferences=excluded.preferences,
                    updated_at=excluded.updated_at
                WHERE requirements<>excluded.requirements
                   OR preferences<>excluded.preferences
                """,
                (
                    row["id"],
                    payload,
                    json.dumps(
                        preferences,
                        sort_keys=True,
                        ensure_ascii=False,
                    ),
                    now,
                ),
            )

            return row["id"]

    def merge_conversation_needs(
        self,
        token,
        changes,
        priorities,
        expected_version,
    ):
        """
        Merge one extracted customer-message delta into conversation memory.

        Partial needs are valid. A customer may first state the area and
        building requirements, then provide budget, and finally confirm
        purchase or rent.

        The latest delta is applied to the newest saved state. A stale
        expected_version does not discard the customer's latest message.
        Suggestions remain version-bound elsewhere.
        """
        changes = conversation_requirements(changes or {})

        if priorities is not None:
            if (
                not isinstance(priorities, list)
                or len(priorities) > 6
                or any(
                    item
                    not in {
                        "price",
                        "location",
                        "size",
                        "parking",
                        "elevator",
                        "condition",
                    }
                    for item in priorities
                )
            ):
                raise CRMError("invalid_preferences")

            priorities = list(dict.fromkeys(priorities))

        with self.transaction() as db:
            row = self._conversation(
                db,
                token,
                CENTRAL_WORKSPACE,
            )

            case = self._load_case(db, row["id"])

            if case:
                try:
                    raw_saved = json.loads(case["requirements"])
                except (TypeError, ValueError):
                    raise CRMError("invalid_requirements") from None
            else:
                raw_saved = {}

            saved = conversation_requirements(raw_saved)
            needs = merge_requirements(saved, changes)

            prefs = self._preferences(case)
            original_preferences = json.dumps(
                prefs,
                sort_keys=True,
                ensure_ascii=False,
            )

            if priorities is not None:
                prefs["priorities"] = priorities

            updated_preferences = json.dumps(
                prefs,
                sort_keys=True,
                ensure_ascii=False,
            )

            if (
                not case
                or needs != saved
                or updated_preferences != original_preferences
            ):
                now = time.time()

                db.execute(
                    """
                    INSERT INTO chat_central_cases(
                        conversation_id,
                        requirements,
                        preferences,
                        updated_at
                    )
                    VALUES (?,?,?,?)
                    ON CONFLICT(conversation_id) DO UPDATE SET
                        requirements=excluded.requirements,
                        preferences=excluded.preferences,
                        updated_at=excluded.updated_at
                    """,
                    (
                        row["id"],
                        json.dumps(
                            needs,
                            sort_keys=True,
                            ensure_ascii=False,
                        ),
                        updated_preferences,
                        now,
                    ),
                )

            return needs

    @staticmethod
    def _permission(db, customer, purpose):
        if not customer:
            return False

        return bool(
            db.execute(
                """
                SELECT 1
                FROM chat_consents
                WHERE workspace=?
                  AND customer_id=?
                  AND purpose=?
                  AND notice_version=?
                  AND withdrawn_at IS NULL
                """,
                (
                    CENTRAL_WORKSPACE,
                    customer,
                    purpose,
                    NOTICE,
                ),
            ).fetchone()
        )

    @staticmethod
    def _mobile_verified(db, customer):
        if not customer:
            return False

        return bool(
            db.execute(
                """
                SELECT 1
                FROM chat_identities
                WHERE workspace=?
                  AND customer_id=?
                  AND identity_kind='mobile'
                  AND contact_ciphertext IS NOT NULL
                """,
                (
                    CENTRAL_WORKSPACE,
                    customer,
                ),
            ).fetchone()
        )

    @staticmethod
    def _contact_registered(db, customer):
        """True when this customer has a recorded public-chat registration.

        Older registrations could lose their chat_identities row because
        INSERT OR IGNORE skipped a duplicate mobile key. The intake row still
        proves registration, so a valid visit request must not fail with a
        false visit_not_qualified 409.
        """
        if not customer:
            return False
        return db.execute(
            "SELECT 1 FROM chat_customer_intake WHERE workspace=? AND customer_id=?",
            (CENTRAL_WORKSPACE, customer),
        ).fetchone() is not None

    @classmethod
    def _qualified(cls, db, customer):
        return (
            cls._mobile_verified(db, customer)
            or cls._contact_registered(db, customer)
        ) and all(
            cls._permission(db, customer, purpose)
            for purpose in PURPOSES
        )

    def customer_case(self, token):
        with self.transaction(write=False) as db:
            row = self._conversation(
                db,
                token,
                CENTRAL_WORKSPACE,
            )

            case = self._load_case(db, row["id"])

            requirements = None

            if case:
                try:
                    requirements = conversation_requirements(
                        json.loads(case["requirements"])
                    )
                except (TypeError, ValueError):
                    raise CRMError("invalid_requirements") from None

            return {
                "conversation_id": row["id"],
                "requirements": requirements,
                "search_requirements": (
                    search_requirements(requirements)
                    if requirements
                    else None
                ),
                "preferences": (
                    self._preferences(case)
                    if case
                    else dict(DEFAULT_PREFERENCES)
                ),
                "needs_updated_at": (
                    case["updated_at"]
                    if case
                    else None
                ),
                "consents": {
                    kind: self._permission(
                        db,
                        row["customer_id"],
                        kind,
                    )
                    for kind in PURPOSES
                },
                "phone_verified": self._mobile_verified(
                    db,
                    row["customer_id"],
                ),
                "qualified": self._qualified(
                    db,
                    row["customer_id"],
                ),
                "suggested_codes": self._codes(
                    db,
                    row["id"],
                ),
            }

    @staticmethod
    def _codes(db, case_id):
        return [
            row[0]
            for row in db.execute(
                """
                SELECT s.property_code
                FROM chat_central_suggestions s
                JOIN chat_central_cases c
                  ON c.conversation_id=s.conversation_id
                WHERE s.conversation_id=?
                  AND s.needs_updated_at=c.updated_at
                ORDER BY s.created_at,s.property_code
                """,
                (case_id,),
            )
        ]

    def _case(self, db, case_id):
        if not central_available(db):
            raise CRMError("migration_required")

        row = db.execute(
            """
            SELECT
                a.*,
                c.customer_id,
                c.session_id,
                c.workspace
            FROM chat_central_cases a
            JOIN chat_conversations c
              ON c.id=a.conversation_id
            WHERE c.workspace=?
              AND c.id=?
            """,
            (
                CENTRAL_WORKSPACE,
                case_id,
            ),
        ).fetchone()

        if (
            not row
            or not self._permission(
                db,
                row["customer_id"],
                "advisor_share",
            )
        ):
            raise CRMError("conversation_unavailable")

        return row

    def messages(self, case_id):
        """
        Return the consented AI Chat transcript for an authorized manager.

        This is read-only and never exposes the session credential or contact
        data.
        """
        with self.transaction(write=False) as db:
            row = self._case(db, case_id)

            messages = None
            # Prefer persistent chat_messages (survives session expiry/cleanup).
            try:
                exists = db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_messages'"
                ).fetchone()
                if exists:
                    mrows = db.execute(
                        "SELECT message_json FROM chat_messages WHERE conversation_id=? ORDER BY seq, created_at",
                        (case_id,),
                    ).fetchall()
                    loaded = []
                    for (raw,) in mrows:
                        try:
                            loaded.append(json.loads(raw))
                        except (TypeError, ValueError):
                            continue
                    if loaded:
                        messages = loaded
            except Exception:
                messages = None
            if messages is None:
                session = db.execute(
                    """
                    SELECT messages
                    FROM sessions
                    WHERE id=?
                    """,
                    (row["session_id"],),
                ).fetchone() if row["session_id"] else None
                if not session:
                    raise CRMError("conversation_unavailable")
                try:
                    messages = json.loads(session["messages"])
                except (TypeError, ValueError):
                    raise CRMError("conversation_unavailable") from None
                if not isinstance(messages, list):
                    raise CRMError("conversation_unavailable")

            return [
                {
                    key: item[key]
                    for key in (
                        "id",
                        "role",
                        "content",
                        "status",
                    )
                    if key in item
                }
                for item in messages
                if isinstance(item, dict)
            ]

    def record_manager_reply(
        self,
        case_id,
        request_id,
        content,
        actor="customer_relations",
    ):
        """
        Record a manager-authored draft reply without delivering it externally.

        request_id makes retries safe. The stored message is deliberately
        marked draft so no transport can mistake it for a delivered message.
        """
        if not re.fullmatch(
            r"[A-Za-z0-9_-]{12,80}",
            request_id,
        ):
            raise CRMError("invalid_request_id")

        if (
            not isinstance(content, str)
            or not 1 <= len(content.strip()) <= 4000
        ):
            raise CRMError("invalid_reply")

        with self.transaction() as db:
            row = self._case(db, case_id)

            session = db.execute(
                """
                SELECT messages
                FROM sessions
                WHERE id=? AND expires>?
                """,
                (
                    row["session_id"],
                    time.time(),
                ),
            ).fetchone()

            if not session:
                raise CRMError("conversation_unavailable")

            try:
                messages = json.loads(session["messages"])
            except (TypeError, ValueError):
                raise CRMError("conversation_unavailable") from None

            if not isinstance(messages, list):
                messages = []

            for item in messages:
                if (
                    isinstance(item, dict)
                    and item.get("request_id") == request_id
                ):
                    return {
                        "message": {
                            key: item[key]
                            for key in (
                                "id",
                                "role",
                                "content",
                                "status",
                            )
                            if key in item
                        },
                        "replayed": True,
                        "external_delivery": "disabled",
                    }

            message = {
                "id": "mgr_" + uuid4().hex,
                "role": "assistant",
                "content": content.strip(),
                "status": "draft",
                "request_id": request_id,
                "actor": actor,
            }

            messages = (messages + [message])[-40:]

            db.execute(
                """
                UPDATE sessions
                SET messages=?
                WHERE id=?
                """,
                (
                    json.dumps(
                        messages,
                        ensure_ascii=False,
                    ),
                    row["session_id"],
                ),
            )

            self._activity(
                db,
                CENTRAL_WORKSPACE,
                actor,
                "manager_reply_recorded",
                customer=row["customer_id"],
                conversation=case_id,
                request_id=request_id,
                external_delivery="disabled",
            )

            return {
                "message": {
                    key: message[key]
                    for key in (
                        "id",
                        "role",
                        "content",
                        "status",
                    )
                },
                "replayed": False,
                "external_delivery": "disabled",
            }

    def case(self, case_id):
        with self.transaction(write=False) as db:
            row = self._case(db, case_id)

            try:
                requirements = conversation_requirements(
                    json.loads(row["requirements"])
                )
            except (TypeError, ValueError):
                raise CRMError("invalid_requirements") from None

            return {
                "conversation_id": case_id,
                "requirements": requirements,
                "search_requirements": search_requirements(
                    requirements
                ),
                "preferences": self._preferences(row),
                "outcome": row["outcome"],
                "phone_verified": self._mobile_verified(
                    db,
                    row["customer_id"],
                ),
                "updated_at": row["updated_at"],
                "suggested_codes": self._codes(
                    db,
                    case_id,
                ),
            }

    def cases(self):
        with self.transaction(write=False) as db:
            if not central_available(db):
                raise CRMError("migration_required")

            return [
                dict(row)
                for row in db.execute(
                    """
                    SELECT
                        c.id AS conversation_id,
                        a.updated_at,
                        a.outcome
                    FROM chat_central_cases a
                    JOIN chat_conversations c
                      ON c.id=a.conversation_id
                    WHERE c.workspace=?
                      AND EXISTS (
                          SELECT 1
                          FROM chat_consents s
                          WHERE s.workspace=c.workspace
                            AND s.customer_id=c.customer_id
                            AND s.purpose='advisor_share'
                            AND s.notice_version=?
                            AND s.withdrawn_at IS NULL
                      )
                    ORDER BY a.updated_at DESC
                    LIMIT 50
                    """,
                    (
                        CENTRAL_WORKSPACE,
                        NOTICE,
                    ),
                )
            ]

    def suggest(self, case_id, cases_updated_at, codes):
        with self.transaction() as db:
            row = self._case(db, case_id)

            return self._save_suggestions(
                db,
                case_id,
                row,
                cases_updated_at,
                codes,
            )

    def suggest_for_customer(
        self,
        token,
        cases_updated_at,
        codes,
    ):
        with self.transaction() as db:
            case_id = self._conversation(
                db,
                token,
                CENTRAL_WORKSPACE,
            )["id"]

            row = self._load_case(db, case_id)

            return self._save_suggestions(
                db,
                case_id,
                row,
                cases_updated_at,
                codes,
            )

    def _save_suggestions(
        self,
        db,
        case_id,
        row,
        cases_updated_at,
        codes,
    ):
        """
        Bind suggestions to the exact requirements version used for search.

        This prevents an old result set from remaining selectable after the
        customer changes budget, area or another effective requirement.
        """
        if (
            not row
            or row["updated_at"] != cases_updated_at
        ):
            raise CRMError("case_changed")

        cleaned_codes = []

        for code in codes or []:
            code = str(code or "").strip()

            if not re.fullmatch(r"[0-9]{1,32}", code):
                raise CRMError("invalid_property_code")

            cleaned_codes.append(code)

        cleaned_codes = list(dict.fromkeys(cleaned_codes))

        if not cleaned_codes:
            return self._codes(db, case_id)

        now = time.time()

        db.executemany(
            """
            INSERT INTO chat_central_suggestions(
                conversation_id,
                property_code,
                needs_updated_at,
                created_at
            )
            VALUES (?,?,?,?)
            ON CONFLICT(conversation_id,property_code) DO UPDATE SET
                needs_updated_at=excluded.needs_updated_at,
                created_at=excluded.created_at
            """,
            [
                (
                    case_id,
                    code,
                    cases_updated_at,
                    now,
                )
                for code in cleaned_codes
            ],
        )

        return self._codes(db, case_id)

    def outcome(self, case_id, disposition):
        if disposition not in {
            "await_details",
            "review_options",
            "await_customer",
            "closed",
        }:
            raise CRMError("invalid_disposition")

        with self.transaction() as db:
            row = self._case(db, case_id)

            db.execute(
                """
                UPDATE chat_central_cases
                SET outcome=?
                WHERE conversation_id=?
                """,
                (
                    disposition,
                    case_id,
                ),
            )

            self._activity(
                db,
                CENTRAL_WORKSPACE,
                "customer_relations",
                "follow_up_recorded",
                customer=row["customer_id"],
                conversation=case_id,
                disposition=disposition,
            )

    def request_visit(self, token, property_code):
        """
        Create an idempotent pending visit request.

        This method is invoked only after an explicit, session-bound customer
        action. It never infers consent or visit intent from free-form text.
        """
        property_code = str(property_code or "").strip()

        if not re.fullmatch(r"[0-9]{3,32}", property_code):
            raise CRMError("invalid_property_code")

        with self.transaction() as db:
            row = self._conversation(
                db,
                token,
                CENTRAL_WORKSPACE,
            )

            if not self._qualified(
                db,
                row["customer_id"],
            ):
                raise CRMError("visit_not_qualified")

            if property_code not in self._codes(
                db,
                row["id"],
            ):
                raise CRMError("property_not_suggested")

            key = uuid4().hex

            added = self._insert_pending_visit(
                db,
                key,
                row["id"],
                row["customer_id"],
                property_code,
                time.time(),
            )

            if added:
                if not visit_outbox_available(db):
                    raise CRMError("migration_required")

                case = db.execute(
                    """
                    SELECT requirements
                    FROM chat_central_cases
                    WHERE conversation_id=?
                    """,
                    (row["id"],),
                ).fetchone()

                if not case:
                    raise CRMError("conversation_unavailable")

                snapshot = case["requirements"]
                now = time.time()

                has_route = any(
                    column[1] == "reporter_route"
                    for column in db.execute(
                        "PRAGMA table_info(chat_central_visit_outbox)"
                    )
                )

                if has_route:
                    route = "central"
                    if os.getenv("ADVISOR24_AI_CHAT_VISIT_ROUTE") == "ai_chat":
                        route = "ai_chat"
                    elif os.getenv("ADVISOR24_AI_CHAT_REPORTER_ENABLED", "").lower() in {"1", "true", "yes", "on"}:
                        route = "ai_chat"

                    db.execute(
                        """
                        INSERT INTO chat_central_visit_outbox(
                            visit_id,
                            requirements,
                            next_attempt_at,
                            updated_at,
                            reporter_route
                        )
                        VALUES (?,?,?,?,?)
                        """,
                        (
                            key,
                            snapshot,
                            now,
                            now,
                            route,
                        ),
                    )
                else:
                    db.execute(
                        """
                        INSERT INTO chat_central_visit_outbox(
                            visit_id,
                            requirements,
                            next_attempt_at,
                            updated_at
                        )
                        VALUES (?,?,?,?)
                        """,
                        (
                            key,
                            snapshot,
                            now,
                            now,
                        ),
                    )

                self._activity(
                    db,
                    CENTRAL_WORKSPACE,
                    "customer",
                    "visit_readiness_confirmed",
                    customer=row["customer_id"],
                    visit_id=key,
                    property_code=property_code,
                )

            result = db.execute(
                """
                SELECT id,status
                FROM chat_central_visits
                WHERE customer_id=?
                  AND property_code=?
                """,
                (
                    row["customer_id"],
                    property_code,
                ),
            ).fetchone()

            if not result:
                raise CRMError("visit_not_found")

            return dict(result)

    def visit_selections(self, token):
        """Return this customer's selected, server-validated visit-card snapshots."""
        with self.transaction(write=False) as db:
            conversation = self._conversation(db, token, CENTRAL_WORKSPACE)
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_central_visit_selections'").fetchone():
                raise CRMError("migration_required")
            rows = db.execute(
                "SELECT property_code,summary_json,selected_at FROM chat_central_visit_selections "
                "WHERE workspace=? AND conversation_id=? ORDER BY selected_at,property_code",
                (CENTRAL_WORKSPACE, conversation["id"]),
            ).fetchall()
            return [{"code": row[0], "summary": json.loads(row[1]), "selected_at": row[2]}
                    for row in rows]

    def adopt_shared_property(self, token, property_code, transaction):
        """Prepare one shared listing for a visit in this conversation.

        Creates only the minimum internal case and suggestion rows that
        the existing visit flow requires. It does not add requirements
        to the customer transcript or change the visible chat flow.
        """
        property_code = str(property_code or "").strip()
        if not re.fullmatch(r"[0-9]{1,32}", property_code) or transaction not in {"buy", "rent"}:
            raise CRMError("invalid_property_code")
        payload = json.dumps({"transaction": transaction}, sort_keys=True)
        preferences = json.dumps(dict(DEFAULT_PREFERENCES), sort_keys=True)
        with self.transaction() as db:
            conversation = self._conversation(db, token, CENTRAL_WORKSPACE)
            case = self._load_case(db, conversation["id"])
            now = time.time()
            if not case:
                db.execute(
                    "INSERT INTO chat_central_cases(conversation_id,requirements,preferences,updated_at) VALUES (?,?,?,?)",
                    (conversation["id"], payload, preferences, now),
                )
                case_updated_at = now
            else:
                current = json.loads(case["requirements"] or "{}")
                if current.get("transaction") != transaction:
                    db.execute(
                        "UPDATE chat_central_cases SET requirements=?,updated_at=? WHERE conversation_id=?",
                        (json.dumps({**current, "transaction": transaction}, sort_keys=True), now, conversation["id"]),
                    )
                    case_updated_at = now
                else:
                    case_updated_at = case["updated_at"]
            db.execute(
                """
                INSERT INTO chat_central_suggestions(conversation_id,property_code,needs_updated_at,created_at)
                VALUES (?,?,?,?)
                ON CONFLICT(conversation_id,property_code) DO UPDATE SET
                    needs_updated_at=excluded.needs_updated_at, created_at=excluded.created_at
                """,
                (conversation["id"], property_code, case_updated_at, now),
            )
            return {"adopted": True, "code": property_code}

    def toggle_visit_selection(self, token, property_code, selected):
        property_code = str(property_code or "").strip()
        if not re.fullmatch(r"[0-9]{1,32}", property_code) or type(selected) is not bool:
            raise CRMError("invalid_property_code")
        with self.transaction() as db:
            conversation = self._conversation(db, token, CENTRAL_WORKSPACE)
            case = self._load_case(db, conversation["id"])
            if not case:
                raise CRMError("requirements_required")
            suggestion = db.execute(
                "SELECT needs_updated_at FROM chat_central_suggestions WHERE conversation_id=? AND property_code=?",
                (conversation["id"], property_code),
            ).fetchone()
            card = db.execute(
                "SELECT card_json FROM chat_property_cards WHERE workspace=? AND conversation_id=? AND property_code=?",
                (CENTRAL_WORKSPACE, conversation["id"], property_code),
            ).fetchone()
            if not suggestion or suggestion[0] != case["updated_at"] or not card:
                raise CRMError("property_not_suggested")
            now = time.time()
            if selected:
                db.execute(
                    "INSERT INTO chat_central_visit_selections VALUES (?,?,?,?,?,?) "
                    "ON CONFLICT(workspace,conversation_id,property_code) DO NOTHING",
                    (CENTRAL_WORKSPACE, conversation["id"], conversation["customer_id"], property_code, card[0], now),
                )
            else:
                db.execute("DELETE FROM chat_central_visit_selections WHERE workspace=? AND conversation_id=? AND property_code=?",
                           (CENTRAL_WORKSPACE, conversation["id"], property_code))
            self._activity(db, CENTRAL_WORKSPACE, "customer", "visit_selection_added" if selected else "visit_selection_removed",
                           customer=conversation["customer_id"], conversation=conversation["id"], property_code=property_code)
            rows = db.execute(
                "SELECT property_code,summary_json,selected_at FROM chat_central_visit_selections "
                "WHERE workspace=? AND conversation_id=? ORDER BY selected_at,property_code",
                (CENTRAL_WORKSPACE, conversation["id"]),
            ).fetchall()
            return [{"code": row[0], "summary": json.loads(row[1]), "selected_at": row[2]} for row in rows]

    def confirm_visit_selections(self, token, note=""):
        """Create one idempotent visit parent, all selected items, and one outbox report."""
        with self.transaction() as db:
            conversation = self._conversation(db, token, CENTRAL_WORKSPACE)
            customer_id, conversation_id = conversation["customer_id"], conversation["id"]
            if not self._qualified(db, customer_id):
                raise CRMError("visit_not_qualified")
            if not {"chat_central_visit_groups", "chat_central_visit_items", "chat_central_visit_selections"} <= {
                row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }:
                raise CRMError("migration_required")
            selections = db.execute(
                "SELECT property_code,summary_json,selected_at FROM chat_central_visit_selections "
                "WHERE workspace=? AND conversation_id=? ORDER BY selected_at,property_code",
                (CENTRAL_WORKSPACE, conversation_id),
            ).fetchall()
            if not selections:
                prior = db.execute(
                    "SELECT g.visit_id,g.status,count(i.property_code) FROM chat_central_visit_groups g "
                    "LEFT JOIN chat_central_visit_items i ON i.visit_id=g.visit_id "
                    "WHERE g.workspace=? AND g.conversation_id=? GROUP BY g.visit_id,g.status ORDER BY g.created_at DESC LIMIT 1",
                    (CENTRAL_WORKSPACE, conversation_id),
                ).fetchone()
                if prior:
                    self._append_visit_confirmation(db, conversation["session_id"], prior[0], prior[1])
                    return {"id": prior[0], "status": prior[1], "registered": True, "duplicate": True,
                            "items": prior[2]}
                raise CRMError("visit_selection_empty")
            codes = [row[0] for row in selections]
            key = hashlib.sha256("\n".join(sorted(codes)).encode()).hexdigest()
            existing = db.execute(
                "SELECT visit_id,status FROM chat_central_visit_groups WHERE workspace=? AND conversation_id=? AND selection_key=?",
                (CENTRAL_WORKSPACE, conversation_id, key),
            ).fetchone()
            if existing:
                db.executemany("DELETE FROM chat_central_visit_selections WHERE workspace=? AND conversation_id=? AND property_code=?",
                               [(CENTRAL_WORKSPACE, conversation_id, code) for code in codes])
                self._append_visit_confirmation(db, conversation["session_id"], existing[0], existing[1])
                return {"id": existing[0], "status": existing[1], "registered": True, "duplicate": True,
                        "items": len(selections)}
            # Idempotent repeat across conversations/devices: if this customer
            # already has a registered visit for a selected file, return that
            # real request instead of raising a false 409. Keep only genuinely
            # new codes for a possible new visit group.
            existing_rows = db.execute(
                "SELECT v.property_code, v.id, COALESCE(g.status, v.status) AS status "
                "FROM chat_central_visits v LEFT JOIN chat_central_visit_groups g ON g.visit_id=v.id "
                "WHERE v.customer_id=? AND v.property_code IN (" + ",".join("?" for _ in codes) + ")",
                (customer_id, *codes),
            ).fetchall()
            existing_map = {row[0]: (row[1], row[2]) for row in existing_rows}
            if existing_map:
                first_existing = next((existing_map[row[0]] for row in selections if row[0] in existing_map), None)
                remaining = [row for row in selections if row[0] not in existing_map]
                db.executemany("DELETE FROM chat_central_visit_selections WHERE workspace=? AND conversation_id=? AND property_code=?",
                               [(CENTRAL_WORKSPACE, conversation_id, code) for code in existing_map])
                if not remaining:
                    self._append_visit_confirmation(db, conversation["session_id"], first_existing[0], first_existing[1])
                    return {"id": first_existing[0], "status": first_existing[1], "registered": True,
                            "duplicate": True, "items": len(existing_map)}
                selections = remaining
                codes = [row[0] for row in selections]
                key = hashlib.sha256("\n".join(sorted(codes)).encode()).hexdigest()
            if not visit_outbox_available(db):
                raise CRMError("migration_required")
            suggestions = {row[0] for row in db.execute(
                "SELECT property_code FROM chat_central_suggestions WHERE conversation_id=? AND needs_updated_at=(SELECT updated_at FROM chat_central_cases WHERE conversation_id=?)",
                (conversation_id, conversation_id),
            ).fetchall()}
            if not set(codes) <= suggestions:
                raise CRMError("property_not_suggested")
            now = time.time()
            parent_code = codes[0]
            visit_id = uuid4().hex
            self._insert_pending_visit(db, visit_id, conversation_id, customer_id, parent_code, now)
            db.execute("INSERT INTO chat_central_visit_groups VALUES (?,?,?,?,?,?,?,NULL)",
                       (visit_id, CENTRAL_WORKSPACE, conversation_id, customer_id, key, "pending_assignment", now))
            db.executemany("INSERT INTO chat_central_visit_items VALUES (?,?,?,?,?)", [
                (visit_id, conversation_id, row[0], row[1], row[2]) for row in selections
            ])
            case = db.execute("SELECT requirements,preferences FROM chat_central_cases WHERE conversation_id=?", (conversation_id,)).fetchone()
            requirements = case[0] if case else "{}"
            flow = (json.loads(case[1] or "{}").get("flow_answers") or {}) if case else {}
            timing = flow.get("timing") if flow.get("selected_path") in ("buy", "buy_sell") else None
            if note or timing:
                try:
                    parsed = json.loads(requirements)
                except (TypeError, ValueError):
                    parsed = {}
                if timing:
                    parsed["purchase_timing"] = timing
                if note:
                    parsed["visit_note"] = note.strip()[:500]
                requirements = json.dumps(parsed, ensure_ascii=False)
            has_route = any(col[1] == "reporter_route" for col in db.execute("PRAGMA table_info(chat_central_visit_outbox)"))
            # Requests originating from the dedicated scripted AI Chat always
            # use its isolated reporter route; the central reporter is not a fallback.
            route = "ai_chat" if has_route else "central"
            if route == "ai_chat":
                db.execute("INSERT INTO chat_central_visit_outbox(visit_id,requirements,next_attempt_at,updated_at,reporter_route) VALUES (?,?,?,?,?)",
                           (visit_id, requirements, now, now, route))
            else:
                db.execute("INSERT INTO chat_central_visit_outbox(visit_id,requirements,next_attempt_at,updated_at) VALUES (?,?,?,?)",
                           (visit_id, requirements, now, now))
            db.executemany("DELETE FROM chat_central_visit_selections WHERE workspace=? AND conversation_id=? AND property_code=?",
                           [(CENTRAL_WORKSPACE, conversation_id, code) for code in codes])
            self._activity(db, CENTRAL_WORKSPACE, "customer", "visit_request_confirmed", customer=customer_id,
                           conversation=conversation_id, visit_id=visit_id, property_count=len(codes))
            self._append_visit_confirmation(db, conversation["session_id"], visit_id, "pending_assignment")
            return {"id": visit_id, "status": "pending_assignment", "registered": True,
                    "duplicate": False, "items": len(codes)}

    @staticmethod
    def _append_visit_confirmation(db, session_id, visit_id, status):
        row = db.execute("SELECT messages FROM sessions WHERE id=?", (session_id,)).fetchone()
        if not row:
            raise CRMError("conversation_unavailable")
        try:
            messages = json.loads(row[0])
        except (TypeError, ValueError):
            raise CRMError("conversation_unavailable") from None
        message_id = "visit-confirm-" + str(visit_id)
        if any(isinstance(item, dict) and item.get("id") == message_id for item in messages):
            return
        messages = (messages + [{
            "id": message_id,
            "role": "assistant",
            "content": "عالی شد! 🤍🌷\n\nدرخواست بازدید فایل‌هایی که انتخاب کردی ثبت شد.\n\nهمکاران ملک تبریز درخواستت رو بررسی می‌کنن و برای هماهنگی مراحل بعدی باهات در ارتباط خواهند بود. 🤝",
            "status": "complete",
            "visit_request_id": visit_id,
            "visit_status": status,
        }])[-40:]
        db.execute("UPDATE sessions SET messages=? WHERE id=?", (json.dumps(messages, ensure_ascii=False), session_id))

    def has_confirmed_visit_request(self, token):
        with self.transaction(write=False) as db:
            conversation = self._conversation(db, token, CENTRAL_WORKSPACE)
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_central_visit_groups'").fetchone():
                return False
            return db.execute("SELECT 1 FROM chat_central_visit_groups WHERE workspace=? AND conversation_id=? LIMIT 1",
                              (CENTRAL_WORKSPACE, conversation["id"])).fetchone() is not None

    def record_story_visit_attribution(self, token, visit_id, story_link_id):
        with self.transaction() as db:
            conversation = self._conversation(db, token, CENTRAL_WORKSPACE)
            customer_id = conversation["customer_id"]
            self._activity(db, CENTRAL_WORKSPACE, "customer", "story_visit_attribution",
                           customer=customer_id, conversation=conversation["id"],
                           visit_id=visit_id, story_link_id=story_link_id)
            return {"ok": True}

    def latest_visit_request(self, token):
        """Latest visit request of this customer (across all their devices/conversations)."""
        with self.transaction(write=False) as db:
            conversation = self._conversation(db, token, CENTRAL_WORKSPACE)
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_central_visit_groups'").fetchone():
                raise CRMError("migration_required")
            row = db.execute(
                "SELECT g.visit_id,g.status,g.created_at,count(i.property_code) "
                "FROM chat_central_visit_groups g LEFT JOIN chat_central_visit_items i ON i.visit_id=g.visit_id "
                "WHERE g.workspace=? AND g.customer_id=? GROUP BY g.visit_id,g.status,g.created_at "
                "ORDER BY g.created_at DESC LIMIT 1", (CENTRAL_WORKSPACE, conversation["customer_id"]),
            ).fetchone()
            return ({"id":row[0],"status":row[1],"created_at":row[2],"items":row[3]} if row else None)

    def customer_activity(self, token):
        """All restorable history for the customer behind this session.

        Includes conversations, viewed/liked listings, visits (status and
        result), needs/suggestions and advisor activities. Read-only and
        scoped to the customer of the current conversation.
        """
        with self.transaction(write=False) as db:
            conversation = self._conversation(db, token, CENTRAL_WORKSPACE)
            customer_id = conversation["customer_id"]
            convs = [dict(r) for r in db.execute(
                "SELECT id, created_at, title FROM chat_conversations "
                "WHERE workspace=? AND customer_id=? ORDER BY created_at DESC LIMIT 100",
                (CENTRAL_WORKSPACE, customer_id),
            ).fetchall()]
            conv_ids = [c["id"] for c in convs]
            out_cards = []
            liked_codes = []
            if conv_ids:
                ph = ",".join("?" * len(conv_ids))
                for r in db.execute(
                    f"SELECT property_code, MAX(sent_at) AS at FROM chat_property_cards "
                    f"WHERE workspace=? AND conversation_id IN ({ph}) GROUP BY property_code "
                    f"ORDER BY at DESC LIMIT 60",
                    (CENTRAL_WORKSPACE, *conv_ids),
                ).fetchall():
                    out_cards.append({"code": r[0], "at": r[1]})
                for r in db.execute(
                    f"SELECT property_code, MAX(liked_at) AS at FROM chat_property_likes "
                    f"WHERE workspace=? AND conversation_id IN ({ph}) GROUP BY property_code "
                    f"ORDER BY at DESC LIMIT 60",
                    (CENTRAL_WORKSPACE, *conv_ids),
                ).fetchall():
                    liked_codes.append({"code": r[0], "at": r[1]})
            visits = []
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_central_visit_groups'").fetchone():
                for r in db.execute(
                    "SELECT visit_id, status, created_at FROM chat_central_visit_groups "
                    "WHERE workspace=? AND customer_id=? ORDER BY created_at DESC LIMIT 50",
                    (CENTRAL_WORKSPACE, customer_id),
                ).fetchall():
                    items = [x[0] for x in db.execute(
                        "SELECT property_code FROM chat_central_visit_items WHERE visit_id=? ORDER BY property_code",
                        (r[0],),
                    ).fetchall()]
                    visits.append({"id": r[0], "status": r[1], "created_at": r[2], "codes": items})
            else:
                for r in db.execute(
                    "SELECT id, status, created_at, property_code FROM chat_central_visits "
                    "WHERE workspace=? AND customer_id=? ORDER BY created_at DESC LIMIT 50",
                    (CENTRAL_WORKSPACE, customer_id),
                ).fetchall():
                    visits.append({"id": r[0], "status": r[1], "created_at": r[2], "codes": [r[3]]})
            needs = []
            if conv_ids:
                ph = ",".join("?" * len(conv_ids))
                for r in db.execute(
                    f"SELECT a.conversation_id, a.requirements, a.outcome, a.updated_at, "
                    f"c.created_at FROM chat_central_cases a JOIN chat_conversations c ON c.id=a.conversation_id "
                    f"WHERE a.conversation_id IN ({ph}) ORDER BY a.updated_at DESC LIMIT 30",
                    (*conv_ids,),
                ).fetchall():
                    try:
                        req = json.loads(r[1] or "{}")
                    except (TypeError, ValueError):
                        req = {}
                    codes = [x[0] for x in db.execute(
                        "SELECT property_code FROM chat_central_suggestions "
                        "WHERE conversation_id=? AND needs_updated_at=? ORDER BY created_at,property_code",
                        (r[0], r[3]),
                    ).fetchall()]
                    needs.append({"conversation_id": r[0], "requirements": req, "outcome": r[2],
                                  "updated_at": r[3], "created_at": r[4], "suggested_codes": codes})
            activities = [dict(r) for r in db.execute(
                "SELECT actor, action, details, created_at FROM chat_activities "
                "WHERE workspace=? AND customer_id=? ORDER BY id DESC LIMIT 60",
                (CENTRAL_WORKSPACE, customer_id),
            ).fetchall()]
            last_interaction = max(
                [float(conversation["created_at"] or 0)]
                + [float(v["created_at"] or 0) for v in visits]
                + [float(a["created_at"] or 0) for a in activities]
            )
            return {
                "customer_id": customer_id,
                "conversations": convs,
                "viewed": out_cards,
                "liked": liked_codes,
                "visits": visits,
                "needs": needs,
                "activities": activities,
                "last_interaction_at": last_interaction,
            }

    @staticmethod
    def _insert_pending_visit(
        db,
        visit_id,
        conversation_id,
        customer_id,
        property_code,
        created_at,
    ):
        return db.execute(
            """
            INSERT INTO chat_central_visits(
                id,
                workspace,
                conversation_id,
                customer_id,
                property_code,
                created_at
            )
            VALUES (?,?,?,?,?,?)
            ON CONFLICT(customer_id,property_code) DO NOTHING
            """,
            (
                visit_id,
                CENTRAL_WORKSPACE,
                conversation_id,
                customer_id,
                property_code,
                created_at,
            ),
        ).rowcount

    def claim_visit_report(
        self,
        *,
        now=None,
        reporter_route="central",
    ):
        now = time.time() if now is None else now

        if reporter_route not in {"central", "ai_chat"}:
            raise CRMError("invalid_reporter_route")

        with self.transaction() as db:
            if not visit_outbox_available(db):
                return None

            has_route = any(
                column[1] == "reporter_route"
                for column in db.execute(
                    "PRAGMA table_info(chat_central_visit_outbox)"
                )
            )

            stale = now - VISIT_REPORT_LEASE_SECONDS

            db.execute(
                """
                UPDATE chat_central_visit_outbox
                SET status='failed',
                    last_error='lease_expired_at_limit',
                    lease_id=NULL,
                    updated_at=?
                WHERE status='processing'
                  AND updated_at<=?
                  AND attempts>=?
                """,
                (
                    now,
                    stale,
                    VISIT_REPORT_MAX_ATTEMPTS,
                ),
            )

            route_clause = (
                "reporter_route=? AND"
                if has_route
                else ""
            )

            query = f"""
                SELECT *
                FROM chat_central_visit_outbox
                WHERE {route_clause}
                      attempts<?
                  AND (
                      (
                          status IN ('pending','failed')
                          AND next_attempt_at<=?
                      )
                      OR (
                          status='processing'
                          AND updated_at<=?
                      )
                  )
                ORDER BY next_attempt_at,visit_id
                LIMIT 1
            """

            params = (
                ((reporter_route,) if has_route else ())
                + (
                    VISIT_REPORT_MAX_ATTEMPTS,
                    now,
                    stale,
                )
            )

            row = db.execute(
                query,
                params,
            ).fetchone()

            if row is None:
                return None

            lease = uuid4().hex

            updated = db.execute(
                """
                UPDATE chat_central_visit_outbox
                SET status='processing',
                    lease_id=?,
                    attempts=attempts+1,
                    last_error=NULL,
                    updated_at=?
                WHERE visit_id=?
                """,
                (
                    lease,
                    now,
                    row["visit_id"],
                ),
            ).rowcount

            if not updated:
                return None

            return row["visit_id"], lease

    def finish_visit_report(
        self,
        visit_id,
        lease,
        sent,
        *,
        error="delivery_not_confirmed",
        now=None,
    ):
        now = time.time() if now is None else now

        with self.transaction() as db:
            row = db.execute(
                """
                SELECT attempts
                FROM chat_central_visit_outbox
                WHERE visit_id=?
                  AND lease_id=?
                  AND status='processing'
                """,
                (
                    visit_id,
                    lease,
                ),
            ).fetchone()

            if row is None:
                raise CRMError("report_lease_lost")

            status = "sent" if sent else "failed"

            next_attempt = (
                now
                if sent
                else now + report_retry_delay(
                    row["attempts"]
                )
            )

            db.execute(
                """
                UPDATE chat_central_visit_outbox
                SET status=?,
                    lease_id=NULL,
                    next_attempt_at=?,
                    updated_at=?,
                    last_error=?
                WHERE visit_id=?
                """,
                (
                    status,
                    next_attempt,
                    now,
                    None
                    if sent
                    else str(error or "delivery_not_confirmed")[:200],
                    visit_id,
                ),
            )

    def visits(self, include_assignment=False):
        with self.transaction(write=False) as db:
            if not central_available(db):
                raise CRMError("migration_required")

            if not visit_outbox_available(db):
                raise CRMError("migration_required")

            results = []

            rows = db.execute(
                """
                SELECT
                    v.id,
                    v.conversation_id,
                    v.customer_id,
                    v.property_code,
                    v.status,
                    v.advisor_tenant_id,
                    v.created_at,
                    o.requirements,
                    o.status AS report_status,
                    o.attempts AS report_attempts
                FROM chat_central_visits v
                LEFT JOIN chat_central_visit_outbox o
                  ON o.visit_id=v.id
                ORDER BY v.created_at DESC
                LIMIT 100
                """
            )

            for row in rows:
                item = dict(row)

                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_central_visit_groups'").fetchone():
                    group = db.execute("SELECT status,completed_at FROM chat_central_visit_groups WHERE visit_id=?", (row["id"],)).fetchone()
                    if group:
                        item["request_status"] = group[0]
                        item["completed_at"] = group[1]
                item.setdefault("request_status", item["status"])

                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_central_visit_items'").fetchone():
                    item["properties"] = [json.loads(child[0]) for child in db.execute(
                        "SELECT summary_json FROM chat_central_visit_items WHERE visit_id=? ORDER BY selected_at,property_code",
                        (row["id"],),
                    ).fetchall()]
                else:
                    item["properties"] = [{"code": row["property_code"]}]

                if include_assignment:
                    assignment = db.execute(
                        """
                        SELECT created_at,owner_id
                        FROM chat_central_assignments
                        WHERE visit_id=?
                        """,
                        (row["id"],),
                    ).fetchone()

                    if assignment:
                        item["assigned_at"] = assignment[
                            "created_at"
                        ]
                        item["assigned_by"] = assignment[
                            "owner_id"
                        ]

                snapshot = item.pop(
                    "requirements",
                    None,
                )

                customer = item.pop(
                    "customer_id",
                    None,
                )

                item["report_retry_exhausted"] = (
                    item["report_status"] == "failed"
                    and (
                        item["report_attempts"]
                        or 0
                    )
                    >= VISIT_REPORT_MAX_ATTEMPTS
                )

                requirements_summary = None

                if (
                    snapshot
                    and self._permission(
                        db,
                        customer,
                        "advisor_share",
                    )
                ):
                    try:
                        requirements_summary = summarize_visit_needs(
                            json.loads(snapshot)
                        )
                    except (TypeError, ValueError):
                        requirements_summary = None

                item[
                    "requirements_summary"
                ] = requirements_summary

                results.append(item)

            return results

    def complete_visit(self, visit_id, owner_id):
        """Record manager resolution for an assigned grouped visit request."""
        with self.transaction() as db:
            row = db.execute(
                "SELECT v.status,g.status FROM chat_central_visits v JOIN chat_central_visit_groups g ON g.visit_id=v.id "
                "JOIN chat_central_assignments a ON a.visit_id=v.id WHERE v.id=? AND a.owner_id=?",
                (visit_id, owner_id),
            ).fetchone()
            if not row:
                raise CRMError("visit_not_found")
            if row[0] != "assigned" or row[1] == "completed":
                raise CRMError("visit_not_completable")
            now = time.time()
            db.execute("UPDATE chat_central_visit_groups SET status='completed',completed_at=? WHERE visit_id=?",
                       (now, visit_id))
            self._activity(db, CENTRAL_WORKSPACE, f"owner:{owner_id}", "visit_completed", visit_id=visit_id)
            return {"id":visit_id,"status":"completed","completed_at":now}

    def assign(
        self,
        visit_id,
        owner_id,
        advisor_tenant_id,
    ):
        """Caller must authenticate and authorize both platform identities."""
        with self.transaction() as db:
            if not central_available(db):
                raise CRMError("migration_required")

            row = db.execute(
                """
                SELECT *
                FROM chat_central_visits
                WHERE id=?
                """,
                (visit_id,),
            ).fetchone()

            if row is None:
                raise CRMError("visit_not_found")

            if (
                row["status"] != "pending_assignment"
                or not self._qualified(
                    db,
                    row["customer_id"],
                )
            ):
                raise CRMError("visit_not_assignable")

            db.execute(
                """
                UPDATE chat_central_visits
                SET status='assigned',
                    advisor_tenant_id=?
                WHERE id=?
                """,
                (
                    advisor_tenant_id,
                    visit_id,
                ),
            )

            db.execute(
                """
                INSERT INTO chat_central_assignments
                VALUES (?,?,?,?)
                """,
                (
                    visit_id,
                    owner_id,
                    advisor_tenant_id,
                    time.time(),
                ),
            )

            self._activity(
                db,
                CENTRAL_WORKSPACE,
                f"owner:{owner_id}",
                "visit_assigned",
                customer=row["customer_id"],
                visit_id=visit_id,
                advisor_tenant_id=advisor_tenant_id,
            )

            return {
                "id": visit_id,
                "status": "assigned",
                "advisor_tenant_id": advisor_tenant_id,
            }

    def reassign(
        self,
        visit_id,
        owner_id,
        advisor_tenant_id,
    ):
        """Move an already-assigned, not-yet-completed visit to another owner."""
        with self.transaction() as db:
            if not central_available(db):
                raise CRMError("migration_required")

            row = db.execute(
                "SELECT * FROM chat_central_visits WHERE id=?",
                (visit_id,),
            ).fetchone()

            if row is None:
                raise CRMError("visit_not_found")

            if row["status"] != "assigned":
                raise CRMError("visit_not_assignable")

            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_central_visit_groups'"
            ).fetchone():
                group = db.execute(
                    "SELECT status FROM chat_central_visit_groups WHERE visit_id=?",
                    (visit_id,),
                ).fetchone()
                if group is not None and group[0] == "completed":
                    raise CRMError("visit_not_completable")

            previous = db.execute(
                "SELECT owner_id FROM chat_central_assignments WHERE visit_id=?",
                (visit_id,),
            ).fetchone()
            previous_owner = previous[0] if previous else None
            now = time.time()

            db.execute(
                "UPDATE chat_central_visits SET advisor_tenant_id=? WHERE id=?",
                (advisor_tenant_id, visit_id),
            )
            if previous is not None:
                db.execute(
                    "UPDATE chat_central_assignments SET owner_id=?, advisor_tenant_id=?, created_at=? WHERE visit_id=?",
                    (owner_id, advisor_tenant_id, now, visit_id),
                )
            else:
                db.execute(
                    "INSERT INTO chat_central_assignments VALUES (?,?,?,?)",
                    (visit_id, owner_id, advisor_tenant_id, now),
                )

            self._activity(
                db,
                CENTRAL_WORKSPACE,
                f"owner:{owner_id}",
                "visit_reassigned",
                customer=row["customer_id"],
                visit_id=visit_id,
                advisor_tenant_id=advisor_tenant_id,
            )

            return {
                "id": visit_id,
                "status": "assigned",
                "advisor_tenant_id": advisor_tenant_id,
                "reassigned": True,
                "previous_owner_id": previous_owner,
            }


    # -- sale requests (sell / buy_sell) ----------------------------------
    def _sale_placement(self):
        """Cross-database placement hook: ``{"store": ChatStore, "customer_id": str}``.

        Set on the instance by callers whose platform database is not the AI
        Chat store (e.g. the reporter bot worker). ``None`` means this CRM's
        own store holds the conversation.
        """
        return getattr(self, "sale_placement", None)

    def save_sale_request(self, token, payload, *, reporter_route="ai_chat"):
        """Register (idempotent) one sale file for the conversation of this session.

        The sale request, its outbox row and the CRM activity are written in
        the same transaction. Repeating the call for the same conversation
        updates the payload and never creates a second request or a second
        report.

        A conversation whose customer has not completed registration or the
        consent package is stored as a sale request (pending_assignment) so
        the panels still see the file, but its outbox row stays parked (the
        attempt counter is at the maximum) until the customer qualifies; the
        central registration path re-opens it through
        :meth:`release_parked_sales`. The result carries ``qualified``.
        """
        clean = normalize_sale_payload(payload)
        if reporter_route not in {"central", "ai_chat"}:
            raise CRMError("invalid_reporter_route")
        placement = self._sale_placement()
        if placement is not None:
            return self._save_sale_record(placement["store"], placement.get("customer_id"),
                                          token, clean, reporter_route)
        return self._save_sale_record(self.store, None, token, clean, reporter_route)

    def _save_sale_record(self, store, forced_customer, token, clean, reporter_route):
        with store.connect() as own_db:
            own_db.row_factory = sqlite3.Row
            own_db.execute("BEGIN IMMEDIATE")
            return self._write_sale_record(own_db, store, forced_customer, token, clean, reporter_route)

    def _write_sale_record(self, db, store, forced_customer, token, clean, reporter_route):
        if forced_customer is None:
            # Same-store mode: conversations created by the public chat may
            # already have a linked customer, or still be anonymous (the
            # customer_id column is NULL until the contact step).
            conversation = self._conversation_any_owner(db, token, CENTRAL_WORKSPACE)
            customer_id, conversation_id = conversation["customer_id"], conversation["id"]
        else:
            customer_id = forced_customer
            row = db.execute(
                "SELECT id FROM chat_conversations WHERE workspace=? AND session_id=? ORDER BY created_at DESC LIMIT 1",
                (CENTRAL_WORKSPACE, store.digest(token)),
            ).fetchone()
            conversation_id = row["id"] if row else None
        if not sale_requests_available(db) or not sale_outbox_available(db):
            raise CRMError("migration_required")
        qualified = bool(customer_id) and self._qualified(db, customer_id)
        snapshot = json.dumps(clean, sort_keys=True, ensure_ascii=False)
        now = time.time()
        existing = None
        if conversation_id:
            existing = db.execute(
                "SELECT id, status FROM chat_central_sale_requests WHERE conversation_id=?",
                (conversation_id,),
            ).fetchone()
        if existing:
            db.execute(
                "UPDATE chat_central_sale_requests SET requirements=?, customer_id=?, updated_at=? WHERE id=?",
                (snapshot, customer_id, now, existing["id"]),
            )
            db.execute("UPDATE chat_central_sale_outbox SET requirements=? WHERE sale_id=? AND status='pending'",
                       (snapshot, existing["id"]))
            if qualified:
                self._unpark_sale_outbox(db, existing["id"], snapshot, now)
            return {
                "id": existing["id"],
                "status": existing["status"],
                "registered": True,
                "duplicate": True,
                "qualified": qualified,
            }
        sale_id = uuid4().hex
        db.execute(
            """
            INSERT INTO chat_central_sale_requests(
                id, workspace, conversation_id, customer_id, status,
                advisor_tenant_id, workflow_status, requirements, created_at, updated_at
            )
            VALUES (?,?,?,?,?,?,?,?,?,?)
            """,
            (
                sale_id,
                CENTRAL_WORKSPACE,
                conversation_id or ("pending-" + sale_id),
                customer_id,
                "pending_assignment",
                None,
                "submitted",
                snapshot,
                now,
                now,
            ),
        )
        db.execute(
            """
            INSERT INTO chat_central_sale_outbox(
                sale_id, requirements, status, attempts, next_attempt_at,
                updated_at, reporter_route, last_error
            )
            VALUES (?,?,?,?,?,?,?,?)
            """,
            (
                sale_id,
                snapshot,
                "pending",
                0 if qualified else VISIT_REPORT_MAX_ATTEMPTS,
                now,
                now,
                reporter_route,
                None if qualified else "sale_not_qualified",
            ),
        )
        self._activity(
            db,
            CENTRAL_WORKSPACE,
            "customer" if qualified else "visitor",
            "sale_request_submitted",
            customer=customer_id,
            conversation=conversation_id,
            sale_id=sale_id,
        )
        return {
            "id": sale_id,
            "status": "pending_assignment",
            "registered": True,
            "duplicate": False,
            "qualified": qualified,
        }

    def _unpark_sale_outbox(self, db, sale_id, snapshot, now):
        """Re-open a parked sale outbox row once its customer is qualified."""
        db.execute(
            """
            UPDATE chat_central_sale_outbox
            SET requirements=?,
                attempts=0,
                status='pending',
                next_attempt_at=?,
                updated_at=?,
                last_error=NULL
            WHERE sale_id=?
              AND attempts>=?
              AND last_error='sale_not_qualified' AND status<>'sent'
            """,
            (snapshot, now, now, sale_id, VISIT_REPORT_MAX_ATTEMPTS),
        )

    def release_parked_sales(self, customer_id=None):
        """Unpark sale requests whose customer has since become qualified."""
        def _release(db):
            if not sale_requests_available(db) or not sale_outbox_available(db):
                return 0
            clause = " AND s.customer_id=?" if customer_id else ""
            params = (VISIT_REPORT_MAX_ATTEMPTS, customer_id) if customer_id else (VISIT_REPORT_MAX_ATTEMPTS,)
            rows = db.execute(
                "SELECT s.id, s.requirements, s.customer_id FROM chat_central_sale_requests s "
                "JOIN chat_central_sale_outbox o ON o.sale_id=s.id "
                "WHERE o.attempts>=? AND o.last_error='sale_not_qualified' AND o.status<>'sent'" + clause,
                params,
            ).fetchall()
            released = 0
            for row in rows:
                if row["customer_id"] and self._qualified(db, row["customer_id"]):
                    self._unpark_sale_outbox(db, row["id"], row["requirements"], time.time())
                    released += 1
            return released

        placement = self._sale_placement()
        if placement is None:
            with self.transaction() as db:
                if customer_id:
                    # The anonymous until-now conversation: nothing linked yet.
                    return 0
                return _release(db)
        if customer_id and customer_id != placement.get("customer_id"):
            return 0
        with placement["store"].connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            return _release(db)

    def claim_sale_report(self, *, now=None, reporter_route="central"):
        now = time.time() if now is None else now
        if reporter_route not in {"central", "ai_chat"}:
            raise CRMError("invalid_reporter_route")
        with self.transaction() as db:
            if not sale_outbox_available(db):
                return None
            stale = now - VISIT_REPORT_LEASE_SECONDS
            db.execute(
                """
                UPDATE chat_central_sale_outbox
                SET status='failed',
                    last_error='lease_expired_at_limit',
                    lease_id=NULL,
                    updated_at=?
                WHERE status='processing'
                  AND updated_at<=?
                  AND attempts>=?
                """,
                (now, stale, VISIT_REPORT_MAX_ATTEMPTS),
            )
            row = db.execute(
                """
                SELECT *
                FROM chat_central_sale_outbox
                WHERE reporter_route=?
                  AND attempts<?
                  AND (
                      (
                          status IN ('pending','failed')
                          AND next_attempt_at<=?
                      )
                      OR (
                          status='processing'
                          AND updated_at<=?
                      )
                  )
                ORDER BY next_attempt_at,sale_id
                LIMIT 1
                """,
                (reporter_route, VISIT_REPORT_MAX_ATTEMPTS, now, stale),
            ).fetchone()
            if row is None:
                return None
            lease = uuid4().hex
            updated = db.execute(
                """
                UPDATE chat_central_sale_outbox
                SET status='processing',
                    lease_id=?,
                    attempts=attempts+1,
                    last_error=NULL,
                    updated_at=?
                WHERE sale_id=?
                """,
                (lease, now, row["sale_id"]),
            ).rowcount
            if not updated:
                return None
            return row["sale_id"], lease

    def finish_sale_report(self, sale_id, lease, sent, *, error="delivery_not_confirmed", now=None):
        now = time.time() if now is None else now
        with self.transaction() as db:
            row = db.execute(
                """
                SELECT attempts
                FROM chat_central_sale_outbox
                WHERE sale_id=?
                  AND lease_id=?
                  AND status='processing'
                """,
                (sale_id, lease),
            ).fetchone()
            if row is None:
                raise CRMError("report_lease_lost")
            status = "sent" if sent else "failed"
            next_attempt = now if sent else now + report_retry_delay(row["attempts"])
            db.execute(
                """
                UPDATE chat_central_sale_outbox
                SET status=?,
                    lease_id=NULL,
                    next_attempt_at=?,
                    updated_at=?,
                    last_error=?
                WHERE sale_id=?
                """,
                (
                    status,
                    next_attempt,
                    now,
                    None if sent else str(error or "delivery_not_confirmed")[:200],
                    sale_id,
                ),
            )

    def sale_requests(self, include_assignment=False):
        with self.transaction(write=False) as db:
            if not central_available(db):
                raise CRMError("migration_required")
            if not sale_requests_available(db):
                raise CRMError("migration_required")
            has_outbox = sale_outbox_available(db)
            results = []
            if has_outbox:
                rows = db.execute(
                    """
                    SELECT
                        s.id,
                        s.conversation_id,
                        s.customer_id,
                        s.status,
                        s.advisor_tenant_id,
                        s.workflow_status,
                        s.created_at,
                        s.updated_at,
                        s.requirements,
                        o.status AS report_status,
                        o.attempts AS report_attempts,
                        o.last_error AS report_last_error
                    FROM chat_central_sale_requests s
                    LEFT JOIN chat_central_sale_outbox o ON o.sale_id=s.id
                    ORDER BY s.created_at DESC
                    LIMIT 200
                    """
                )
            else:
                rows = db.execute(
                    """
                    SELECT id, conversation_id, customer_id, status, advisor_tenant_id,
                           workflow_status, created_at, updated_at, requirements,
                           NULL AS report_status, NULL AS report_attempts,
                           NULL AS report_last_error
                    FROM chat_central_sale_requests
                    ORDER BY created_at DESC
                    LIMIT 200
                    """
                )
            for row in rows:
                item = dict(row)
                if include_assignment:
                    assignment = db.execute(
                        "SELECT created_at,owner_id FROM chat_central_sale_assignments WHERE sale_id=?",
                        (row["id"],),
                    ).fetchone()
                    if assignment:
                        item["assigned_at"] = assignment["created_at"]
                        item["assigned_by"] = assignment["owner_id"]
                snapshot = item.pop("requirements", None)
                customer = item.pop("customer_id", None)
                item["customer_id"] = customer
                item["sale_code"] = "SELL-" + str(item["id"] or "")[:6].upper()
                item["report_retry_exhausted"] = (
                    item["report_status"] == "failed"
                    and (item["report_attempts"] or 0) >= VISIT_REPORT_MAX_ATTEMPTS
                )
                details = None
                if snapshot and self._permission(db, customer, "advisor_share"):
                    try:
                        details = summarize_sale_needs(json.loads(snapshot))
                    except (TypeError, ValueError):
                        details = None
                item["requirements_summary"] = details
                results.append(item)
            return results

    def _sale_row(self, db, sale_id):
        if not sale_requests_available(db):
            raise CRMError("migration_required")
        row = db.execute("SELECT * FROM chat_central_sale_requests WHERE id=?", (sale_id,)).fetchone()
        if row is None:
            raise CRMError("sale_not_found")
        return row

    def assign_sale(self, sale_id, owner_id, advisor_tenant_id):
        """Caller must authenticate and authorize both platform identities."""
        with self.transaction() as db:
            if not central_available(db):
                raise CRMError("migration_required")
            row = self._sale_row(db, sale_id)
            if (
                row["status"] != "pending_assignment"
                or not self._qualified(db, row["customer_id"])
            ):
                raise CRMError("sale_not_assignable")
            db.execute(
                "UPDATE chat_central_sale_requests SET status='assigned', advisor_tenant_id=?, updated_at=? WHERE id=?",
                (advisor_tenant_id, time.time(), sale_id),
            )
            db.execute(
                "INSERT INTO chat_central_sale_assignments(sale_id,owner_id,advisor_tenant_id,created_at) VALUES (?,?,?,?)",
                (sale_id, owner_id, advisor_tenant_id, time.time()),
            )
            self._activity(
                db,
                CENTRAL_WORKSPACE,
                f"owner:{owner_id}",
                "sale_assigned",
                customer=row["customer_id"],
                sale_id=sale_id,
                advisor_tenant_id=advisor_tenant_id,
            )
            return {
                "id": sale_id,
                "status": "assigned",
                "advisor_tenant_id": advisor_tenant_id,
            }

    def reassign_sale(self, sale_id, owner_id, advisor_tenant_id):
        """Move an already-assigned sale request to another advisor."""
        with self.transaction() as db:
            if not central_available(db):
                raise CRMError("migration_required")
            row = self._sale_row(db, sale_id)
            if row["status"] != "assigned":
                raise CRMError("sale_not_assignable")
            previous = db.execute(
                "SELECT owner_id FROM chat_central_sale_assignments WHERE sale_id=?",
                (sale_id,),
            ).fetchone()
            previous_owner = previous[0] if previous else None
            now = time.time()
            db.execute(
                "UPDATE chat_central_sale_requests SET advisor_tenant_id=?, updated_at=? WHERE id=?",
                (advisor_tenant_id, now, sale_id),
            )
            if previous is not None:
                db.execute(
                    "UPDATE chat_central_sale_assignments SET owner_id=?, advisor_tenant_id=?, created_at=? WHERE sale_id=?",
                    (owner_id, advisor_tenant_id, now, sale_id),
                )
            else:
                db.execute(
                    "INSERT INTO chat_central_sale_assignments(sale_id,owner_id,advisor_tenant_id,created_at) VALUES (?,?,?,?)",
                    (sale_id, owner_id, advisor_tenant_id, now),
                )
            self._activity(
                db,
                CENTRAL_WORKSPACE,
                f"owner:{owner_id}",
                "sale_reassigned",
                customer=row["customer_id"],
                sale_id=sale_id,
                advisor_tenant_id=advisor_tenant_id,
            )
            return {
                "id": sale_id,
                "status": "assigned",
                "advisor_tenant_id": advisor_tenant_id,
                "reassigned": True,
                "previous_owner_id": previous_owner,
            }

    def update_sale_status(self, sale_id, owner_id, workflow_status):
        """Record the follow-up stage of a sale request (section 10 of the spec)."""
        if workflow_status not in SALE_WORKFLOW_STATUSES:
            raise CRMError("invalid_sale_status")
        with self.transaction() as db:
            if not central_available(db):
                raise CRMError("migration_required")
            row = self._sale_row(db, sale_id)
            now = time.time()
            db.execute(
                "UPDATE chat_central_sale_requests SET workflow_status=?, updated_at=? WHERE id=?",
                (workflow_status, now, sale_id),
            )
            self._activity(
                db,
                CENTRAL_WORKSPACE,
                f"owner:{owner_id}",
                "sale_status_changed",
                customer=row["customer_id"],
                sale_id=sale_id,
                workflow_status=workflow_status,
            )
            return {"id": sale_id, "workflow_status": workflow_status, "updated_at": now}

    def owner_contact(self, visit_id, owner_id, encryption_key):
        with self.transaction() as db:
            if not central_available(db):
                raise CRMError("migration_required")

            row = db.execute(
                """
                SELECT
                    v.customer_id,
                    i.contact_ciphertext
                FROM chat_central_visits v
                JOIN chat_identities i
                  ON i.workspace=v.workspace
                 AND i.customer_id=v.customer_id
                WHERE v.id=?
                  AND v.status='assigned'
                  AND i.identity_kind='mobile'
                """,
                (visit_id,),
            ).fetchone()

            if (
                not row
                or not self._qualified(
                    db,
                    row["customer_id"],
                )
            ):
                raise CRMError("contact_unavailable")

            try:
                phone = Fernet(
                    encryption_key.encode()
                ).decrypt(
                    row["contact_ciphertext"].encode()
                ).decode()
            except (
                ValueError,
                InvalidToken,
            ):
                raise CRMError(
                    "contact_unavailable"
                ) from None

            self._activity(
                db,
                CENTRAL_WORKSPACE,
                f"owner:{owner_id}",
                "visit_contact_viewed",
                customer=row["customer_id"],
                visit_id=visit_id,
            )

            return {
                "phone": phone,
            }
