"""Opt-in, bearer-authenticated organization API. No advisor chat access."""
import hashlib
import hmac
import json
import os
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from apps.web.property_api_routes import _lookup_property, _normalize_code
from core.db import session_scope
from core.filing_review import CRITERIA, Evidence, evaluate, lookup_filing_property
from core.models import AdminAudit, Owner
from core.org_core import FilingBrief, MarketingAnalysis, Mission, MissionAssessment, MissionContract, MissionEvent, Organization, ORG_ID, Role
from core.org_marketing import MarketingSnapshot, analyze, content_proposal
from core.org_hierarchy import legacy_missions, member_scoped, members, mission_access, units, membership_schema_available


router = APIRouter(prefix="/api/internal/org/v1", include_in_schema=False)
bearer = HTTPBearer(auto_error=False)


MAX_FILING_CODES = 50


class FilingPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    codes: list[str] = Field(min_length=1, max_length=MAX_FILING_CODES)
    priority: Literal["low", "normal", "high", "urgent"]
    deadline: AwareDatetime
    acceptance_criteria: str = Field(min_length=1, max_length=3000)

    @field_validator("codes")
    @classmethod
    def normalize(cls, values):
        codes = [_normalize_code(value) for value in values]
        if len(set(codes)) != len(codes):
            raise ValueError("duplicate property codes")
        return codes


