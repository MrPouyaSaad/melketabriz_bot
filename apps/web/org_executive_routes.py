"""CEO coordination and the authenticated human-Owner decision surface."""
import json
from datetime import date, datetime, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError

from apps.web import org_core_routes as missions
from core.db import session_scope
from core.models import Owner, utcnow
from core.org_core import ExecutiveDecision, MarketingAnalysis, Mission, MissionAssessment, MissionContract, MissionEvent, ORG_ID, Organization, Role
from core.org_hierarchy import legacy_missions


router = APIRouter(prefix="/api/internal/org/v1/executive", include_in_schema=False)
SPECIALISTS = (Role.FILING_MANAGER, Role.MARKETING_MANAGER, Role.CUSTOMER_RELATIONS_MANAGER)


def ceo(role: Role = Depends(missions.principal)):
    if role != Role.CEO:
        raise HTTPException(403)
    return role


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Daily(Input):
    day: date
    deadline: AwareDatetime
    priority: Literal["low", "normal", "high", "urgent"] = "normal"


class FilingHandoff(Input):
    signal_id: str = Field(min_length=1, max_length=60)
    area: str = Field(min_length=1, max_length=100)
    max_budget: int = Field(gt=0, le=10**18, strict=True)


class Proposal(Input):
    request_key: str = Field(pattern=r"^[A-Za-z0-9_-]{12,80}$")
    topic: Literal["publication", "listing_change", "visit_assignment", "customer_contact", "internal_review"]
    justification: str = Field(min_length=1, max_length=1000)
    review_by: Literal[Role.FILING_MANAGER, Role.MARKETING_MANAGER, Role.CUSTOMER_RELATIONS_MANAGER]
    deadline: AwareDatetime


class OwnerDecision(Input):
    approved: bool = Field(strict=True)


def get_run(db, run_id):
    row = missions.visible_mission(db, run_id, Role.CEO)
    contract = db.get(MissionContract, run_id)
    if row.assignee != Role.MARKETING_MANAGER or not contract or contract.actor != Role.CEO or not contract.details.get("daily_day"):
        raise HTTPException(404, "Daily coordination run not found")
    return row, contract.details


def future(deadline):
    if deadline <= datetime.now(timezone.utc):
        raise HTTPException(422, "Deadline must be in the future")


@router.post("/daily")
def start_daily(payload: Daily, _role: Role = Depends(ceo)):
    future(payload.deadline)
    return open_daily_cycle(payload)


def open_daily_cycle(payload):
    day = payload.day.isoformat()
    schedule = {"priority": payload.priority, "deadline": payload.deadline.isoformat()}
    marketing = missions.open_mission(Role.CEO, f"daily-{day}-marketing", Role.MARKETING_MANAGER,
        "Daily marketing", "Analyze authorized Metricool data and prepare only advertising drafts.",
        {**schedule, "daily_day": day, "acceptance_criteria": "Evidence, linked filing approval and factual drafts."})
    relations = missions.open_mission(Role.CEO, f"daily-{day}-relations", Role.CUSTOMER_RELATIONS_MANAGER,
        "Daily customer relations", "Summarize authorized central cases and pending visit references.",
        {**schedule, "run_id": marketing["id"], "acceptance_criteria": "No contacts or transcripts; unresolved visits identified."})
    return {"run_id": marketing["id"], "day": day, "marketing_mission_id": marketing["id"],
            "relations_mission_id": relations["id"]}


@router.post("/daily/{run_id}/filing")
def handoff_filing(run_id: str, payload: FilingHandoff, _role: Role = Depends(ceo)):
    with session_scope() as db:
        _, run = get_run(db, run_id)
        analysis = db.get(MarketingAnalysis, run_id)
        if not analysis or not any(item["id"] == payload.signal_id for item in analysis.snapshot["signals"]):
            raise HTTPException(409, "No such evidence-backed signal from Marketing")
    filing = missions.open_marketing_file_request(run_id, missions.MarketingFileRequest(
        request_key=f"daily-filing-{run_id}", deadline=run["deadline"], **payload.model_dump()), Role.CEO)
    return {"run_id": run_id, "filing_mission_id": filing["id"], "signal_id": payload.signal_id}


