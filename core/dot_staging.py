"""Deterministic synthetic fixtures and transactional central-inbox operations."""
import hashlib
import json
from datetime import date, datetime, time, timezone
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ai_chat.core.ai_chat_crm import CRMError
from ai_chat.core.ai_chat_store import CENTRAL_WORKSPACE
from core.central_customer import CentralCRM


SOURCE = "advisor24-staging-synthetic-v1"
REGIONS = ("STG-North", "STG-East", "STG-South", "STG-West")
PROPERTY_TYPES = ("apartment", "house", "office")
CUSTOMER_IDS = tuple(f"STG-C{i:03}" for i in range(1, 7))
MISSION_ID = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")]
NonNegative = Annotated[int, Field(ge=0, le=10**18, strict=True)]
AreaLabel = Annotated[str, Field(min_length=1, max_length=60)]


def fixture(number):
    region = REGIONS[(number - 1) % len(REGIONS)]
    area = 45 + 4 * number
    price = None if number % 11 == 0 else 1_800_000_000 + (number * 37 % 41) * 175_000_000
    property_id = f"STG-P{number:03}"
    return {
        "id": property_id, "code": f"STG-{number:03}", "staging_record_id": property_id,
        "region": region, "subregion": f"{region}-{1 + (number - 1) // 4 % 3}",
        "area": area, "total_price": price, "price_per_sqm": round(price / area) if price else None,
        "currency": "IRT", "price_basis": "synthetic_asking_price",
        "building_age": number * 3 % 25, "floor": number % 7, "rooms": 1 + number % 4,
        "property_type": PROPERTY_TYPES[(number - 1) % len(PROPERTY_TYPES)],
        "listing_status": "draft" if number % 7 == 0 else "published",
        "advantages": ["parking", "elevator"] if number % 3 == 0 else ["storage"],
        "legal_status": None if number % 5 == 0 else "synthetic_title_reviewed",
        "appraisal_status": "synthetic_reviewed" if number % 4 == 0 else None,
        "updated_at": date(2026, 12, 1 + number % 5).isoformat(),
    }


PROPERTIES = {row["id"]: row for row in map(fixture, range(1, 37))}


def filing_fixture(row):
    """Synthetic catalog projection; do not mutate the legacy fixtures."""
    number = int(row["id"].removeprefix("STG-P"))
    rental = number % 6 == 0
    status = "expired" if number % 13 == 0 else row["listing_status"]
    return {
        **row, "listing_status": status, "trade_type": "rent" if rental else "sale",
        "currency_unit": "toman", "total_price": None if rental else row["total_price"],
        "price_per_sqm": None if rental else row["price_per_sqm"],
        "rent_deposit": 200_000_000 + number * 1_000_000 if rental else None,
        "monthly_rent": 5_000_000 + number * 100_000 if rental else None,
        "price_basis": "synthetic_rental_terms" if rental else row["price_basis"],
        "availability": None, "availability_checked_at": None, "viewing_availability": None,
        "appraisal_amount": None, "appraisal_date": None, "appraisal_source": None,
        "seller_readiness": None, "payment_terms": None, "commission_status": None,
        "documented_defects": None, "source": SOURCE,
    }


class StagingInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class StagingSearch(StagingInput):
    region: AreaLabel | None = None
    subregion: AreaLabel | None = None
    min_price: NonNegative | None = None
    max_price: NonNegative | None = None
    min_area: NonNegative | None = None
    max_area: NonNegative | None = None
    property_type: Literal["apartment", "house", "office"] | None = None
    listing_status: Literal["published", "draft"] | None = None
    advantage: Literal["parking", "elevator", "storage"] | None = None
    limit: int = Field(default=20, ge=1, le=50, strict=True)
    cursor: str | None = Field(default=None, pattern=r"^[a-f0-9]{16}:[1-9][0-9]?$")
    dot_mission_id: MISSION_ID | None = None

    @model_validator(mode="after")
    def ordered_ranges(self):
        for lower, upper in ((self.min_price, self.max_price), (self.min_area, self.max_area)):
            if lower is not None and upper is not None and lower > upper:
                raise ValueError("Minimum must not exceed maximum")
        return self


class StagingVisit(StagingInput):
    synthetic_customer_id: str = Field(pattern=r"^STG-C[0-9]{3}$")
    synthetic_property_id: str = Field(pattern=r"^STG-P[0-9]{3}$")
    requested_date: date
    requested_time: time
    customer_message: str = Field(min_length=1, max_length=500)
    readiness_confirmed: bool = Field(strict=True)
    consent_confirmed: bool = Field(strict=True)
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9_-]{12,80}$")
    dot_mission_id: MISSION_ID


class FilingStagingSearch(StagingSearch):
    listing_status: Literal["published", "draft", "expired"] | None = None
    trade_type: Literal["sale", "rent"] | None = None
    min_rent_deposit: NonNegative | None = None
    max_rent_deposit: NonNegative | None = None
    min_monthly_rent: NonNegative | None = None
    max_monthly_rent: NonNegative | None = None
    min_price_per_sqm: NonNegative | None = None
    max_price_per_sqm: NonNegative | None = None
    min_rooms: NonNegative | None = None
    max_rooms: NonNegative | None = None
    min_building_age: NonNegative | None = None
    max_building_age: NonNegative | None = None
    min_floor: NonNegative | None = None
    max_floor: NonNegative | None = None
    appraisal_status: Literal["synthetic_reviewed", "unknown"] | None = None

    @model_validator(mode="after")
    def ordered_filing_ranges(self):
        for field in ("price_per_sqm", "rooms", "building_age", "floor", "rent_deposit", "monthly_rent"):
            low, high = getattr(self, f"min_{field}"), getattr(self, f"max_{field}")
            if low is not None and high is not None and low > high:
                raise ValueError(f"Minimum exceeds maximum for {field}")
        return self


