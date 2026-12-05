"""Browser-only staging operations using existing member grants and mission events."""
import hashlib
import hmac
import json
import os
import re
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


class OperationsPage(StringConvertor):
    regex = "|".join(PAGES)


register_url_convertor("operations_page", OperationsPage())


def access(request, db, page):
    if os.getenv("ADVISOR24_DOT_WEB_OPERATIONS") != "1" or page not in PAGES:
        raise HTTPException(404)
    me = actor(request, db)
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
    return hmac.digest(request.cookies[dot_console.COOKIE].encode(), b"dot-web-operations-v1", "sha256").hex()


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
            if code and not prop:
                error = "Unknown synthetic property."
        except (ValueError, HTTPException):
            error = "Invalid filters or synthetic catalog unavailable."
            status = 422 if status == 200 else status
    return templates.TemplateResponse(request, "dot_operations.html", {
        "page": page, "name": PAGES[page][1], "me": me, "rows": rows, "mission": mission,
        "contract": contract, "history": history, "people": people, "audits": audits, "status_names": STATUS,
        "csrf": csrf(request), "new_key": uuid4().hex, "error": error, "scenario": scenario,
        "scenarios": SCENARIOS, "customer": customer, "requested_property": PROPERTIES[requested_property],
        "catalog": catalog, "property": prop, "fixtures": PROPERTIES, "filters": filters,
        "metrics": metrics,
        "visit": next((record for record in history if record["kind"] == "visit"), None),
        "replied": any(record["kind"] == "reply" for record in history),
    }, status_code=status, headers={
        "Content-Security-Policy": "default-src 'none'; style-src 'self'; frame-ancestors 'none'; form-action 'self'",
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
    if count < 1 or any(len(column) != count for column in columns):
        raise HTTPException(422, "Provide one or more complete ranked properties.")
    if expected_codes is not None and count != len(expected_codes):
        raise HTTPException(422, "Provide one complete row for each assigned property.")
    rows = []
    seen = set()
    for code, score, reason, weakness in zip(*columns):
        if (code not in PROPERTIES or code in seen or (expected_codes is not None and code not in expected_codes)
                or not re.fullmatch(r"[0-9]{1,3}", score)
                or int(score) > 100 or not 1 <= len(reason.strip()) <= 500
                or not 1 <= len(weakness.strip()) <= 500):
            raise HTTPException(422, "Choose ten distinct files with a score, reason and weakness for each.")
        seen.add(code)
        rows.append({"property": code, "score": int(score), "reason": reason.strip(),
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
        if page == "customer-relations":
            if not any(event_view(event)["kind"] == "visit" for event in
                       db.scalars(select(MissionEvent).where(MissionEvent.mission_id == row.id))):
                raise HTTPException(409, "Record the synthetic visit before submitting the report.")
    else:
        raise HTTPException(422, "Action is not available for this workspace.")
    transition(db, row, row.revision, me["id"], status, "web-ops:" + json.dumps(record, ensure_ascii=False))
    hierarchy_audit(db, me, "web_ops_" + action, row.id, status=status)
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
        me = access(request, db, page)
        try:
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