def decision_view(row):
    return {"id": row.id, "run_id": row.run_id, **row.proposal, "approved": row.approved,
            "owner_id": row.owner_id, "created_at": row.created_at, "decided_at": row.decided_at}


@router.post("/daily/{run_id}/decisions", status_code=201)
def propose(run_id: str, payload: Proposal, _role: Role = Depends(ceo)):
    future(payload.deadline)
    body = payload.model_dump(mode="json", exclude={"request_key"})
    try:
        with session_scope() as db:
            get_run(db, run_id)
            row = db.scalar(select(ExecutiveDecision).where(
                ExecutiveDecision.run_id == run_id, ExecutiveDecision.request_key == payload.request_key))
            if row is None:
                row = ExecutiveDecision(run_id=run_id, request_key=payload.request_key, proposal=body)
                db.add(row)
                db.flush()
            if row.proposal != body:
                raise HTTPException(409, "Decision key already used")
            return decision_view(row)
    except IntegrityError:
        with session_scope() as db:
            row = db.scalar(select(ExecutiveDecision).where(
                ExecutiveDecision.run_id == run_id, ExecutiveDecision.request_key == payload.request_key))
            if row is not None and row.proposal == body:
                return decision_view(row)
        raise HTTPException(409, "Decision key already used") from None


@router.post("/decisions/{decision_id}/delegate-review")
def delegate(decision_id: str, _role: Role = Depends(ceo)):
    with session_scope() as db:
        decision = db.get(ExecutiveDecision, decision_id)
        if not decision:
            raise HTTPException(404)
        org = db.get(Organization, ORG_ID)
        if decision.approved is not True or not org or org.owner_id != decision.owner_id:
            raise HTTPException(403, "Current organization's Owner approval required")
        data, run_id = decision.proposal, decision.run_id
    future(datetime.fromisoformat(data["deadline"]))
    return missions.open_mission(Role.CEO, f"owner-review-{decision_id}", data["review_by"],
        "Owner-approved internal review", "Prepare a recommendation only; do not execute any external action.",
        {"run_id": run_id, "decision_id": decision_id, "priority": "normal", "deadline": data["deadline"],
         "acceptance_criteria": "Document evidence, risks and a recommendation. No execution."})


def metrics(rows, now):
    result = {}
    for role in SPECIALISTS:
        owned = [item for item in rows if item["assignee"] == role]
        assessments = [item["assessment"] for item in owned if item["assessment"] is not None]
        result[role] = {
            "received": len(owned),
            "completed": sum(item["status"] in {"completed", "accepted"} for item in owned),
            "returned": sum(item["returns"] > 0 for item in owned),
            "overdue": sum(item["deadline"] is not None and item["status"] not in {"completed", "accepted"}
                           and datetime.fromisoformat(item["deadline"]) < now for item in owned),
            "quality_average": round(sum(item["quality"] for item in assessments) / len(assessments), 2)
            if assessments else None,
            "criteria_met_count": sum(item["criteria_met"] for item in assessments),
            "criteria_met_rate": round(sum(item["criteria_met"] for item in assessments) / len(assessments), 3)
            if assessments else None,
            "assessed": len(assessments),
        }
    return result