def search(queries):
    filters = queries.model_dump(exclude_none=True, exclude={"limit", "cursor", "dot_mission_id"})
    filing = isinstance(queries, FilingStagingSearch)
    snapshot = "filing-catalog-v2" if filing else SOURCE
    fingerprint = hashlib.sha256(json.dumps([snapshot, filters], sort_keys=True).encode()).hexdigest()[:16]
    categorical = {key: filters[key] for key in ("region", "subregion", "property_type", "listing_status")
                   if key in filters}
    rows = []
    for row in sorted(PROPERTIES.values(), key=lambda item: item["id"]):
        if filing:
            row = filing_fixture(row)
        if any(row[key].casefold() != value.casefold() for key, value in categorical.items()):
            continue
        if queries.advantage and queries.advantage not in row["advantages"]:
            continue
        if not in_range(row["total_price"], queries.min_price, queries.max_price):
            continue
        if filing:
            if queries.trade_type and row["trade_type"] != queries.trade_type:
                continue
            if any(not in_range(row[field], getattr(queries, f"min_{field}"),
                                getattr(queries, f"max_{field}"))
                   for field in ("price_per_sqm", "rooms", "building_age", "floor", "rent_deposit", "monthly_rent")):
                continue
            if queries.appraisal_status and (row["appraisal_status"] or "unknown") != queries.appraisal_status:
                continue
        if in_range(row["area"], queries.min_area, queries.max_area):
            rows.append(row)
    offset = 0
    if queries.cursor:
        prefix, position = queries.cursor.split(":")
        offset = int(position)
        if prefix != fingerprint or offset >= len(rows):
            raise CRMError("invalid_cursor")
    end = offset + queries.limit
    return {"source": SOURCE, "total": len(rows), "properties": rows[offset:end],
            "next_cursor": f"{fingerprint}:{end}" if end < len(rows) else None}


def in_range(value, lower, upper):
    if value is None:
        return lower is None and upper is None
    return (lower is None or lower <= value) and (upper is None or value <= upper)


class DotStagingCRM(CentralCRM):
    def search_properties(self, queries, actor):
        page = search(queries)
        with self.transaction() as db:
            self._activity(db, CENTRAL_WORKSPACE, actor, "dot_staging_properties_searched",
                           dot_mission_id=queries.dot_mission_id, count=len(page["properties"]), source=SOURCE)
        return page

    def create_synthetic_visit(self, request, actor):
        if not request.readiness_confirmed or not request.consent_confirmed:
            raise CRMError("readiness_and_consent_required")
        customer = request.synthetic_customer_id
        property_row = PROPERTIES.get(request.synthetic_property_id)
        if customer not in CUSTOMER_IDS or property_row is None:
            raise CRMError("unknown_synthetic_fixture")
        payload = request.model_dump_json(exclude={"idempotency_key"})
        with self.transaction() as db:
            if not db.execute("SELECT 1 FROM chat_schema_versions WHERE version=7").fetchone():
                raise CRMError("migration_required")
            existing = db.execute("""
                SELECT v.id,v.status,v.created_at,s.payload
                FROM chat_dot_staging_visits s JOIN chat_central_visits v ON v.id=s.visit_id
                WHERE s.idempotency_key=? AND v.workspace=?
            """, (request.idempotency_key, CENTRAL_WORKSPACE)).fetchone()
            if existing:
                if existing["payload"] != payload:
                    raise CRMError("idempotency_conflict")
                visit_id, status, created_at = existing["id"], existing["status"], existing["created_at"]
            else:
                visit_id, conversation_id, created_at = uuid4().hex, uuid4().hex, datetime.now(timezone.utc).timestamp()
                db.execute("INSERT OR IGNORE INTO chat_customers(id,workspace,created_at) VALUES (?,?,?)",
                           (customer, CENTRAL_WORKSPACE, created_at))
                db.execute("INSERT INTO chat_visitors(id,created_at) VALUES (?,?)", (conversation_id, created_at))
                db.execute("""
                    INSERT INTO chat_conversations(id,visitor_id,workspace,customer_id,created_at)
                    VALUES (?,?,?,?,?)
                """, (conversation_id, conversation_id, CENTRAL_WORKSPACE, customer, created_at))
                db.execute("INSERT INTO chat_central_cases VALUES (?,?,?,NULL,?)",
                           (conversation_id, "{}", "{}", created_at))
                db.execute("INSERT INTO chat_central_suggestions VALUES (?,?,?,?)",
                           (conversation_id, property_row["code"], created_at, created_at))
                if not self._insert_pending_visit(
                    db, visit_id, conversation_id, customer, property_row["code"], created_at
                ):
                    raise CRMError("duplicate_synthetic_visit")
                status = "pending_assignment"
                # No outbox, provider, real identity, or assignment is created.
                db.execute("INSERT INTO chat_dot_staging_visits VALUES (?,?,?)",
                           (visit_id, request.idempotency_key, payload))
            self._activity(db, CENTRAL_WORKSPACE, actor,
                           "dot_staging_visit_replayed" if existing else "dot_staging_visit_created",
                           customer=customer, visit_id=visit_id, dot_mission_id=request.dot_mission_id,
                           source=SOURCE, external_delivery="disabled")
        return {"id": visit_id, "synthetic_customer_id": customer, "synthetic_property_id": property_row["id"],
                "status": status, "created_at": datetime.fromtimestamp(created_at, timezone.utc).isoformat(),
                "dot_mission_id": request.dot_mission_id, "idempotency_result": "replayed" if existing else "created",
                "external_delivery": "disabled"}