class CreateMission(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    assignee: Literal[Role.FILING_MANAGER, Role.MARKETING_MANAGER, Role.CUSTOMER_RELATIONS_MANAGER,
                      Role.SALES_MANAGER, Role.MARKET_RESEARCH_MANAGER, Role.MONITORING_MANAGER]
    title: str = Field(min_length=1, max_length=160)
    brief: str = Field(min_length=1, max_length=4000)
    filing: FilingPlan | None = None
    request_key: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{12,80}$")
    priority: Literal["low", "normal", "high", "urgent"] | None = None
    deadline: AwareDatetime | None = None
    acceptance_criteria: str | None = Field(default=None, min_length=1, max_length=3000)


class MarketingFileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    request_key: str = Field(pattern=r"^[A-Za-z0-9_-]{12,80}$")
    area: str = Field(min_length=1, max_length=100)
    max_budget: int = Field(gt=0, le=10**18, strict=True)
    deadline: AwareDatetime
    signal_id: str | None = Field(default=None, max_length=60)


class Progress(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    status: Literal["running", "completed", "failed"]
    revision: int = Field(ge=1)
    report: str | None = Field(default=None, min_length=1, max_length=8000)


def principal(request: Request, response: Response,
              credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    response.headers["Cache-Control"] = "no-store"
    if os.getenv("ADVISOR24_ORG_CORE_ENABLED") != "1":
        raise HTTPException(404)
    # Browser sessions and the legacy shared property API key never grant access.
    if request.headers.get("origin"):
        raise HTTPException(403)
    tokens = {role: os.getenv(f"ADVISOR24_ORG_TOKEN_{role}", "") for role in Role}
    # Every manager has an independent machine identity.  A partially
    # configured deployment must fail closed instead of silently running with
    # only a subset of the organization.
    configured = list(tokens.values())
    legacy_key = os.getenv("PROPERTY_LOOKUP_API_KEY", "").strip()
    if (not all(configured) or len(set(configured)) != len(configured)
            or legacy_key in configured or any(len(token) < 32 for token in configured)):
        raise HTTPException(503, "Invalid organization credential configuration")
    digest = hashlib.sha256((credentials.credentials if credentials else "").encode()).digest()
    for role, token in tokens.items():
        if token and hmac.compare_digest(digest, hashlib.sha256(token.encode()).digest()):
            with session_scope() as db:
                org = db.get(Organization, ORG_ID)
                owner = db.get(Owner, org.owner_id) if org and org.owner_id is not None else None
                if not owner or not owner.is_active or owner.role not in {"owner", "superadmin"}:
                    raise HTTPException(503, "Organization owner is not bound or active")
            return role
    raise HTTPException(401, headers={"WWW-Authenticate": "Bearer"})


@router.get("/identity")
def read_identity(role: Role = Depends(principal)):
    return {"role": role}


def mission_view(row):
    return {key: getattr(row, key) for key in ("id", "assignee", "title", "brief", "status", "revision")}


def visible_mission(db, mission_id, role, *, allow_member_scoped=False):
    if member_scoped(db, mission_id) and not allow_member_scoped:
        raise HTTPException(404)
    row = db.get(Mission, mission_id)
    if not row or row.organization_id != ORG_ID or (role != Role.CEO and row.assignee != role):
        raise HTTPException(404)
    return row


@router.post("/missions", status_code=201)
def create_mission(payload: CreateMission, role: Role = Depends(principal)):
    if (payload.request_key or "").startswith("dotbridge-"):
        raise HTTPException(422, "Reserved console request key")
    return create_filing_or_specialist_mission(payload, role)


def create_filing_or_specialist_mission(payload, role):
    if role != Role.CEO:
        raise HTTPException(403)
    if payload.filing and (payload.assignee != Role.FILING_MANAGER
                           or payload.filing.deadline <= datetime.now(timezone.utc)):
        raise HTTPException(422, "Filing plan requires a filing assignee and a future deadline")
    if payload.deadline and payload.deadline <= datetime.now(timezone.utc):
        raise HTTPException(422, "Deadline must be in the future")
    plan = payload.filing.model_dump(mode="json") if payload.filing else None
    contract = {"priority": payload.priority or (plan or {}).get("priority", "normal"),
                "deadline": payload.deadline.isoformat() if payload.deadline else (plan or {}).get("deadline"),
                "acceptance_criteria": payload.acceptance_criteria or (plan or {}).get("acceptance_criteria")}
    return open_mission(role, payload.request_key, payload.assignee, payload.title, payload.brief,
                        contract, plan)


def open_mission(actor, request_key, assignee, title, brief, contract, plan=None):
    fingerprint = hashlib.sha256(json.dumps(
        [assignee, title, brief, contract, plan], sort_keys=True).encode()).hexdigest()

    def existing(db):
        if not request_key:
            return None
        entry = db.scalar(select(MissionContract).where(MissionContract.actor == actor,
                                                       MissionContract.request_key == request_key))
        if entry is None:
            return None
        if member_scoped(db, entry.mission_id):
            raise HTTPException(404)
        if entry.fingerprint != fingerprint:
            raise HTTPException(409, "Request key already used for different input")
        return {**mission_view(db.get(Mission, entry.mission_id)), "filing": plan, "contract": entry.details}

    try:
        with session_scope() as db:
            previous = existing(db)
            if previous:
                return previous
            row = Mission(organization_id=ORG_ID, assignee=assignee, title=title, brief=brief)
            db.add(row)
            db.flush()
            db.add(MissionEvent(mission_id=row.id, revision=1, actor=actor, status=row.status))
            if membership_schema_available(db) and assignee in MACHINE_UNITS:
                manager = db.execute(select(members).where(
                    members.c.organization_id == ORG_ID,
                    members.c.unit_id == MACHINE_UNITS[assignee],
                    members.c.kind == "manager", members.c.active.is_(True))).mappings().one_or_none()
                if manager is None:
                    raise HTTPException(503, "Active manager identity is not bound")
                db.execute(mission_access.insert().values(mission_id=row.id, member_id=manager["id"]))
            if plan:
                db.add(FilingBrief(mission_id=row.id, details=plan))
            if request_key:
                db.add(MissionContract(mission_id=row.id, actor=actor, request_key=request_key,
                                       fingerprint=fingerprint, details=contract))
            return {**mission_view(row), "filing": plan, "contract": contract if request_key else None}
    except IntegrityError:
        with session_scope() as db:
            previous = existing(db)
            if previous:
                return previous
        raise


@router.post("/missions/{mission_id}/file-request", status_code=201)
def request_marketing_files(mission_id: str, payload: MarketingFileRequest, role: Role = Depends(principal)):
    if role != Role.MARKETING_MANAGER:
        raise HTTPException(403)
    return open_marketing_file_request(mission_id, payload, role)


def open_marketing_file_request(mission_id, payload, role):
    with session_scope() as db:
        parent = visible_mission(db, mission_id, role)
        if parent.assignee != Role.MARKETING_MANAGER:
            raise HTTPException(404)
        parent_contract = db.get(MissionContract, mission_id)
        if role == Role.MARKETING_MANAGER and parent_contract and parent_contract.details.get("daily_day"):
            raise HTTPException(403, "CEO coordinates filing for this daily run")
        if parent.status not in {"queued", "running", "changes_requested"}:
            raise HTTPException(409, "Marketing mission is closed")
        analysis = db.get(MarketingAnalysis, mission_id)
        if payload.signal_id and (not analysis or not any(
            item["id"] == payload.signal_id for item in analysis.snapshot["signals"]
        )):
            raise HTTPException(422, "Choose a signal from the parent mission analysis")
    if payload.deadline <= datetime.now(timezone.utc):
        raise HTTPException(422, "Deadline must be in the future")
    return open_mission(role, payload.request_key, Role.FILING_MANAGER, "Marketing file request",
                        "Find eligible published listings for the campaign.",
                        {"parent_id": mission_id, "area": payload.area, "max_budget": payload.max_budget,
                         "deadline": payload.deadline.isoformat(), "priority": "normal",
                         "acceptance_criteria": "Verify publication, area, budget and all filing evidence before approval.",
                         **({"signal_id": payload.signal_id} if payload.signal_id else {})})


def linked_filing(entry):
    return bool(entry and entry.actor in {Role.CEO, Role.MARKETING_MANAGER}
                and entry.details.get("parent_id"))


@router.get("/missions")
def list_missions(role: Role = Depends(principal), after: str = ""):
    query = select(Mission).where(Mission.organization_id == ORG_ID, Mission.id > after)
    if role != Role.CEO:
        query = query.where(Mission.assignee == role)
    with session_scope() as db:
        rows = db.scalars(legacy_missions(db, query).order_by(Mission.id).limit(51)).all()
        plans = {p.mission_id: p.details for p in db.scalars(
            select(FilingBrief).where(FilingBrief.mission_id.in_([row.id for row in rows[:50]])))}
        contracts = {p.mission_id: p.details for p in db.scalars(
            select(MissionContract).where(MissionContract.mission_id.in_([row.id for row in rows[:50]])))}
        return {"items": [{**mission_view(row), "filing": plans.get(row.id),
                           "contract": contracts.get(row.id)} for row in rows[:50]],
                "next": rows[49].id if len(rows) > 50 else None}


def ceo_all_missions(after: str = ""):
    """CEO Gateway view including machine/member-scoped missions."""
    with session_scope() as db:
        rows = db.scalars(select(Mission).where(Mission.organization_id == ORG_ID, Mission.id > after)
                          .order_by(Mission.id).limit(51)).all()
        plans = {p.mission_id: p.details for p in db.scalars(
            select(FilingBrief).where(FilingBrief.mission_id.in_([row.id for row in rows[:50]])))}
        contracts = {p.mission_id: p.details for p in db.scalars(
            select(MissionContract).where(MissionContract.mission_id.in_([row.id for row in rows[:50]])))}
        return {"items": [{**mission_view(row), "filing": plans.get(row.id),
                           "contract": contracts.get(row.id)} for row in rows[:50]],
                "next": rows[49].id if len(rows) > 50 else None}


@router.get("/missions/{mission_id}")
def read_mission(mission_id: str, role: Role = Depends(principal)):
    with session_scope() as db:
        if member_scoped(db, mission_id):
            raise HTTPException(404)
        contract = db.get(MissionContract, mission_id)
        if role == Role.MARKETING_MANAGER and linked_filing(contract):
            visible_mission(db, contract.details["parent_id"], role)
            row = db.get(Mission, mission_id)
        else:
            row = visible_mission(db, mission_id, role)
        events = db.scalars(select(MissionEvent).where(MissionEvent.mission_id == row.id)
                            .order_by(MissionEvent.revision))
        plan = db.get(FilingBrief, row.id)
        structured = bool(plan or (contract and contract.details.get("signal_id"))
                          or db.get(MarketingAnalysis, row.id))

        def report_view(event):
            if not structured or event.status != "completed":
                return event.report
            report = json.loads(event.report)
            if role == Role.MARKETING_MANAGER and report.get("type") == "marketing_file_approval":
                return {**report, "approved": [{"listing": item["listing"]} for item in report["approved"]]}
            return report

        return {**mission_view(row), "filing": plan.details if plan else None,
                "contract": contract.details if contract else None, "history": [
            {"revision": event.revision, "status": event.status, "actor": event.actor,
             "report": report_view(event),
             "created_at": event.created_at}
            for event in events
        ]}


@router.post("/missions/{mission_id}/progress")
def record_progress(mission_id: str, payload: Progress, role: Role = Depends(principal)):
    if role == Role.CEO:
        raise HTTPException(403)
    with session_scope() as db:
        row = visible_mission(db, mission_id, role)
        plan = db.get(FilingBrief, row.id)
        contract = db.get(MissionContract, row.id)
        if payload.status == "completed" and (db.get(MarketingAnalysis, row.id)
                or contract and contract.details.get("signal_id")):
            raise HTTPException(422, "Submit a structured marketing workflow report")
        if plan and payload.status == "completed":
            raise HTTPException(422, "Submit a structured filing report")
        allowed = {"queued": {"running"}, "changes_requested": {"running"},
                   "running": {"completed", "failed"}}
        if (payload.status not in allowed.get(row.status, set()) or row.revision != payload.revision):
            raise HTTPException(409, "Stale revision or invalid transition")
        if payload.status != "running" and not payload.report:
            raise HTTPException(422, "A terminal report is required")
        transition(db, row, payload.revision, role, payload.status, payload.report)
        return mission_view(row)


def transition(db, row, revision, role, status, report):
    changed = db.execute(update(Mission).where(Mission.id == row.id, Mission.revision == revision)
                         .values(status=status, revision=revision + 1))
    if changed.rowcount != 1:
        raise HTTPException(409, "Stale revision")
    db.add(MissionEvent(mission_id=row.id, revision=revision + 1, actor=role,
                        status=status, report=report))


def filing_plan(db, mission_id, role, *, allow_member_scoped=False):
    row = visible_mission(db, mission_id, role, allow_member_scoped=allow_member_scoped)
    plan = db.get(FilingBrief, row.id)
    if plan is None:
        raise HTTPException(404, "Filing plan not found")
    return row, plan.details


@router.get("/missions/{mission_id}/properties")
def mission_properties(mission_id: str, code: str | None = None, images: bool = False,
                       role: Role = Depends(principal)):
    if role != Role.FILING_MANAGER:
        raise HTTPException(403)
    with session_scope() as db:
        _, plan = filing_plan(db, mission_id, role)
        codes = plan["codes"] if code is None else [_normalize_code(code)]
        if not set(codes) <= set(plan["codes"]):
            raise HTTPException(404)
    return {"items": [lookup_filing_property(item, include_images=images) for item in codes]}


@router.get("/missions/{mission_id}/file-candidates")
def marketing_file_candidates(mission_id: str, role: Role = Depends(principal)):
    if role != Role.FILING_MANAGER:
        raise HTTPException(403)
    with session_scope() as db:
        visible_mission(db, mission_id, role)
        entry = db.get(MissionContract, mission_id)
        if not linked_filing(entry):
            raise HTTPException(404)
        details = entry.details
    from core.area_source import area_options_for_bot
    from core.property_selection import select_filters

    regions = area_options_for_bot("tenant_001")
    if regions.get("error") or regions.get("stale"):
        raise HTTPException(503, "Current area directory unavailable")
    ids = [item["id"] for item in regions["areas"] if item.get("name") == details["area"]]
    if len(ids) != 1:
        raise HTTPException(422, "Area must identify exactly one source region")
    selection = select_filters("tenant_001", {"trade": "خرید", "area_ids": ids,
                                             "price_max": details["max_budget"]}, page_size=12)
    if selection.freshness == "unavailable":
        raise HTTPException(502, "Property source unavailable")
    return {"mission_id": mission_id, "items": [
        {"code": row.code, "area": row.area_name, "price": row.price}
        for row in selection.properties if row.area_name == details["area"]
        and type(row.price) in {int, float} and 0 < row.price <= details["max_budget"]
    ], "has_more": selection.has_more}


class FilingReport(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    revision: int = Field(ge=1)
    evidence: dict[str, dict[str, Evidence]] = Field(max_length=MAX_FILING_CODES)
    gaps: str = Field(min_length=1, max_length=2000)
    advice: str = Field(min_length=1, max_length=2000)


class DelegationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    member_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    request_key: str = Field(pattern=r"^[A-Za-z0-9_-]{12,80}$")
    title: str = Field(min_length=1, max_length=160)
    brief: str = Field(min_length=1, max_length=4000)


MACHINE_UNITS = {
    Role.FILING_MANAGER: "filing",
    Role.CUSTOMER_RELATIONS_MANAGER: "customer-relations",
    Role.MARKETING_MANAGER: "marketing-content",
    Role.SALES_MANAGER: "sales-crm",
    Role.MARKET_RESEARCH_MANAGER: "market-valuation",
    Role.MONITORING_MANAGER: "monitoring-reporting",
}
MACHINE_ASSIGNEES = {role: {role.value, unit} for role, unit in MACHINE_UNITS.items()}


def machine_manager(db, role):
    """Resolve a configured machine role to the one active manager in its unit.

    The bearer token is supplied by the existing organization credential boundary;
    this resolution preserves member-level access without a browser session.
    """
    unit_id = MACHINE_UNITS.get(role)
    if unit_id is None:
        raise HTTPException(403, "A manager bearer identity is required")
    row = db.execute(select(members).where(
        members.c.organization_id == ORG_ID, members.c.unit_id == unit_id,
        members.c.kind == "manager", members.c.active.is_(True))).mappings().one_or_none()
    if row is None:
        raise HTTPException(503, "Active manager identity is not bound")
    return row


def machine_audit(db, manager, action, target, **detail):
    db.add(AdminAudit(owner_id=manager["account_id"], action="organization.machine_" + action,
                      target=target, detail=json.dumps(detail, sort_keys=True)))


def machine_visible(db, mission_id, role):
    manager = machine_manager(db, role)
    row = db.execute(select(Mission).join(mission_access, mission_access.c.mission_id == Mission.id)
                     .where(Mission.id == mission_id, Mission.organization_id == ORG_ID,
                            Mission.assignee.in_(MACHINE_ASSIGNEES[role]),
                            mission_access.c.member_id == manager["id"])).scalar_one_or_none()
    if row is None:
        child_contract = MissionContract.__table__.alias("child_contract")
        parent_access = mission_access.alias("parent_access")
        row = db.execute(select(Mission).join(child_contract, child_contract.c.mission_id == Mission.id)
                         .join(parent_access, parent_access.c.mission_id ==
                               child_contract.c.details["parent_id"].as_string())
                         .where(Mission.id == mission_id, Mission.organization_id == ORG_ID,
                                Mission.assignee.in_(MACHINE_ASSIGNEES[role]),
                                parent_access.c.member_id == manager["id"])).scalar_one_or_none()
    if row is None:
        raise HTTPException(404)
    return row, manager


@router.get("/manager/missions")
def machine_missions(role: Role = Depends(principal)):
    with session_scope() as db:
        manager = machine_manager(db, role)
        rows = db.scalars(select(Mission).join(mission_access, mission_access.c.mission_id == Mission.id)
                          .where(Mission.organization_id == ORG_ID,
                                 Mission.assignee.in_(MACHINE_ASSIGNEES[role]),
                                 mission_access.c.member_id == manager["id"])
                          .order_by(Mission.id).limit(100)).all()
        contracts = {item.mission_id: item.details for item in db.scalars(
            select(MissionContract).where(MissionContract.mission_id.in_([item.id for item in rows])))}
        machine_audit(db, manager, "list", "manager-missions", role=role.value, count=len(rows))
        return {"role": role, "manager_member_id": manager["id"],
                "items": [{**mission_view(item), "contract": contracts.get(item.id)} for item in rows]}


@router.get("/manager/missions/{mission_id}")
def machine_mission(mission_id: str, role: Role = Depends(principal)):
    with session_scope() as db:
        row, manager = machine_visible(db, mission_id, role)
        events = db.scalars(select(MissionEvent).where(MissionEvent.mission_id == row.id)
                            .order_by(MissionEvent.revision)).all()
        machine_audit(db, manager, "read", mission_id, role=role.value)
        return {**mission_view(row), "manager_member_id": manager["id"], "history": [
            {"revision": event.revision, "status": event.status, "actor": event.actor,
             "report": event.report, "created_at": event.created_at} for event in events]}


def ceo_member_mission(mission_id: str):
    """Read a member-scoped mission for the CEO Gateway only."""
    with session_scope() as db:
        row = visible_mission(db, mission_id, Role.CEO, allow_member_scoped=True)
        events = db.scalars(select(MissionEvent).where(MissionEvent.mission_id == row.id)
                            .order_by(MissionEvent.revision)).all()
        return {**mission_view(row), "history": [
            {"revision": event.revision, "status": event.status, "actor": event.actor,
             "report": event.report, "created_at": event.created_at} for event in events]}


@router.post("/manager/missions/{mission_id}/progress")
def machine_progress(mission_id: str, payload: Progress, role: Role = Depends(principal)):
    if role == Role.MONITORING_MANAGER:
        raise HTTPException(403, "Monitoring is read-only")
    with session_scope() as db:
        row, manager = machine_visible(db, mission_id, role)
        if row.revision != payload.revision:
            raise HTTPException(409, "Stale revision")
        plan = db.get(FilingBrief, row.id)
        if plan and payload.status == "completed":
            raise HTTPException(422, "Submit a filing report with evidence")
        allowed = {"queued": {"running"}, "changes_requested": {"running"},
                   "running": {"completed", "failed"}}
        if payload.status not in allowed.get(row.status, set()):
            raise HTTPException(409, "Invalid transition")
        if payload.status != "running" and not payload.report:
            raise HTTPException(422, "A terminal report is required")
        transition(db, row, payload.revision, manager["id"], payload.status, payload.report)
        machine_audit(db, manager, "progress", mission_id, role=role.value, status=payload.status)
        return mission_view(row)


@router.post("/manager/missions/{mission_id}/delegate", status_code=201)
def delegate_to_specialist(mission_id: str, payload: DelegationRequest,
                           role: Role = Depends(principal)):
    if role == Role.MONITORING_MANAGER:
        raise HTTPException(403, "Monitoring is read-only")
    with session_scope() as db:
        parent, manager = machine_visible(db, mission_id, role)
        target = db.execute(select(members).where(
            members.c.id == payload.member_id, members.c.organization_id == ORG_ID,
            members.c.manager_id == manager["id"], members.c.kind == "specialist",
            members.c.active.is_(True))).mappings().one_or_none()
        if target is None:
            raise HTTPException(403, "Specialist is not a direct active report")
        fingerprint = hashlib.sha256(json.dumps(
            [mission_id, payload.member_id, payload.title, payload.brief], sort_keys=True).encode()).hexdigest()
        existing = db.scalar(select(MissionContract).where(
            MissionContract.actor == manager["id"], MissionContract.request_key == payload.request_key))
        if existing:
            if existing.fingerprint != fingerprint:
                raise HTTPException(409, "Request key already used for different input")
            return {**mission_view(db.get(Mission, existing.mission_id)), "replayed": True}
        child = Mission(organization_id=ORG_ID, assignee=parent.assignee,
                        title=payload.title, brief=payload.brief)
        db.add(child)
        db.flush()
        db.execute(mission_access.insert().values(mission_id=child.id, member_id=target["id"]))
        db.add(MissionContract(mission_id=child.id, actor=manager["id"],
                               request_key=payload.request_key, fingerprint=fingerprint,
                               details={"parent_id": parent.id, "delegated_to": target["id"],
                                        "source": "manager_delegation"}))
        db.add(MissionEvent(mission_id=child.id, revision=1, actor=manager["id"], status="queued"))
        machine_audit(db, manager, "delegate", child.id, parent_id=parent.id,
                      delegated_to=target["id"], role=role.value)
        return {**mission_view(child), "delegated_to": target["id"], "parent_id": parent.id}


@router.post("/manager/missions/{mission_id}/filing-report")
def machine_filing_report(mission_id: str, payload: FilingReport, role: Role = Depends(principal)):
    if role != Role.FILING_MANAGER:
        raise HTTPException(403)
    with session_scope() as db:
        _, manager = machine_visible(db, mission_id, role)
    report = file_report(mission_id, payload, role, lookup_filing_property,
                         allow_member_scoped=True, actor=manager["id"])
    with session_scope() as db:
        machine_audit(db, manager, "filing_report", mission_id, role=role.value,
                      source="Advisor24 property adapter", version=report["version"])
    return report


@router.get("/manager/missions/{mission_id}/properties")
def machine_filing_properties(mission_id: str, code: str | None = None,
                               images: bool = False, role: Role = Depends(principal)):
    if role != Role.FILING_MANAGER:
        raise HTTPException(403)
    with session_scope() as db:
        machine_visible(db, mission_id, role)
        plan = db.get(FilingBrief, mission_id)
        if plan is None:
            raise HTTPException(404, "Filing plan not found")
        codes = plan.details["codes"] if code is None else [_normalize_code(code)]
        if not set(codes) <= set(plan.details["codes"]):
            raise HTTPException(404)
        machine_audit(db, machine_manager(db, role), "property_read", mission_id,
                      role=role.value, count=len(codes), source="Advisor24 property adapter")
    return {"mission_id": mission_id, "source": "Advisor24 property adapter",
            "items": [lookup_filing_property(item, include_images=images) for item in codes]}


@router.put("/missions/{mission_id}/marketing-analysis")
def store_marketing_analysis(mission_id: str, payload: MarketingSnapshot, role: Role = Depends(principal)):
    if role != Role.MARKETING_MANAGER:
        raise HTTPException(403)
    try:
        snapshot = analyze(payload)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    with session_scope() as db:
        row = visible_mission(db, mission_id, role)
        existing = db.get(MarketingAnalysis, mission_id)
        if existing:
            if existing.snapshot != snapshot:
                raise HTTPException(409, "Analysis is immutable; create another campaign mission")
            return existing.snapshot
        if row.status not in {"queued", "running"} or db.scalar(select(MissionEvent.id).where(
                MissionEvent.mission_id == row.id, MissionEvent.status == "completed").limit(1)):
            raise HTTPException(409, "Mission is not open")
        db.add(MarketingAnalysis(mission_id=mission_id, snapshot=snapshot))
    return snapshot


class MarketingApproval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1)
    codes: dict[str, dict[str, Evidence]] = Field(min_length=1, max_length=5)


def validate_approved_listing(code, contract):
    listing = lookup_filing_property(code, include_images=True)
    specs = listing["specifications"]
    if listing["status"] == "source_unavailable":
        raise HTTPException(502, "Property source unavailable")
    if (listing["code"] != code or specs.get("is_published") is not True or specs.get("area") != contract["area"]
            or specs.get("trade_type") != "فروش"
            or type(specs.get("price")) not in {float, int} or not 0 < specs["price"] <= contract["max_budget"]):
        raise HTTPException(409, "Current listing does not meet the linked filing request")
    return listing


@router.post("/missions/{mission_id}/marketing-file-approval")
def approve_marketing_files(mission_id: str, payload: MarketingApproval, role: Role = Depends(principal)):
    if role != Role.FILING_MANAGER:
        raise HTTPException(403)
    with session_scope() as db:
        row = visible_mission(db, mission_id, role)
        entry = db.get(MissionContract, mission_id)
        if not linked_filing(entry) or not entry.details.get("signal_id"):
            raise HTTPException(404)
        details = entry.details
        if row.status not in {"queued", "running", "changes_requested"} or row.revision != payload.revision:
            raise HTTPException(409, "Stale or closed filing request")
    approved = []
    for code, evidence in payload.codes.items():
        if code != _normalize_code(code) or not evidence.keys() <= CRITERIA.keys():
            raise HTTPException(422, "Invalid property code or evidence")
        decision = evaluate(evidence)
        if decision["decision"] != "ready":
            raise HTTPException(422, "Only filing-ready properties may be approved")
        approved.append({"listing": validate_approved_listing(code, details), "evidence": decision["confirmed"]})
    result = {"type": "marketing_file_approval", "parent_mission_id": details["parent_id"], "approved": approved}
    with session_scope() as db:
        row = visible_mission(db, mission_id, role)
        transition(db, row, payload.revision, role, "completed", json.dumps(result, ensure_ascii=False))
    return result


class MarketingPlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1)
    filing_mission_id: str = Field(pattern=r"^[0-9a-f]{32}$")


@router.post("/missions/{mission_id}/marketing-plan")
def complete_marketing_plan(mission_id: str, payload: MarketingPlanRequest, role: Role = Depends(principal)):
    if role != Role.MARKETING_MANAGER:
        raise HTTPException(403)
    with session_scope() as db:
        row = visible_mission(db, mission_id, role)
        if member_scoped(db, payload.filing_mission_id):
            raise HTTPException(404)
        analysis = db.get(MarketingAnalysis, mission_id)
        child = db.get(Mission, payload.filing_mission_id)
        contract = db.get(MissionContract, payload.filing_mission_id)
        if row.status not in {"queued", "running", "changes_requested"} or row.revision != payload.revision:
            raise HTTPException(409, "Stale or closed marketing mission")
        if (not analysis or not child or child.status not in {"completed", "accepted"} or not contract
                or not linked_filing(contract) or contract.details.get("parent_id") != mission_id):
            raise HTTPException(404, "Linked approved filing request not available")
        event = db.scalar(select(MissionEvent).where(MissionEvent.mission_id == child.id,
            MissionEvent.status == "completed", MissionEvent.actor == Role.FILING_MANAGER)
            .order_by(MissionEvent.revision.desc()).limit(1))
        if not event or not contract.details.get("signal_id"):
            raise HTTPException(409, "Structured filing approval required")
        approved = json.loads(event.report)
        if approved.get("type") != "marketing_file_approval":
            raise HTTPException(409, "Structured filing approval required")
        details, snapshot = contract.details, analysis.snapshot
        approval_revision = child.revision
        filing_report_revision = event.revision
    proposals = []
    for item in approved["approved"]:
        previous = item["listing"]
        listing = validate_approved_listing(previous["code"], details)
        if listing["specifications"] != previous["specifications"] or listing["source"] != previous["source"]:
            raise HTTPException(409, "Listing changed; obtain fresh filing approval")
        proposals.append(content_proposal(listing))
    plan = {"type": "marketing_plan", "mission_id": mission_id, "filing_mission_id": payload.filing_mission_id,
            "filing_report_revision": filing_report_revision,
            "signal": next(item for item in snapshot["signals"] if item["id"] == details["signal_id"]),
            "source": snapshot["source_reference"], "window": [snapshot["start"], snapshot["end"]],
            "filing_brief": {"area": details["area"], "max_budget": details["max_budget"]},
            "proposals": proposals, "published": False}
    with session_scope() as db:
        row = visible_mission(db, mission_id, role)
        if member_scoped(db, payload.filing_mission_id):
            raise HTTPException(404)
        child = db.get(Mission, payload.filing_mission_id)
        if not child or child.revision != approval_revision:
            raise HTTPException(409, "Filing approval changed")
        transition(db, row, payload.revision, role, "completed", json.dumps(plan, ensure_ascii=False))
    return plan


@router.post("/missions/{mission_id}/filing-report")
def submit_filing_report(mission_id: str, payload: FilingReport, role: Role = Depends(principal)):
    return file_report(mission_id, payload, role, lookup_filing_property)


def file_report(mission_id, payload, role, lookup, *, allow_member_scoped=False, actor=None):
    if role != Role.FILING_MANAGER:
        raise HTTPException(403)
    with session_scope() as db:
        row, plan = filing_plan(db, mission_id, role, allow_member_scoped=allow_member_scoped)
        if row.status != "running" or row.revision != payload.revision:
            raise HTTPException(409, "Stale revision or invalid transition")
        if set(payload.evidence) != set(plan["codes"]) or any(
                not checks.keys() <= CRITERIA.keys() for checks in payload.evidence.values()):
            raise HTTPException(422, "Evidence must cover exactly the mission codes and known criteria")
    counts = dict.fromkeys(("ready", "needs_review", "do_not_recommend"), 0)
    items = []
    for code in plan["codes"]:
        observation = lookup(code)
        decision = evaluate(payload.evidence[code])
        if decision["decision"] == "ready" and not observation["specifications"].get("is_published"):
            decision.update(decision="needs_review", reason="No current published listing was verified.",
                            recommended_action="Verify the listing at the source.")
        counts[decision["decision"]] += 1
        items.append({**observation, **decision})
    with session_scope() as db:
        row = visible_mission(db, mission_id, role, allow_member_scoped=allow_member_scoped)
        version = len(db.scalars(select(MissionEvent.id).where(
            MissionEvent.mission_id == mission_id, MissionEvent.status == "completed")).all()) + 1
        report = {"mission_id": mission_id, "version": version, "items": items,
                  "counts": counts, "gaps": payload.gaps, "advice": payload.advice}
        transition(db, row, payload.revision, actor or role, "completed", json.dumps(report, ensure_ascii=False))
    return report


class FilingReview(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    revision: int = Field(ge=1)
    decision: Literal["accepted", "changes_requested"]
    feedback: str = Field(min_length=1, max_length=3000)
    quality: int | None = Field(default=None, ge=1, le=5, strict=True)
    criteria_met: bool | None = Field(default=None, strict=True)


@router.post("/missions/{mission_id}/review")
def review_filing_report(mission_id: str, payload: FilingReview, role: Role = Depends(principal)):
    if role != Role.CEO:
        raise HTTPException(403)
    with session_scope() as db:
        row = visible_mission(db, mission_id, role)
        if row.status != "completed" or row.revision != payload.revision:
            raise HTTPException(409, "Stale revision or invalid transition")
        if (payload.quality is None) != (payload.criteria_met is None):
            raise HTTPException(422, "Provide both assessment fields or neither")
        if payload.criteria_met is False and payload.decision == "accepted":
            raise HTTPException(422, "Return a report that did not meet its acceptance criteria")
        transition(db, row, payload.revision, role, payload.decision, payload.feedback)
        if payload.quality is not None:
            db.add(MissionAssessment(mission_id=row.id, revision=payload.revision + 1,
                                     quality=payload.quality, criteria_met=payload.criteria_met))
        return mission_view(row)


@router.get("/properties/{code}")
def read_property(code: str, role: Role = Depends(principal)):
    if role != Role.FILING_MANAGER:
        raise HTTPException(403)
    status, result = _lookup_property(_normalize_code(code))
    if status != "found":
        raise HTTPException(502 if status == "unavailable" else 404)
    # Keep images and free-form/link fields outside this narrower contract.
    fields = ("code", "is_rental", "space", "price", "deposit", "rent", "rooms", "floor", "year")
    return {"data": {key: result[key] for key in fields if key in result}}