def daily_report(run_id):
    from apps.web.central_customer_routes import service
    from ai_chat.core.ai_chat_crm import CRMError

    with session_scope() as db:
        _, details = get_run(db, run_id)
        entries = db.execute(legacy_missions(db, select(Mission, MissionContract).join(MissionContract))
                             .where(Mission.organization_id == ORG_ID, or_(
                                 Mission.id == run_id, MissionContract.details["parent_id"].as_string() == run_id,
                                 MissionContract.details["run_id"].as_string() == run_id))
                             .order_by(Mission.id)).all()
        group = [(row, contract.details) for row, contract in entries]
        ids = [row.id for row, _ in group]
        events = {}
        for event in db.scalars(select(MissionEvent).where(MissionEvent.mission_id.in_(ids))
                                .order_by(MissionEvent.revision)):
            events.setdefault(event.mission_id, []).append(event)
        scores = {(score.mission_id, score.revision): score for score in db.scalars(
            select(MissionAssessment).where(MissionAssessment.mission_id.in_(ids)))}
        rows = []
        for row, contract in group:
            history = events.get(row.id, [])
            report = next((event for event in reversed(history) if event.status == "completed"), None)
            assessment = scores.get((row.id, report.revision + 1)) if report else None
            rows.append({**missions.mission_view(row), "deadline": contract.get("deadline"),
                         "priority": contract.get("priority"),
                         "corrects_mission_id": contract.get("corrects_mission_id"),
                         "acceptance_criteria": contract.get("acceptance_criteria"),
                         "report_revision": report.revision if report else None,
                         "returns": sum(event.status == "changes_requested" for event in history),
                         "assessment": {"quality": assessment.quality, "criteria_met": assessment.criteria_met}
                         if assessment else None})
        analysis = db.get(MarketingAnalysis, run_id)
        signals = analysis.snapshot["signals"] if analysis else None
        performance = {key: analysis.snapshot[key] for key in (
            "source", "source_reference", "start", "end", "formats", "topics", "campaigns",
        ) if key in analysis.snapshot} if analysis else None
        filing_approvals = []
        for row, contract in group:
            if row.assignee != Role.FILING_MANAGER or row.status not in {"completed", "accepted"} or not contract.get("signal_id"):
                continue
            report_event = next((event for event in reversed(events.get(row.id, [])) if event.status == "completed"), None)
            if report_event:
                approval = json.loads(report_event.report)
                if approval.get("type") == "marketing_file_approval":
                    filing_approvals.append({"mission_id": row.id, "revision": report_event.revision,
                        "codes": [entry["listing"]["code"] for entry in approval["approved"]]})
        marketing = next((event for event in reversed(events.get(run_id, [])) if event.status == "completed"), None)
        marketing_output = json.loads(marketing.report) if marketing and analysis else None
        decisions = [decision_view(row) for row in db.scalars(select(ExecutiveDecision).where(
            ExecutiveDecision.run_id == run_id).order_by(ExecutiveDecision.created_at))]
    # Missing/unavailable inventory of visits is never represented as a zero count.
    try:
        day = date.fromisoformat(details["daily_day"])
        start = datetime.combine(day, datetime.min.time(), ZoneInfo("Asia/Tehran"))
        visits = [item for item in service().visits()
                  if start.timestamp() <= item["created_at"] < (start + timedelta(days=1)).timestamp()
                  and item["status"] == "pending_assignment"]
        visit_report = [{"id": item["id"], "property_code": item["property_code"], "status": item["status"]}
                        for item in visits]
    except (HTTPException, CRMError):
        visit_report = None
    suggestions, owner_attention = [], []
    if signals is None:
        suggestions.append("Await the marketing analysis.")
    elif not signals:
        suggestions.append("Collect more comparable marketing observations; no supported filing signal.")
    elif not any(item["assignee"] == Role.FILING_MANAGER for item in rows):
        suggestions.append("Choose an evidenced signal and delegate a filing request.")
    if visit_report:
        suggestions.append("Ask the Owner to review pending visit assignments; no auto-assignment.")
        owner_attention.append({"topic": "visit_assignment", "visit_ids": [item["id"] for item in visit_report]})
    if marketing_output:
        approved_file = next((item for item in rows if item["id"] == marketing_output["filing_mission_id"]), None)
        linked = bool(approved_file and approved_file["status"] in {"completed", "accepted"}
                      and approved_file["report_revision"] == marketing_output.get("filing_report_revision"))
        marketing_output["filing_reference_current"] = linked
        if not linked:
            suggestions.append("The draft references filing evidence that is no longer current; return it for review.")
        else:
            owner_attention.append({"topic": "publication", "mission_id": run_id, "draft_only": True})
    return {"run_id": run_id, "day": details["daily_day"], "missions": rows,
            "marketing_signals": signals,
            "marketing_performance": performance, "filing_approvals": filing_approvals,
            "marketing_output": marketing_output,
            "manager_metrics": metrics(rows, datetime.now(timezone.utc)),
            "pending_visits": visit_report, "owner_decisions": decisions, "owner_attention": owner_attention,
            "recommendations": suggestions}


