"""Central-only customer intake, narrowly scoped agent API and human assignment."""
import os
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import select

from apps.web import ai_chat_routes as chat
from apps.web.org_core_routes import principal
from core.ai_chat_crm import CRMError
from core.ai_chat_store import CENTRAL_WORKSPACE
from core.central_customer import CentralCRM, NOTICE, NOTICE_TEXT
from core.db import session_scope
from core.filing_review import lookup_filing_property
from core.models import Owner, Tenant
from core.org_core import ORG_ID, Organization, Role
from core import staging_phone
from starlette.concurrency import run_in_threadpool


public = APIRouter(prefix="/ai-chat/organization")
internal = APIRouter(prefix="/api/internal/org/v1", include_in_schema=False)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Needs(Input):
    transaction: Literal["buy", "rent", "sell"]
    property_type: Literal["apartment", "house", "shop", "land", "office", "other"] | None = None
    area_ids: list[str] = Field(default_factory=list, max_length=25)
    budget_min: int | None = Field(default=None, strict=True)
    budget_max: int | None = Field(default=None, strict=True)
    area_min: int | None = Field(default=None, strict=True)
    area_max: int | None = Field(default=None, strict=True)
    priorities: list[Literal["price", "location", "size", "parking", "elevator", "condition"]] = Field(
        default_factory=list, max_length=6)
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


class Disposition(Input):
    next_action: Literal["await_details", "review_options", "await_customer", "closed"]


class ManagerReply(Input):
    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{12,80}$")
    content: str = Field(min_length=1, max_length=4000)


class Assignment(Input):
    advisor_tenant_id: int = Field(gt=0, strict=True)


def service():
    if os.getenv("ADVISOR24_CENTRAL_CHAT_ENABLED") != "1":
        raise HTTPException(404)
    return CentralCRM(chat.store())


