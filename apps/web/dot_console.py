"""Staging-only browser adapter for the existing mission workflow."""
import hashlib
import hmac
import os
import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from apps.web import org_core_routes as missions
from core import security
from core.db import session_scope
from core.models import AdminAudit, Owner
from core.org_core import ORG_ID, Mission, MissionContract, Role
from core.org_hierarchy import legacy_missions, members

ROLES = {"dot_ceo": Role.CEO, "dot_filing": Role.FILING_MANAGER}
COOKIE = "advisor24_dot_session"
PREFIX = "dotbridge-"
FIXTURES = {"990001101": (78, 3_900_000_000), "990001102": (91, 4_500_000_000),
            "990001103": (105, 5_200_000_000)}
TTL = 3600
STAGING_CEO_TTL = 30 * 86400
CLOUD_HOST = "dot-staging.advisor24.ir"


def _session_audit_ref(token):
    # A domain-separated, truncated HMAC is for correlation only, not auth.
    return hmac.new(security.APP_SECRET_KEY.encode(),
                    b"dot-console-audit-v1:" + token.encode(), hashlib.sha256).hexdigest()[:24]


def enabled(request):
    host = request.url.hostname
    loopback = host in {"127.0.0.1", "localhost"}
    cloud = (host == CLOUD_HOST and request.url.scheme == "https"
             and os.getenv("ADVISOR24_DOT_CLOUD_ENABLED") == "1")
    return (
        os.getenv("ADVISOR24_DOT_CONSOLE_ENABLED") == "1"
        and os.getenv("BOT_ENVIRONMENT") == "staging"
        and os.getenv("WEB_HOST") == "127.0.0.1"
        and os.getenv("DATABASE_URL") == "postgresql+psycopg://advisor24_staging@127.0.0.1:55432/advisor24_staging"
        and (loopback or cloud)
        and request.client and request.client.host in {"127.0.0.1", "::1"}
    )


class ConsoleRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def audited(request):
            if not enabled(request):
                raise HTTPException(404)
            status = 500
            try:
                response = await handler(request)
                status = response.status_code
                response.headers["Cache-Control"] = "no-store"
                return response
            except HTTPException as error:
                status = error.status_code
                raise
            except RequestValidationError:
                status = 422
                # Pydantic error details can reflect the supplied password.
                return JSONResponse({"detail": "Invalid console input"}, status_code=status,
                                    headers={"Cache-Control": "no-store"})
            finally:
                def audit():
                    target = request.path_params.get("mission_id") or request.query_params.get("mission_id", "")
                    target = target if re.fullmatch(r"[a-f0-9]{32}", target) else ""
                    audit_ref = getattr(request.state, "dot_session_ref", None)
                    detail = f"{request.method} HTTP {status}"
                    if audit_ref:
                        detail += f" session_ref={audit_ref}"
                    with session_scope() as db:
                        db.add(AdminAudit(owner_id=getattr(request.state, "dot_actor", None),
                                          action="dot_console." + self.name,
                                          target=target, detail=detail))
                await run_in_threadpool(audit)
        return audited


router = APIRouter(prefix="/dot-console", route_class=ConsoleRoute, include_in_schema=False)


def same_origin(request):
    if (request.headers.get("origin") != str(request.base_url).rstrip("/")
            or request.headers.get("x-dot-console") != "1"):
        raise HTTPException(403, "Same-origin console request required")


def identity(request: Request):
    session = security.read_session(request.cookies.get(COOKIE))
    if not session or session["role"] not in ROLES:
        raise HTTPException(401, "Console login required")
    request.state.dot_actor = session["owner_id"]
    return ROLES[session["role"]]


def write_role(request: Request, role: Role = Depends(identity)):
    same_origin(request)
    return role


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=160)
    password: str = Field(min_length=1, max_length=300)


@router.get("")
def page():
    return FileResponse(os.path.join(os.path.dirname(__file__), "templates", "dot_console.html"),
                        headers={"Content-Security-Policy": "default-src 'none'; script-src 'self'; "
                                 "style-src 'self'; connect-src 'self'; frame-ancestors 'none'; form-action 'none'"})


