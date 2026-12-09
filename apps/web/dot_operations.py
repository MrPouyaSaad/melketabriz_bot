"""Browser-only staging operations using existing member grants and mission events."""
import hashlib
import base64
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import ValidationError
from sqlalchemy import insert, select
from starlette.concurrency import run_in_threadpool
from starlette.convertors import StringConvertor, register_url_convertor
from starlette.templating import Jinja2Templates

from apps.web import dot_console
from apps.web.dot_staging_routes import run as staging_operation
from apps.web.org_core_routes import transition
from apps.web.org_hierarchy_routes import actor, hierarchy_audit
from core.db import session_scope
from core.dot_staging import PROPERTIES, StagingSearch, StagingVisit
from core.models import AdminAudit, Owner, Tenant
from core.org_core import Mission, MissionContract, MissionEvent, Organization, ORG_ID, Role
from core.org_hierarchy import members, mission_access, units


router = APIRouter(prefix="/dot-console", route_class=dot_console.ConsoleRoute, include_in_schema=False)
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
PAGES = {
    "filing": ("filing", "Filing"),
    "customer-relations": ("customer-relations", "Customer Relations"),
    "sales": ("sales-crm", "Sales"),
    "market-research": ("market-valuation", "Market Research"),
    "marketing": ("marketing-content", "Marketing"),
    "monitoring": ("monitoring-reporting", "Monitoring"),
    "ceo": (None, "CEO"),
}
STATUS = {"queued": "pending", "running": "in_progress", "blocked": "blocked",
          "completed": "completed", "failed": "failed"}
SCENARIOS = {f"STG-C{index:03}": f"STG-P{index:03}" for index in (2, 3, 4)}
DEFAULT_CUSTOMER = "STG-C002"
READ_FIELDS = ("region", "subregion", "min_area", "max_area", "min_price", "max_price",
               "property_type", "listing_status", "advantage", "cursor")
FILING_PILOT = "c143b6294a0d485194952b5a7fa88b11"
EXEC_COOKIE = "advisor24_filing_execution"
PROBE_COOKIE = "advisor24_filing_read_probe"
PROBE_PATH = "/dot-console/filing/read-probe"
EXEC_TTL = 900


def execution_enabled(request):
    return (os.getenv("ADVISOR24_FILING_EXECUTION_PILOT") == "1"
            and request.url.hostname == dot_console.CLOUD_HOST
            and request.url.scheme == "https" and dot_console.enabled(request))


def execution_contract(db, mission_id):
    return db.execute(select(MissionContract).join(Mission)
                      .where(Mission.id == mission_id, Mission.organization_id == ORG_ID,
                             Mission.assignee == "filing",
                             MissionContract.request_key.startswith("web-ops:"))).scalar_one_or_none()


def execution_actor(request, db, *, probe=False):
    if request.query_params.get("mission_id") != FILING_PILOT:
        raise HTTPException(403)
    token = request.cookies.get(PROBE_COOKIE if probe else EXEC_COOKIE, "")
    contract = execution_contract(db, FILING_PILOT)
    grant_key = "filing_read_probe" if probe else "filing_execution"
    grant = contract.details.get(grant_key) if contract else None
    if (not grant or len(token) != 43 or grant["expires"] <= time.time()
            or not hmac.compare_digest(grant["digest"], hashlib.sha256(token.encode()).hexdigest())):
        raise HTTPException(403, "Execution permission missing, expired or revoked")
    me = db.execute(select(members).join(mission_access, mission_access.c.member_id == members.c.id)
                    .where(mission_access.c.mission_id == FILING_PILOT, members.c.id == grant["member"],
                           members.c.organization_id == ORG_ID, members.c.active)).mappings().one_or_none()
    if not me:
        raise HTTPException(403)
    request.state.execution_csrf_source = token
    request.state.dot_actor = me["account_id"]
    return me


