"""Central-only customer intake, narrowly scoped agent API and human assignment."""
import os
import re
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from ai_chat.web import ai_chat_routes as chat
from apps.web.org_core_routes import principal
from core import staging_phone
from ai_chat.core.ai_chat_crm import CRMError, conversation_requirements, search_requirements
from ai_chat.core.ai_chat_store import CENTRAL_WORKSPACE
from ai_chat.core.ai_chat_manager import conversation_detail, demand_without_files, list_conversations
from core.area_source import area_options_for_bot, normalize_area_name
from core.central_customer import CentralCRM, NOTICE, NOTICE_TEXT
from core.db import session_scope
from core.filing_review import lookup_filing_property
from core.models import Owner, Tenant
from core.org_core import ORG_ID, Organization, Role


public = APIRouter(prefix="/ai-chat/organization")
internal = APIRouter(prefix="/api/internal/org/v1", include_in_schema=False)

BOT_ID = "tenant_001"
SEARCH_PAGE_SIZE = 24
SHORTLIST_SIZE = 6

_PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_EMPTY_VALUES = {"", "ثبت نشده", "ثبت‌نشده", "نامشخص", "null", "none", "-"}
_ORDINAL_FLOORS = {
    "اول": 1, "یکم": 1, "دوم": 2, "سوم": 3, "چهارم": 4, "پنجم": 5,
    "ششم": 6, "هفتم": 7, "هشتم": 8, "نهم": 9, "دهم": 10,
}


# ---------------------------------------------------------------------------
# Input models
# ---------------------------------------------------------------------------

class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Needs(Input):
    transaction: Literal["buy", "rent", "sell"]
    property_type: Literal["apartment", "house", "shop", "land", "office", "other"] | None = None

    area_ids: list[str] = Field(default_factory=list, max_length=25)

    budget_min: int | None = Field(default=None, ge=0, le=10**18, strict=True)
    budget_max: int | None = Field(default=None, ge=0, le=10**18, strict=True)
    monthly_rent_max: int | None = Field(default=None, ge=0, le=10**18, strict=True)
    full_mortgage: bool | None = Field(default=None, strict=True)

    area_min: int | None = Field(default=None, ge=1, le=100000, strict=True)
    area_max: int | None = Field(default=None, ge=1, le=100000, strict=True)

    rooms_min: int | None = Field(default=None, ge=0, le=50, strict=True)
    rooms_max: int | None = Field(default=None, ge=0, le=50, strict=True)

    floor_min: int | None = Field(default=None, ge=0, le=200, strict=True)
    floor_max: int | None = Field(default=None, ge=0, le=200, strict=True)
    exclude_floors: list[int] = Field(default_factory=list, max_length=10)

    total_floors_min: int | None = Field(default=None, ge=0, le=200, strict=True)
    total_floors_max: int | None = Field(default=None, ge=0, le=200, strict=True)

    units_min: int | None = Field(default=None, ge=0, le=100, strict=True)
    units_max: int | None = Field(default=None, ge=0, le=100, strict=True)

    construct_types: list[str] = Field(default_factory=list, max_length=10)
    deed_types: list[str] = Field(default_factory=list, max_length=10)

    elevator: bool | None = Field(default=None, strict=True)
    parking: bool | None = Field(default=None, strict=True)
    warehouse: bool | None = Field(default=None, strict=True)
    installation: bool | None = Field(default=None, strict=True)
    luxury: bool | None = Field(default=None, strict=True)
    ocasion: bool | None = Field(default=None, strict=True)
    urgent: bool | None = Field(default=None, strict=True)

    priorities: list[
        Literal["price", "location", "size", "parking", "elevator", "condition"]
    ] = Field(default_factory=list, max_length=6)

    contact_method: Literal["chat", "phone"] = "chat"


class Consent(Input):
    purpose: Literal["advisor_share", "phone_contact", "viewing"]
    version: str
    grant: bool = Field(strict=True)


class PhoneProof(Input):
    proof: SecretStr