@router.post("/login")
def login(request: Request, payload: Login):
    same_origin(request)
    with session_scope() as db:
        owner = db.scalar(select(Owner).where(Owner.username == payload.username, Owner.is_active.is_(True),
                                              Owner.role.in_((*ROLES, "dot_member"))))
        if not owner or not security.verify_password(payload.password, owner.password_hash):
            raise HTTPException(401, "Invalid console credentials")
        request.state.dot_actor = owner.id
        member = db.execute(select(members.c.unit_id, members.c.kind).where(
            members.c.organization_id == ORG_ID, members.c.account_id == owner.id,
            members.c.active.is_(True))).mappings().one_or_none()
        extended = (owner.username == "staging-dot-ceo" and owner.role == "dot_ceo"
                    and member and member["kind"] == "ceo"
                    and request.url.hostname == CLOUD_HOST and request.url.scheme == "https"
                    and enabled(request))
        ttl = STAGING_CEO_TTL if extended else TTL
        role = owner.role
        token = security.issue_session(owner.id, role, ttl, db=db)
        if extended:
            request.state.dot_session_ref = _session_audit_ref(token)
    security.revoke_session(request.cookies.get(COOKIE))
    response_data = {"role": ROLES.get(role, "ORG_MEMBER")}
    if role == "dot_member" and member and member["kind"] == "manager":
        response_data["unit_id"] = member["unit_id"]
        response_data["operations_path"] = {
            "filing": "/dot-console/filing", "customer-relations": "/dot-console/customer-relations",
            "sales-crm": "/dot-console/sales", "market-valuation": "/dot-console/market-research",
            "marketing-content": "/dot-console/marketing", "monitoring-reporting": "/dot-console/monitoring",
        }.get(member["unit_id"], "/dot-console/organization")
    response = JSONResponse(response_data)
    response.set_cookie(COOKIE, token, max_age=ttl, httponly=True, samesite="strict",
                        secure=request.url.scheme == "https", path="/dot-console")
    return response


@router.post("/logout")
def logout(request: Request):
    same_origin(request)
    session = security.read_session(request.cookies.get(COOKIE))
    if not session or session["role"] not in {*ROLES, "dot_member"}:
        raise HTTPException(401)
    request.state.dot_actor = session["owner_id"]
    security.revoke_session(request.cookies.get(COOKIE))
    response = JSONResponse({"ok": True})
    response.delete_cookie(COOKIE, path="/dot-console", secure=request.url.scheme == "https",
                           httponly=True, samesite="strict")
    return response


def console_mission(mission_id, role):
    with session_scope() as db:
        contract = db.get(MissionContract, mission_id)
        if not contract or not contract.request_key.startswith(PREFIX):
            raise HTTPException(404)
        row = missions.visible_mission(db, mission_id, role)
        if row.assignee != Role.FILING_MANAGER:
            raise HTTPException(404)
    return missions.read_mission(mission_id, role)


@router.get("/missions")
def list_missions(role: Role = Depends(identity)):
    with session_scope() as db:
        query = select(Mission).join(MissionContract, Mission.id == MissionContract.mission_id)
        rows = db.scalars(legacy_missions(db, query)
                          .where(Mission.organization_id == ORG_ID, Mission.assignee == Role.FILING_MANAGER,
                                 MissionContract.request_key.startswith(PREFIX))
                          .order_by(Mission.id).limit(50)).all()
        return {"role": role, "items": [missions.mission_view(row) for row in rows], "codes": list(FIXTURES)}


@router.post("/missions", status_code=201)
def create_mission(payload: missions.CreateMission, role: Role = Depends(write_role)):
    if role != Role.CEO:
        raise HTTPException(403)
    if (not payload.filing or payload.assignee != Role.FILING_MANAGER or not payload.request_key
            or not re.fullmatch(r"dotbridge-[a-f0-9-]{36}", payload.request_key)
            or not set(payload.filing.codes) <= FIXTURES.keys()):
        raise HTTPException(422, "Use only synthetic console filing codes and a console request key")
    return missions.create_filing_or_specialist_mission(payload, role)


@router.get("/missions/{mission_id}")
def detail(mission_id: str, role: Role = Depends(identity)):
    return console_mission(mission_id, role)


def fixture(code):
    area, price = FIXTURES[code]
    return {"code": code, "status": "found", "source": {"id": "staging-synthetic"},
            "queried_at": datetime.now(timezone.utc).isoformat(),
            "specifications": {"area": area, "price": price, "is_published": False}}


@router.get("/missions/{mission_id}/properties")
def properties(mission_id: str, role: Role = Depends(identity)):
    if role != Role.FILING_MANAGER:
        raise HTTPException(403)
    mission = console_mission(mission_id, role)
    return {"items": [fixture(code) for code in mission["filing"]["codes"]]}


@router.post("/missions/{mission_id}/report")
def report(mission_id: str, payload: missions.FilingReport, role: Role = Depends(write_role)):
    if role != Role.FILING_MANAGER:
        raise HTTPException(403)
    mission = console_mission(mission_id, role)
    if payload.revision != mission["revision"]:
        raise HTTPException(409, "Refresh the mission and retry")
    if set(payload.evidence) != set(mission["filing"]["codes"]):
        raise HTTPException(422, "Cover all assigned codes")
    if mission["status"] in {"queued", "changes_requested"}:
        result = missions.record_progress(mission_id, missions.Progress(status="running", revision=payload.revision), role)
        payload = payload.model_copy(update={"revision": result["revision"]})
    return missions.file_report(mission_id, payload, role, fixture)


@router.post("/missions/{mission_id}/review")
def review(mission_id: str, payload: missions.FilingReview, role: Role = Depends(write_role)):
    if role != Role.CEO:
        raise HTTPException(403)
    console_mission(mission_id, role)
    return missions.review_filing_report(mission_id, payload, role)