def synthetic_gallery(property_id):
    """Local specimen illustrations only; never fetch customer or listing images."""
    number = int(property_id.removeprefix("STG-P"))
    images = []
    for label, color in (("Plan", "#346b87"), ("Exterior", "#57774c")):
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="360" height="160">'
               f'<rect width="360" height="160" fill="{color}"/>'
               f'<text x="20" y="85" fill="white">Synthetic {label} — {number:03}</text></svg>')
        images.append("data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode())
    return images


class OperationsPage(StringConvertor):
    regex = "|".join(PAGES)


register_url_convertor("operations_page", OperationsPage())


def access(request, db, page, *, probe=False):
    if os.getenv("ADVISOR24_DOT_WEB_OPERATIONS") != "1" or page not in PAGES:
        raise HTTPException(404)
    if probe and not execution_enabled(request):
        raise HTTPException(404)
    me = execution_actor(request, db, probe=probe) if page == "filing" and execution_enabled(request) else actor(request, db)
    account = db.get(Owner, me["account_id"])
    expected_role = "dot_ceo" if page == "ceo" else "dot_member"
    if not account or not account.is_active or account.role != expected_role:
        raise HTTPException(403)
    if db.scalar(select(Tenant.id).where(Tenant.owner_id == account.id).limit(1)) is not None:
        raise HTTPException(403)
    if page == "ceo":
        if me["kind"] != "ceo":
            raise HTTPException(403)
    elif (me["kind"] != "manager" or me["unit_id"] != PAGES[page][0]
          or not db.scalar(select(units.c.active).where(units.c.organization_id == ORG_ID,
                                                      units.c.id == me["unit_id"]))):
        raise HTTPException(403)
    return me


def scope(me):
    query = (select(Mission, MissionContract)
             .join(MissionContract, MissionContract.mission_id == Mission.id)
             .join(mission_access, mission_access.c.mission_id == Mission.id)
             .where(Mission.organization_id == ORG_ID, MissionContract.request_key.startswith("web-ops:")))
    if me["kind"] != "ceo":
        query = query.where(mission_access.c.member_id == me["id"], Mission.assignee == me["unit_id"])
    return query


def csrf(request):
    secret = getattr(request.state, "execution_csrf_source", None) or request.cookies[dot_console.COOKIE]
    return hmac.digest(secret.encode(), b"dot-web-operations-v1", "sha256").hex()


def event_view(event):
    record = {"kind": "status", "text": event.report}
    if event.report and event.report.startswith("web-ops:"):
        record = json.loads(event.report.removeprefix("web-ops:"))
    return {**record, "id": event.id, "status": STATUS[event.status], "date": event.created_at}


def scenario_for(contract):
    customer = contract.details.get("customer", DEFAULT_CUSTOMER) if contract else DEFAULT_CUSTOMER
    property_id = SCENARIOS[customer]
    return customer, property_id, (
        f"Synthetic customer {customer} requests a visit to {property_id}. "
        "I am ready and consent to a staging visit request. No contact or message delivery."
    )


def render(request, db, page, me, mission_id=None, *, error=None, status=200):
    rows = db.execute(scope(me).order_by(Mission.id).limit(100)).all()
    current = db.execute(scope(me).where(Mission.id == mission_id)).one_or_none() if mission_id else None
    if mission_id and current is None:
        raise HTTPException(404)
    mission, contract = current or (None, None)
    history = [event_view(event) for event in db.scalars(select(MissionEvent).where(
        MissionEvent.mission_id == mission.id).order_by(MissionEvent.revision))] if mission else []
    customer, requested_property, scenario = scenario_for(contract)
    people = []
    if page == "ceo":
        manager_table = members.alias("web_manager")
        people = db.execute(select(units.c.name, manager_table.c.id, manager_table.c.display_name,
                                   Owner.is_active.label("account_active")).outerjoin(
            manager_table, (manager_table.c.unit_id == units.c.id)
            & (manager_table.c.organization_id == ORG_ID)
            & (manager_table.c.manager_id == me["id"]) & (manager_table.c.kind == "manager")
            & manager_table.c.active).outerjoin(Owner, Owner.id == manager_table.c.account_id)
            .where(units.c.organization_id == ORG_ID).order_by(units.c.name)).mappings().all()
    audits = []
    metrics = {}
    if page in {"ceo", "monitoring"}:
        for state in db.scalars(select(Mission.status).join(MissionContract).where(
            Mission.organization_id == ORG_ID, MissionContract.request_key.startswith("web-ops:"))):
            label = STATUS[state]
            metrics[label] = metrics.get(label, 0) + 1
        audits = db.scalars(select(AdminAudit).where(
            AdminAudit.action.startswith("organization.web_ops_")
            | AdminAudit.action.in_(("dot_console.workspace", "dot_console.operations_submit")))
            .order_by(AdminAudit.id.desc()).limit(50)).all()
    catalog = None
    prop = None
    gallery = []
    filters = {name: request.query_params[name] for name in READ_FIELDS if request.query_params.get(name)}
    if page in {"filing", "market-research"}:
        try:
            criteria = dict(filters)
            for name in ("min_area", "max_area", "min_price", "max_price"):
                if name in criteria:
                    criteria[name] = int(criteria[name])
            catalog = staging_operation(Role.FILING_MANAGER, {Role.FILING_MANAGER}, "search_properties",
                                        StagingSearch(**criteria, dot_mission_id=mission_id))
            code = request.query_params.get("property")
            prop = PROPERTIES.get(code) if code else None
            if prop and page == "filing" and execution_enabled(request) and request.query_params.get("gallery") == "1":
                gallery = synthetic_gallery(prop["id"])
            if code and not prop:
                error = "Unknown synthetic property."
        except (ValueError, HTTPException):
            error = "Invalid filters or synthetic catalog unavailable."
            status = 422 if status == 200 else status
            if getattr(request.state, "execution_csrf_source", None):
                hierarchy_audit(db, me, "web_ops_execution_read", mission_id,
                                role=Role.FILING_MANAGER.value,
                                operation="gallery" if gallery else "details" if prop else "search_properties",
                                status=status)
    return templates.TemplateResponse(request, "dot_operations.html", {
        "page": page, "name": PAGES[page][1], "me": me,
        "rows": [] if getattr(request.state, "execution_csrf_source", None) else rows, "mission": mission,
        "execution_pilot": execution_enabled(request) and mission_id == FILING_PILOT,
        "contract": contract, "history": history, "people": people, "audits": audits, "status_names": STATUS,
        "csrf": csrf(request), "new_key": uuid4().hex, "error": error, "scenario": scenario,
        "scenarios": SCENARIOS, "customer": customer, "requested_property": PROPERTIES[requested_property],
        "catalog": catalog, "property": prop, "gallery": gallery, "fixtures": PROPERTIES, "filters": filters,
        "metrics": metrics,
        "visit": next((record for record in history if record["kind"] == "visit"), None),
        "replied": any(record["kind"] == "reply" for record in history),
    }, status_code=status, headers={
        "Content-Security-Policy": "default-src 'none'; style-src 'self'; frame-ancestors 'none'; form-action 'self'"
        + ("; img-src data:" if gallery else ""),
        "Cache-Control": "no-store",
    })


@router.get("/operations")
def operations_home(request: Request):
    with session_scope() as db:
        me = actor(request, db)
        page = "ceo" if me["kind"] == "ceo" else next(
            (key for key, (unit, _) in PAGES.items() if unit == me["unit_id"] and unit), "")
        access(request, db, page)
    return RedirectResponse("/dot-console/" + page, status_code=303)


@router.get("/{page:operations_page}")
def workspace(request: Request, page: str, mission_id: str | None = None):
    with session_scope() as db:
        me = access(request, db, page)
        return render(request, db, page, me, mission_id)


@router.get("/filing/read-probe")
def read_probe(request: Request):
    if set(request.query_params) != {"mission_id"} or len(request.query_params.multi_items()) != 1:
        raise HTTPException(403)
    with session_scope() as db:
        manager = access(request, db, "filing", probe=True)
        mission = db.execute(scope(manager).where(Mission.id == FILING_PILOT)).one_or_none()
        if mission is None:
            raise HTTPException(404)
        row, contract = mission
        # Use the existing synthetic tool, never a caller-selected tool or source.
        result = staging_operation(Role.FILING_MANAGER, {Role.FILING_MANAGER}, "search_properties",
                                   StagingSearch(limit=1, dot_mission_id=row.id))
        properties = result.get("properties", [])
        if len(properties) != 1 or properties[0].get("id") not in PROPERTIES:
            raise HTTPException(502, "Expected exactly one synthetic property")
        audit = AdminAudit(owner_id=manager["account_id"], action="organization.filing_read_probe",
                           target=row.id, detail=json.dumps({"role": Role.FILING_MANAGER.value,
                               "status": 200, "property_id": properties[0]["id"]}))
        db.add(audit)
        db.flush()
        return {"mission": {"id": row.id, "reference": contract.details["reference"],
                            "status": row.status}, "property": properties[0],
                "role": Role.FILING_MANAGER.value, "audit_id": audit.id}


def value(form, name, maximum, *, required=True):
    item = form.get(name, "")
    if not isinstance(item, str) or len(item) > maximum or (required and not item.strip()):
        raise HTTPException(422, f"Check field: {name}.")
    return item.strip()


def create(db, me, form):
    target_id = value(form, "manager", 32)
    target = db.execute(select(members).join(units, units.c.id == members.c.unit_id)
        .join(Owner, Owner.id == members.c.account_id).where(
            members.c.id == target_id, members.c.organization_id == ORG_ID, members.c.kind == "manager",
            members.c.manager_id == me["id"], members.c.active, units.c.organization_id == ORG_ID,
            units.c.active, Owner.is_active, Owner.role == "dot_member",
            ~select(Tenant.id).where(Tenant.owner_id == Owner.id).exists())).mappings().one_or_none()
    if target is None:
        raise HTTPException(403, "Select an active staging manager.")
    title, brief = value(form, "title", 160), value(form, "brief", 4000)
    ref, key = value(form, "reference", 80), value(form, "key", 32)
    customer = (value(form, "customer", 12, required=False) or DEFAULT_CUSTOMER
                if target["unit_id"] == "customer-relations" else DEFAULT_CUSTOMER)
    if customer not in SCENARIOS:
        raise HTTPException(422, "Select a synthetic customer scenario.")
    if not re.fullmatch(r"[a-f0-9]{32}", key) or not re.fullmatch(r"[A-Za-z0-9_-]+", ref):
        raise HTTPException(422, "Invalid mission reference or submission ID.")
    key = "web-ops:" + key
    fingerprint = hashlib.sha256(json.dumps([target_id, title, brief, ref, customer]).encode()).hexdigest()
    old = db.scalar(select(MissionContract).where(MissionContract.actor == me["id"],
                                                  MissionContract.request_key == key))
    if old:
        if old.fingerprint != fingerprint:
            raise HTTPException(409, "Submission ID already used.")
        return old.mission_id
    row = Mission(organization_id=ORG_ID, assignee=target["unit_id"], title=title, brief=brief)
    db.add(row)
    db.flush()
    db.execute(insert(mission_access).values(mission_id=row.id, member_id=target_id))
    db.add(MissionContract(mission_id=row.id, actor=me["id"], request_key=key,
                           fingerprint=fingerprint, details={"reference": ref, "customer": customer}))
    db.add(MissionEvent(mission_id=row.id, actor=me["id"], revision=1, status="queued"))
    hierarchy_audit(db, me, "web_ops_created", row.id, reference=ref)
    return row.id


def filing_report(form, expected_codes=None):
    fields = ("property_id", "score", "reason", "weakness")
    columns = [form.getlist(name) for name in fields]
    count = len(columns[0])
    if count > 10 or any(len(column) != count for column in columns):
        raise HTTPException(422, "Provide zero to ten complete ranked properties.")
    rows = []
    seen = set()
    for code, score, reason, weakness in zip(*columns):
        if not any((code, score, reason.strip(), weakness.strip())):
            continue
        if (code not in PROPERTIES or code in seen or (expected_codes is not None and code not in expected_codes)
                or not re.fullmatch(r"[0-9]{1,3}", score)
                or int(score) > 100 or not 1 <= len(reason.strip()) <= 500
                or not 1 <= len(weakness.strip()) <= 500):
            raise HTTPException(422, "Choose ten distinct files with a score, reason and weakness for each.")
        seen.add(code)
        rows.append({"property": code, "score": int(score), "disposition": "conditional", "reason": reason.strip(),
                     "weakness": weakness.strip()})
    return rows


def amend(db, me, page, mission_id, form):
    row, contract = db.execute(scope(me).where(Mission.id == mission_id)).one_or_none() or (None, None)
    if row is None:
        raise HTTPException(404)
    if value(form, "revision", 12) != str(row.revision):
        raise HTTPException(409, "The mission changed. Reload and retry.")
    action = value(form, "action", 20)
    if action == "start" and row.status in {"queued", "blocked"}:
        status, record = "running", {"kind": "status"}
    elif row.status != "running":
        raise HTTPException(409, "Start the mission before recording work.")
    elif action in {"blocked", "failed"}:
        status, record = action, {"kind": "status", "text": value(form, "note", 4000)}
    elif action == "reply" and page == "customer-relations":
        status, record = row.status, {"kind": "reply", "text": value(form, "note", 4000)}
    elif action == "visit" and page == "customer-relations":
        prior = db.scalars(select(MissionEvent).where(MissionEvent.mission_id == row.id)).all()
        history = [event_view(item) for item in prior]
        if not any(item["kind"] == "reply" for item in history) or form.get("consent") != "yes":
            raise HTTPException(422, "Record a reply and confirm the synthetic customer's consent.")
        if any(item["kind"] == "visit" for item in history):
            return row.id
        customer, property_id, message = scenario_for(contract)
        payload = StagingVisit(synthetic_customer_id=customer, synthetic_property_id=property_id,
                               requested_date=value(form, "date", 10), requested_time=value(form, "time", 8),
                               customer_message=message, consent_confirmed=True, readiness_confirmed=True,
                               idempotency_key=f"web-{row.id}", dot_mission_id=contract.details["reference"])
        role = Role.CUSTOMER_RELATIONS_MANAGER
        result = staging_operation(role, {role}, "create_synthetic_visit", payload)
        status, record = row.status, {"kind": "visit", "visit": result}
    elif action == "complete":
        status, record = "completed", {"kind": "report", "text": value(form, "note", 4000)}
        if page == "filing":
            expected = contract.details.get("property_codes") if contract else None
            record["ranked"] = filing_report(form, expected)
            record["ready_for_visit"] = 0
        if page == "customer-relations":
            if not any(event_view(event)["kind"] == "visit" for event in
                       db.scalars(select(MissionEvent).where(MissionEvent.mission_id == row.id))):
                raise HTTPException(409, "Record the synthetic visit before submitting the report.")
    else:
        raise HTTPException(422, "Action is not available for this workspace.")
    revision = row.revision + 1
    transition(db, row, row.revision, me["id"], status, "web-ops:" + json.dumps(record, ensure_ascii=False))
    audit = {"status": status, "revision": revision}
    if page == "filing" and action == "complete":
        db.flush()
        audit["report_id"] = db.scalar(select(MissionEvent.id).where(
            MissionEvent.mission_id == row.id, MissionEvent.revision == revision))
        audit["role"] = Role.FILING_MANAGER.value
    hierarchy_audit(db, me, "web_ops_" + action, row.id, **audit)
    return row.id


def submit(request, page, form):
    mission_id = request.query_params.get("mission_id")
    with session_scope() as db:
        me = access(request, db, page)
        supplied = form.get("csrf")
        origin = request.headers.get("origin")
        # A browser can omit Origin or send "null" on a native form under
        # the staging vhost's no-referrer policy. Keep the token mandatory.
        same_site = request.headers.get("sec-fetch-site") == "same-origin"
        same_origin = origin == str(request.base_url).rstrip("/") or (
            origin in {None, "null"} and same_site)
        if (not isinstance(supplied, str) or not hmac.compare_digest(supplied, csrf(request))
                or not same_origin):
            raise HTTPException(403, "Invalid form origin or expired session.")
        if page == "monitoring":
            raise HTTPException(403)
        db.execute(select(Organization.id).where(Organization.id == ORG_ID).with_for_update()).scalar_one()
        db.expire_all()
        me = access(request, db, page)
        try:
            action = form.get("action")
            if page == "ceo" and action in {"grant_execution", "revoke_execution", "return_report",
                                            "grant_read_probe", "revoke_read_probe"}:
                if not execution_enabled(request) or mission_id != FILING_PILOT:
                    raise HTTPException(403)
                contract = execution_contract(db, mission_id)
                if contract is None:
                    raise HTTPException(404)
                row = db.get(Mission, mission_id)
                if form.get("revision") != str(row.revision):
                    raise HTTPException(409, "Reload mission")
                if action == "return_report":
                    if row.status != "completed":
                        raise HTTPException(409, "No completed report to return")
                    report_id = db.scalar(select(MissionEvent.id).where(
                        MissionEvent.mission_id == row.id, MissionEvent.revision == row.revision))
                    transition(db, row, row.revision, me["id"], "running",
                               value(form, "note", 4000))
                else:
                    probe = action in {"grant_read_probe", "revoke_read_probe"}
                    grant_key = "filing_read_probe" if probe else "filing_execution"
                    details = dict(contract.details)
                    details.pop(grant_key, None)
                    if action in {"grant_execution", "grant_read_probe"}:
                        manager = db.execute(select(members).join(
                            mission_access, mission_access.c.member_id == members.c.id)
                            .join(Owner, Owner.id == members.c.account_id)
                            .where(mission_access.c.mission_id == mission_id, members.c.active,
                                   members.c.organization_id == ORG_ID, members.c.kind == "manager",
                                   members.c.unit_id == row.assignee, members.c.manager_id == me["id"],
                                   Owner.role == "dot_member", Owner.is_active)).mappings().one_or_none()
                        if not manager:
                            raise HTTPException(403)
                        token = secrets.token_urlsafe(32)
                        details[grant_key] = {"member": manager["id"],
                            "expires": time.time() + EXEC_TTL,
                            "digest": hashlib.sha256(token.encode()).hexdigest()}
                    contract.details = details
                audit = {"status": "ok", "role": Role.CEO.value}
                if action in {"grant_execution", "grant_read_probe"}:
                    audit["manager_member_id"] = manager["id"]
                if action == "return_report":
                    audit["report_id"] = report_id
                hierarchy_audit(db, me, "web_ops_" + action, mission_id, **audit)
                path = {"grant_read_probe": PROBE_PATH, "grant_execution": "/dot-console/filing"}.get(
                    action, "/dot-console/ceo")
                response = RedirectResponse(f"{path}?mission_id={mission_id}", 303)
                if action in {"grant_execution", "grant_read_probe"}:
                    response.set_cookie(PROBE_COOKIE if probe else EXEC_COOKIE, token,
                                        max_age=EXEC_TTL, httponly=True, secure=True,
                                        samesite="strict", path=path)
                return response
            result = create(db, me, form) if page == "ceo" else amend(db, me, page, mission_id, form)
        except (HTTPException, ValidationError) as exc:
            if isinstance(exc, HTTPException) and exc.status_code in {401, 403, 404}:
                raise
            status = exc.status_code if isinstance(exc, HTTPException) else 422
            detail = exc.detail if isinstance(exc, HTTPException) else "Enter a valid visit date and time."
            return render(request, db, page, me, mission_id, error=detail, status=status)
    return RedirectResponse(f"/dot-console/{page}?mission_id={result}&saved=1", status_code=303)


@router.post("/{page:operations_page}")
async def operations_submit(request: Request, page: str):
    if request.headers.get("content-type", "").split(";", 1)[0] != "application/x-www-form-urlencoded":
        raise HTTPException(415, "Submit the standard console form.")
    async with request.form(max_fields=80) as form:
        return await run_in_threadpool(submit, request, page, form)