class Visit(Input):
    property_code: str = Field(pattern=r"^[0-9]{3,32}$")
    explicitly_confirmed: bool = Field(strict=True)


class VisitSelection(Input):
    selected: bool = Field(strict=True)


class Disposition(Input):
    next_action: Literal["await_details", "review_options", "await_customer", "closed"]


class ManagerReply(Input):
    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{12,80}$")
    content: str = Field(min_length=1, max_length=4000)


class Assignment(Input):
    advisor_tenant_id: int = Field(gt=0, strict=True)


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def service():
    if os.getenv("ADVISOR24_CENTRAL_CHAT_ENABLED") != "1":
        raise HTTPException(404)
    return CentralCRM(chat.store())


def invoke(operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except CRMError as exc:
        code = exc.detail["code"]
        status = {
            "conversation_unavailable": 404,
            "visit_not_found": 404,
            "migration_required": 503,
            "invalid_requirements": 422,
            "invalid_preferences": 422,
            "invalid_property_code": 422,
            "invalid_disposition": 422,
            "property_not_suggested": 409,
            "visit_not_qualified": 409,
            "case_changed": 409,
            "consent_required": 409,
            "identity_required": 409,
        }.get(code, 409)
        raise HTTPException(status, code) from None


async def customer_session(request: Request, response: Response):
    chat.check_origin(request)
    workspace, _, cookie = await chat.service_context(request)

    if workspace != CENTRAL_WORKSPACE:
        raise HTTPException(404)

    await chat.limit(request, "organization-intake", 60, 60)
    response.headers["Cache-Control"] = "no-store"
    return await chat.session(request, workspace, cookie)


def _area_directory():
    """Return the stored area directory without requesting the upstream source."""
    result = area_options_for_bot(BOT_ID, cached_only=True)
    directory = {}

    for item in result.get("areas", []) or []:
        source_id = item.get("id")
        name = item.get("name")
        if source_id is None or not name:
            continue
        directory[str(source_id)] = {"source_id": source_id, "name": str(name)}

    return directory


# ---------------------------------------------------------------------------
# Public customer routes
# ---------------------------------------------------------------------------

@public.get("/intake")
def intake(token: str = Depends(customer_session)):
    return {
        **invoke(service().customer_case, token),
        "notice_version": NOTICE,
        "notice": NOTICE_TEXT,
        "staging_phone": staging_phone.enabled(),
    }


@public.get("/intake-form", include_in_schema=False)
async def intake_form(request: Request):
    await chat.service_context(request)
    return FileResponse(
        chat.ROOT / "templates" / "central_customer.html",
        headers={
            **chat.HEADERS,
            "Content-Security-Policy": (
                "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
                "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
            ),
        },
    )


@public.get("/areas")
def areas(_token: str = Depends(customer_session)):
    directory = _area_directory()

    if not directory:
        raise HTTPException(503, "Area directory unavailable")

    items = sorted(
        ({"id": key, "name": value["name"]} for key, value in directory.items()),
        key=lambda item: normalize_area_name(item["name"]),
    )
    return {"items": items}


@public.put("/intake")
def save_intake(payload: Needs, token: str = Depends(customer_session)):
    needs = payload.model_dump(exclude_none=True, exclude={"priorities", "contact_method"})

    for key in ("exclude_floors", "construct_types", "deed_types"):
        if not needs.get(key):
            needs.pop(key, None)

    needs["area_ids"] = list(dict.fromkeys(str(item) for item in needs.get("area_ids", [])))

    if needs["area_ids"]:
        directory = _area_directory()
        if not directory:
            raise HTTPException(503, "Area directory unavailable")
        if any(item not in directory for item in needs["area_ids"]):
            raise HTTPException(422, "Unknown source area")

    for field in ("budget", "area", "rooms", "floor", "total_floors", "units"):
        low, high = needs.get(f"{field}_min"), needs.get(f"{field}_max")
        if low is not None and high is not None and low > high:
            raise HTTPException(422, f"Invalid {field} range")

    case_id = invoke(
        service().save_needs,
        token,
        needs,
        {"priorities": payload.priorities, "contact_method": payload.contact_method},
    )
    return {"conversation_id": case_id}


@public.post("/phone-proof")
async def verify_phone(payload: PhoneProof, request: Request, token: str = Depends(customer_session)):
    # A trusted integration must verify and consume the proof for this exact
    # central session. No development proof or unverified fallback is accepted.
    verifier = getattr(request.app.state, "central_phone_verifier", None)

    if verifier is None and staging_phone.enabled():
        verifier = staging_phone.verify

    if verifier is None:
        from core.central_phone_provider import PhoneVerificationProvider
        try:
            verifier = PhoneVerificationProvider.configured()
        except ValueError:
            raise HTTPException(503, "Phone verification unavailable") from None

    encryption = os.getenv("ADVISOR24_CENTRAL_CONTACT_KEY", "")
    index = os.getenv("ADVISOR24_CENTRAL_CONTACT_INDEX_KEY", "").encode()

    if verifier is None or not encryption or len(index) < 32:
        raise HTTPException(503, "Phone verification unavailable")

    proof = payload.proof.get_secret_value()
    if not 1 <= len(proof) <= 2048:
        raise HTTPException(422, "Invalid proof")

    crm = service()
    reference = await run_in_threadpool(invoke, crm.reference, token)

    try:
        phone = await verifier(reference, proof)
    except Exception:
        raise HTTPException(503, "Phone verification unavailable") from None

    if not isinstance(phone, str):
        raise HTTPException(422, "Invalid proof")

    try:
        await run_in_threadpool(
            invoke,
            crm.link_verified_identity,
            CENTRAL_WORKSPACE,
            token,
            "mobile",
            phone,
            encryption_key=encryption.encode(),
            index_key=index,
        )
    except ValueError:
        raise HTTPException(503, "Phone verification unavailable") from None

    return {"verified": True}


@public.post("/consent")
def consent(payload: Consent, token: str = Depends(customer_session)):
    if payload.version != NOTICE:
        raise HTTPException(422, "Notice version changed")

    invoke(service().consent, CENTRAL_WORKSPACE, token, payload.purpose, NOTICE, grant=payload.grant)
    return {"granted": payload.grant}


@public.post("/visit")
def request_visit(payload: Visit, token: str = Depends(customer_session)):
    # Explicit action from the customer; no organization role can submit it.
    if not payload.explicitly_confirmed:
        raise HTTPException(422, "Explicit visit confirmation required")

    crm = service()
    case = invoke(crm.customer_case, token)

    if not case["qualified"]:
        missing = []
        if not case.get("phone_verified"):
            missing.append("phone")
        missing.extend(kind for kind, granted in (case.get("consents") or {}).items() if not granted)
        raise HTTPException(409, {"code": "visit_not_qualified", "missing": missing})

    if payload.property_code not in case["suggested_codes"]:
        raise HTTPException(409, "property_not_suggested")

    fixture = staging_phone.enabled() and payload.property_code == staging_phone.PROPERTY_CODE

    if fixture:
        listing = {"status": "found", "specifications": {"is_published": True}}
    else:
        try:
            listing = lookup_filing_property(payload.property_code)
        except Exception:
            raise HTTPException(503, "Property verification unavailable") from None

    specifications = listing.get("specifications", {}) if isinstance(listing, dict) else {}

    if not specifications.get("is_published"):
        raise HTTPException(409, "Property not currently available for suggestion")

    result = invoke(crm.request_visit, token, payload.property_code)
    # Transfer source campaign id to CRM (best effort).
    try:
        campaign_id = chat._campaign_short_id(request.cookies.get(chat.CAMPAIGN_COOKIE, "")) or \
            chat._campaign_short_id(request.query_params.get("c", "")) or \
            chat._campaign_short_id(request.query_params.get("campaign", ""))
        if campaign_id:
            from ai_chat.core.ai_chat_crm_campaigns import CampaignService
            from core.db import engine as panel_engine
            visitor_token = request.cookies.get(chat.VISITOR_COOKIE, "")
            CampaignService(panel_engine, env=os.environ).record_event(
                campaign_id, "visit_request", visitor_token=visitor_token,
                session_token=token if len(token) == 43 else "",
            )
    except Exception:
        pass
    return {**result, "registered": True}


@public.post("/suggestions")
def customer_suggestions(token: str = Depends(customer_session)):
    crm = service()
    case = invoke(crm.customer_case, token)

    if not case["requirements"]:
        raise HTTPException(422, "Save requirements first")

    codes = candidate_codes(case["requirements"])
    return {
        "suggested_codes": invoke(crm.suggest_for_customer, token, case["needs_updated_at"], codes)
    }


@public.get("/visit-selections")
def get_visit_selections(token: str = Depends(customer_session)):
    return {"selections": invoke(service().visit_selections, token)}


@public.get("/visit-selections/request-status")
def get_visit_request_status(token: str = Depends(customer_session)):
    return {"request": invoke(service().latest_visit_request, token)}


@public.post("/visit-selections/selection/{property_code}")
def toggle_visit_selection(property_code: str, payload: VisitSelection, token: str = Depends(customer_session)):
    if not re.fullmatch(r"[0-9]{3,32}", property_code):
        raise HTTPException(422, "Invalid property code")
    if payload.selected:
        try:
            listing = lookup_filing_property(property_code, include_images=True)
        except Exception:
            raise HTTPException(503, "Property verification unavailable") from None
        specs = listing.get("specifications", {}) if isinstance(listing, dict) else {}
        if listing.get("status") != "found" or not specs.get("is_published"):
            raise HTTPException(409, "Property not currently available")
    return {"selections": invoke(service().toggle_visit_selection, token, property_code, payload.selected)}


class ConfirmVisitSelectionsBody(BaseModel):
    model_config = ConfigDict(extra="ignore")
    note: str = Field(default="", max_length=500)


@public.post("/visit-selections/confirm")
def confirm_visit_selections(token: str = Depends(customer_session), body: ConfirmVisitSelectionsBody = None):
    note = (body.note if body else "").strip()[:500]
    crm = service()
    selections = invoke(crm.visit_selections, token)
    if not selections and not invoke(crm.has_confirmed_visit_request, token):
        raise HTTPException(409, "visit_selection_empty")
    for selected in selections:
        try:
            detail = lookup_filing_property(selected["code"], include_images=False)
        except Exception:
            raise HTTPException(503, "Property verification unavailable") from None
        specs = detail.get("specifications", {}) if isinstance(detail, dict) else {}
        if detail.get("status") != "found" or not specs.get("is_published"):
            raise HTTPException(409, "property_not_available")
    result = invoke(crm.confirm_visit_selections, token, note=note)
    # Transfer source campaign id to CRM (best effort, never breaks visit request).
    try:
        campaign_id = chat._campaign_short_id(request.cookies.get(chat.CAMPAIGN_COOKIE, "")) or             chat._campaign_short_id(request.query_params.get("c", "")) or             chat._campaign_short_id(request.query_params.get("campaign", ""))
        if campaign_id:
            from ai_chat.core.ai_chat_crm_campaigns import CampaignService
            from core.db import engine as panel_engine
            visitor_token = request.cookies.get(chat.VISITOR_COOKIE, "")
            CampaignService(panel_engine, env=os.environ).record_event(
                campaign_id, "visit_request", visitor_token=visitor_token,
                session_token=token if len(token) == 43 else "",
            )
    except Exception:
        pass
    # Transfer story link attribution (best effort) if available.
    try:
        cookie_name = getattr(chat, "STORY_LINK_COOKIE", None)
        story_link_id = cookie_name and request.cookies.get(cookie_name, "")
        if story_link_id and hasattr(crm, "record_story_visit_attribution"):
            invoke(crm.record_story_visit_attribution, token, result.get("id"), story_link_id)
    except Exception:
        pass
    return {**result, "selections": []}

def owner_router(platform):
    router = APIRouter(include_in_schema=False)

    def owner_account(session, db):
        organization = db.get(Organization, ORG_ID)
        owner = db.get(Owner, int(session["owner_id"]))

        if (
            not organization
            or not owner
            or organization.owner_id != owner.id
            or not owner.is_active
            or owner.role not in {"owner", "superadmin"}
        ):
            raise HTTPException(403)

        return owner

    def require_owner(request, response, session, db):
        response.headers["Cache-Control"] = "no-store"
        chat.check_origin(request)

        if not platform._csrf_ok(
            request.headers.get("x-csrf-token", ""),
            request.cookies.get(platform.CSRF_COOKIE),
        ):
            raise HTTPException(403)

        return owner_account(session, db)

    @router.get("/panel/visit-inbox")
    def visit_page(request: Request, session: dict = Depends(platform.current_session)):
        from core.security import issue_csrf, verify_csrf

        if os.getenv("ADVISOR24_ORG_CORE_ENABLED") != "1":
            raise HTTPException(404)

        with session_scope() as db:
            owner = owner_account(session, db)
            advisors = {
                row.id: row.display_name or row.bot_id
                for row in db.scalars(
                    select(Tenant).where(
                        Tenant.owner_id == owner.id,
                        Tenant.bot_type == "advisor",
                        Tenant.status == "active",
                    )
                )
            }

        visits = invoke(service().visits, True)

        for item in visits:
            for key in ("created_at", "assigned_at"):
                if item.get(key):
                    item[key] = datetime.fromtimestamp(item[key], timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

        previous = request.cookies.get(platform.CSRF_COOKIE, "")
        csrf = previous if previous and verify_csrf(previous) else issue_csrf()

        response = platform._user_template(
            request,
            session,
            "صندوق بازدید",
            template="owner_visit_inbox.html",
            visits=visits,
            advisors=advisors,
            csrf=csrf,
        )
        response.headers["Cache-Control"] = "no-store"

        if csrf != previous:
            response.set_cookie(
                platform.CSRF_COOKIE,
                csrf,
                samesite="lax",
                secure=request.url.scheme == "https",
            )

        return response

    @router.post("/api/org/visit-inbox/{visit_id}/assignment")
    def assign(
        visit_id: str,
        payload: Assignment,
        request: Request,
        response: Response,
        session: dict = Depends(platform.current_session),
    ):
        with session_scope() as db:
            owner = require_owner(request, response, session, db)

            # No implicit selection, platform-wide assignment or cross-owner delegation.
            advisor = db.scalar(
                select(Tenant).where(
                    Tenant.id == payload.advisor_tenant_id,
                    Tenant.bot_type == "advisor",
                    Tenant.status == "active",
                    Tenant.owner_id == owner.id,
                )
            )

            if not advisor:
                raise HTTPException(404)

            return invoke(service().assign, visit_id, owner.id, advisor.id)

    @router.post("/api/org/visit-inbox/{visit_id}/complete")
    def complete(visit_id: str, request: Request, response: Response,
                 session: dict = Depends(platform.current_session)):
        with session_scope() as db:
            owner = require_owner(request, response, session, db)
            return invoke(service().complete_visit, visit_id, owner.id)

    @router.post("/api/org/visit-inbox/{visit_id}/contact")
    def contact(
        visit_id: str,
        request: Request,
        response: Response,
        session: dict = Depends(platform.current_session),
    ):
        with session_scope() as db:
            owner = require_owner(request, response, session, db)

            encryption_key = os.getenv("ADVISOR24_CENTRAL_CONTACT_KEY", "")
            if not encryption_key:
                raise HTTPException(503, "Contact access unavailable")

            return invoke(service().owner_contact, visit_id, owner.id, encryption_key)

    return router