def invoke(operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except CRMError as exc:
        code = exc.detail["code"]
        status = {"conversation_unavailable": 404, "visit_not_found": 404,
                  "migration_required": 503, "invalid_requirements": 422}.get(code, 409)
        raise HTTPException(status, code) from None


async def customer_session(request: Request, response: Response):
    chat.check_origin(request)
    workspace, _, cookie = await chat.service_context(request)
    if workspace != CENTRAL_WORKSPACE:
        raise HTTPException(404)
    await chat.limit(request, "organization-intake", 60, 60)
    response.headers["Cache-Control"] = "no-store"
    return await chat.session(request, workspace, cookie)


@public.get("/intake")
def intake(token: str = Depends(customer_session)):
    return {**invoke(service().customer_case, token), "notice_version": NOTICE, "notice": NOTICE_TEXT,
            "staging_phone": staging_phone.enabled()}


@public.get("/intake-form", include_in_schema=False)
async def intake_form(request: Request):
    await chat.service_context(request)
    return FileResponse(chat.ROOT / "templates" / "central_customer.html", headers={
        **chat.HEADERS, "Content-Security-Policy": "default-src 'none'; script-src 'self'; "
        "style-src 'self'; font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    })


@public.get("/areas")
def areas(_token: str = Depends(customer_session)):
    from core.area_source import area_options_for_bot

    result = area_options_for_bot("tenant_001")
    if result.get("error") or result.get("stale"):
        raise HTTPException(503, "Area directory unavailable")
    return {"items": result["areas"]}


@public.put("/intake")
def save_intake(payload: Needs, token: str = Depends(customer_session)):
    needs = payload.model_dump(exclude_none=True, exclude={"priorities", "contact_method"})
    case_id = invoke(service().save_needs, token, needs, {
        "priorities": payload.priorities, "contact_method": payload.contact_method})
    return {"conversation_id": case_id}


@public.post("/phone-proof")
async def verify_phone(payload: PhoneProof, request: Request, token: str = Depends(customer_session)):
    # A trusted integration must verify and consume the proof for this exact central session.
    # No development proof or unverified-number fallback is accepted by the application.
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
        await run_in_threadpool(invoke, crm.link_verified_identity, CENTRAL_WORKSPACE, token, "mobile", phone,
                                encryption_key=encryption.encode(), index_key=index)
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
    if not case["qualified"] or payload.property_code not in case["suggested_codes"]:
        raise HTTPException(409, "Visit is not qualified")
    fixture = staging_phone.enabled() and payload.property_code == staging_phone.PROPERTY_CODE
    listing = {"specifications": {"is_published": True}} if fixture else lookup_filing_property(payload.property_code)
    if not listing["specifications"].get("is_published"):
        raise HTTPException(409, "Property not currently available for suggestion")
    return invoke(crm.request_visit, token, payload.property_code)


def relations(role: Role = Depends(principal)):
    if role != Role.CUSTOMER_RELATIONS_MANAGER:
        raise HTTPException(403)
    return service()


@internal.get("/customer-cases")
def cases(crm: CentralCRM = Depends(relations)):
    return {"items": invoke(crm.cases)}


@internal.get("/customer-cases/{case_id}")
def read_case(case_id: str, crm: CentralCRM = Depends(relations)):
    return invoke(crm.case, case_id)


@internal.get("/customer-cases/{case_id}/messages")
def messages(case_id: str, crm: CentralCRM = Depends(relations)):
    return {"items": invoke(crm.messages, case_id), "external_delivery": "disabled"}


@internal.post("/customer-cases/{case_id}/reply")
def manager_reply(case_id: str, payload: ManagerReply, crm: CentralCRM = Depends(relations)):
    return invoke(crm.record_manager_reply, case_id, payload.request_id, payload.content)


@internal.post("/customer-cases/{case_id}/suggestions")
def suggest(case_id: str, crm: CentralCRM = Depends(relations)):
    case = invoke(crm.case, case_id)
    return {"suggested_codes": invoke(crm.suggest, case_id, case["updated_at"],
                                      candidate_codes(case["requirements"]))}


@public.post("/suggestions")
def customer_suggestions(token: str = Depends(customer_session)):
    crm = service()
    case = invoke(crm.customer_case, token)
    if not case["requirements"]:
        raise HTTPException(422, "Save requirements first")
    return {"suggested_codes": invoke(crm.suggest_for_customer, token, case["needs_updated_at"],
                                      candidate_codes(case["requirements"]))}


def candidate_codes(needs):
    return [item["code"] for item in candidate_properties(needs)]


def candidate_properties(needs):
    from core.area_source import area_options_for_bot
    from core.property_selection import select_filters

    if needs.get("transaction") != "buy" or not needs.get("area_ids") or not needs.get("budget_max"):
        raise HTTPException(422, "A purchase area and budget are required for automatic suggestions")
    areas = area_options_for_bot("tenant_001")
    if areas.get("error") or areas.get("stale"):
        raise HTTPException(503, "Area directory unavailable")
    names = {item["id"]: item["name"] for item in areas["areas"]}
    if not set(needs["area_ids"]) <= names.keys():
        raise HTTPException(422, "Unknown source area")
    if staging_phone.enabled():
        name = next((names[key] for key in needs["area_ids"] if names[key] == "رشدیه"), None)
        if (name and needs.get("property_type") in (None, "apartment")
                and needs.get("budget_min", 0) <= 4_000_000_000 <= needs["budget_max"]
                and needs.get("area_min", 0) <= 90 <= needs.get("area_max", 10**18)):
            return [{"code": staging_phone.PROPERTY_CODE, "area_name": name, "price": 4_000_000_000, "area": 90}]
        return []
    filters = {"trade": "خرید", "area_ids": needs["area_ids"]}
    property_types = {"apartment": "آپارتمان", "house": "خانه", "shop": "مغازه"}
    if needs.get("property_type"):
        if needs["property_type"] not in property_types:
            raise HTTPException(422, "Property type requires manual review")
        filters["ptype"] = property_types[needs["property_type"]]
    for origin, target in (("budget_min", "price_min"), ("budget_max", "price_max"),
                           ("area_min", "space_min"), ("area_max", "space_max")):
        if origin in needs:
            filters[target] = needs[origin]
    try:
        result = select_filters("tenant_001", filters, page_size=12)
    except ValueError:
        raise HTTPException(503, "Property source unavailable") from None
    if result.freshness == "unavailable":
        raise HTTPException(502, "Property source unavailable")
    allowed_names = {names[key] for key in needs["area_ids"]}
    properties = []
    for row in result.properties:
        if row.area_name not in allowed_names or type(row.price) not in {int, float}:
            continue
        if not max(1, needs.get("budget_min", 0)) <= row.price <= needs["budget_max"]:
            continue
        if any(key in needs for key in ("area_min", "area_max")) and (
                type(row.area) not in {int, float}
                or not needs.get("area_min", 0) <= row.area <= needs.get("area_max", 10**18)):
            continue
        if not isinstance(row.code, str) or not row.code.isascii() or not row.code.isdecimal():
            continue
        properties.append({"code": row.code, "area_name": row.area_name, "price": row.price,
                           "area": row.area if type(row.area) in {int, float} and row.area > 0 else None})
    return properties


@internal.post("/customer-cases/{case_id}/outcome")
def outcome(case_id: str, payload: Disposition, crm: CentralCRM = Depends(relations)):
    invoke(crm.outcome, case_id, payload.next_action)
    return {"next_action": payload.next_action}


@internal.get("/visit-inbox")
def inbox(role: Role = Depends(principal)):
    if role != Role.CEO:
        raise HTTPException(403)
    return {"items": invoke(service().visits)}


def owner_router(platform):
    router = APIRouter(include_in_schema=False)

    def owner_account(session, db):
        organization = db.get(Organization, ORG_ID)
        owner = db.get(Owner, int(session["owner_id"]))
        if (not organization or not owner or organization.owner_id != owner.id
                or not owner.is_active or owner.role not in {"owner", "superadmin"}):
            raise HTTPException(403)
        return owner

    def require_owner(request, response, session, db):
        response.headers["Cache-Control"] = "no-store"
        chat.check_origin(request)
        if not platform._csrf_ok(request.headers.get("x-csrf-token", ""),
                                 request.cookies.get(platform.CSRF_COOKIE)):
            raise HTTPException(403)
        return owner_account(session, db)

    @router.get("/panel/visit-inbox")
    def visit_page(request: Request, session: dict = Depends(platform.current_session)):
        from core.security import issue_csrf, verify_csrf
        if os.getenv("ADVISOR24_ORG_CORE_ENABLED") != "1":
            raise HTTPException(404)
        with session_scope() as db:
            owner = owner_account(session, db)
            advisors = {row.id: row.display_name or row.bot_id for row in db.scalars(
                select(Tenant).where(Tenant.owner_id == owner.id, Tenant.bot_type == "advisor",
                                     Tenant.status == "active"))}
        visits = invoke(service().visits, True)
        for item in visits:
            for key in ("created_at", "assigned_at"):
                if item.get(key):
                    item[key] = datetime.fromtimestamp(item[key], timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        previous = request.cookies.get(platform.CSRF_COOKIE, "")
        csrf = previous if previous and verify_csrf(previous) else issue_csrf()
        response = platform._user_template(request, session, "صندوق بازدید",
                                           template="owner_visit_inbox.html", visits=visits, advisors=advisors, csrf=csrf)
        response.headers["Cache-Control"] = "no-store"
        if csrf != previous:
            response.set_cookie(platform.CSRF_COOKIE, csrf, samesite="lax", secure=request.url.scheme == "https")
        return response

    @router.post("/api/org/visit-inbox/{visit_id}/assignment")
    def assign(visit_id: str, payload: Assignment, request: Request, response: Response,
               session: dict = Depends(platform.current_session)):
        with session_scope() as db:
            owner = require_owner(request, response, session, db)
            # No implicit selection, platform-wide directory assignment, or cross-owner delegation.
            advisor = db.scalar(select(Tenant).where(Tenant.id == payload.advisor_tenant_id,
                                Tenant.bot_type == "advisor", Tenant.status == "active", Tenant.owner_id == owner.id))
            if not advisor:
                raise HTTPException(404)
            return invoke(service().assign, visit_id, owner.id, advisor.id)

    @router.post("/api/org/visit-inbox/{visit_id}/contact")
    def contact(visit_id: str, request: Request, response: Response,
                session: dict = Depends(platform.current_session)):
        with session_scope() as db:
            owner = require_owner(request, response, session, db)
            return invoke(service().owner_contact, visit_id, owner.id,
                          os.getenv("ADVISOR24_CENTRAL_CONTACT_KEY", ""))

    return router