@router.get("/daily/{run_id}")
def read_daily(run_id: str, _role: Role = Depends(ceo)):
    from apps.web.org_autonomy import decisions
    return {**daily_report(run_id), "automation_decisions": decisions(session_scope, run_id)}


@router.get("/schedule")
def read_schedule(_role: Role = Depends(ceo)):
    from core.org_core import ExecutiveCycle
    with session_scope() as db:
        return {"items": [{"key": row.key, "run_id": row.run_id, "status": row.status,
                           "last_error": row.last_error} for row in db.scalars(
            select(ExecutiveCycle).order_by(ExecutiveCycle.key.desc()).limit(50))]}


@router.get("/schedule/{slot_key}")
def scheduled_report(slot_key: str, _role: Role = Depends(ceo)):
    from core.org_core import ExecutiveCycle
    with session_scope() as db:
        row = db.get(ExecutiveCycle, slot_key)
        if row is None:
            raise HTTPException(404)
        return {"key": row.key, "run_id": row.run_id, "status": row.status, "last_error": row.last_error,
                "report": row.report}


@router.get("/daily/{run_id}/automation")
def read_automation(run_id: str, _role: Role = Depends(ceo)):
    from apps.web.org_autonomy import decisions
    with session_scope() as db:
        get_run(db, run_id)
    return {"items": decisions(session_scope, run_id)}


def owner_router(platform):
    owner = APIRouter(prefix="/api/org/executive", include_in_schema=False)

    def require_owner(db, session):
        org = db.get(Organization, ORG_ID)
        account = db.get(Owner, int(session["owner_id"]))
        if not org or not account or org.owner_id != account.id or not account.is_active or account.role not in {"owner", "superadmin"}:
            raise HTTPException(403)
        return account.id

    @owner.get("/daily/{run_id}")
    def read(run_id: str, response: Response, session: dict = Depends(platform.current_session)):
        response.headers["Cache-Control"] = "no-store"
        with session_scope() as db:
            require_owner(db, session)
        from apps.web.org_autonomy import decisions
        return {**daily_report(run_id), "automation_decisions": decisions(session_scope, run_id)}

    @owner.post("/decisions/{decision_id}")
    def decide(decision_id: str, payload: OwnerDecision, request: Request,
               response: Response, session: dict = Depends(platform.current_session)):
        from ai_chat.web.ai_chat_routes import check_origin

        response.headers["Cache-Control"] = "no-store"
        check_origin(request)
        if not platform._csrf_ok(request.headers.get("x-csrf-token", ""),
                                 request.cookies.get(platform.CSRF_COOKIE)):
            raise HTTPException(403)
        with session_scope() as db:
            owner_id = require_owner(db, session)
            row = db.get(ExecutiveDecision, decision_id)
            if row is None:
                raise HTTPException(404)
            if row.approved is not None:
                if row.approved != payload.approved or row.owner_id != owner_id:
                    raise HTTPException(409, "Decision is final")
                return decision_view(row)
            result = db.execute(update(ExecutiveDecision).where(ExecutiveDecision.id == decision_id,
                ExecutiveDecision.approved.is_(None)).values(approved=payload.approved, owner_id=owner_id,
                                                              decided_at=utcnow()))
            if result.rowcount != 1:
                raise HTTPException(409, "Decision already recorded")
            return decision_view(row)

    return owner
