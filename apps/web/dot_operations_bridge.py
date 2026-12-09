"""Staging-only Dot browser bridge to the existing organization gateway.

The browser authenticates as CEO. A mission grant determines the manager role;
only the server ever reads the corresponding bearer credential.
"""
import hashlib
import hmac
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import insert, select
from starlette.concurrency import run_in_threadpool
from starlette.templating import Jinja2Templates

from apps.web import dot_console
from apps.web.bridge_filing_report import FilingSubmission, build_report
from apps.web.org_core_routes import MACHINE_UNITS, machine_manager, transition
from apps.web.org_hierarchy_routes import actor, hierarchy_audit
from apps.web.org_tool_gateway import TOOLS
from core.db import session_scope
from core.models import Owner, Tenant
from core.org_core import Mission, MissionContract, MissionEvent, ORG_ID, Organization, Role
from core.org_hierarchy import members, mission_access, units

router = APIRouter(prefix="/dot-console/bridge", route_class=dot_console.ConsoleRoute,
                   include_in_schema=False)
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
PREFIX = "dot-bridge:"
UNIT_ROLES = {unit: role for role, unit in MACHINE_UNITS.items()}
READ_TOOLS = {name for name, spec in TOOLS.items() if spec["mode"] == "read"}


def _ceo(request, db):
    if os.getenv("ADVISOR24_DOT_WEB_OPERATIONS") != "1" or os.getenv("ADVISOR24_ORG_CORE_ENABLED") != "1":
        raise HTTPException(404)
    me = actor(request, db, ceo_only=True)
    account = db.get(Owner, me["account_id"])
    if not account or not account.is_active or account.role != "dot_ceo":
        raise HTTPException(403)
    return me


def _csrf(request):
    return hmac.digest(request.cookies[dot_console.COOKIE].encode(), b"dot-real-bridge-v1", "sha256").hex()


def _check_form(request, form):
    token = form.get("csrf")
    origin = request.headers.get("origin")
    same_site = request.headers.get("sec-fetch-site") == "same-origin"
    if (not isinstance(token, str) or not hmac.compare_digest(token, _csrf(request))
            or not (origin == str(request.base_url).rstrip("/")
                    or (origin in {None, "null"} and same_site))):
        raise HTTPException(403, "Invalid form origin or expired session")


def _mission(db, mission_id, *, lock=False):
    if not isinstance(mission_id, str) or len(mission_id) != 32:
        raise HTTPException(404)
    query = select(Mission).join(MissionContract, MissionContract.mission_id == Mission.id)
    if lock:
        query = query.with_for_update(of=Mission)
    row = db.execute(query
                     .where(Mission.id == mission_id, Mission.organization_id == ORG_ID,
                            MissionContract.request_key.startswith(PREFIX))).scalar_one_or_none()
    if row is None:
        raise HTTPException(404)
    role = UNIT_ROLES.get(row.assignee)
    if role is None:
        raise HTTPException(403)
    manager = machine_manager(db, role)
    account = db.get(Owner, manager["account_id"])
    if (not account or not account.is_active or account.role != "dot_member"
            or db.scalar(select(Tenant.id).where(Tenant.owner_id == account.id).limit(1)) is not None):
        raise HTTPException(403, "Manager account is not eligible")
    if not db.scalar(select(mission_access.c.mission_id).where(
            mission_access.c.mission_id == row.id, mission_access.c.member_id == manager["id"])):
        raise HTTPException(403, "Mission is not granted to the active manager")
    return row, role, manager


def _gateway(role, tool, arguments, *, mission_id):
    """Use the existing HTTP credential boundary, never a browser-supplied role."""
    secret = os.getenv(f"ADVISOR24_ORG_TOKEN_{role.value}", "")
    configured = [os.getenv(f"ADVISOR24_ORG_TOKEN_{item.value}", "") for item in Role]
    nonempty = [item for item in configured if item]
    if (not all(configured) or len(secret) < 32 or len(nonempty) != len(set(nonempty))
            or secret == os.getenv("PROPERTY_LOOKUP_API_KEY", "")):
        raise HTTPException(503, "Independent manager credential is unavailable")
    port = os.getenv("WEB_PORT", "8081")
    if not port.isdecimal() or not 1 <= int(port) <= 65535:
        raise HTTPException(503, "Invalid internal gateway port")
    response = None
    for attempt in range(2):
        try:
            with httpx.Client(timeout=25.0, trust_env=False) as client:
                response = client.post(f"http://127.0.0.1:{port}/api/internal/org/v1/gateway/call",
                                       headers={"Authorization": f"Bearer {secret}"},
                                       json={"tool": tool, "arguments": arguments, "mission_id": mission_id})
        except httpx.RequestError as exc:
            if attempt == 1:
                raise HTTPException(503, "Internal gateway unavailable") from exc
            time.sleep(0.25)
            continue
        if response.status_code not in {502, 503} or attempt == 1:
            break
        time.sleep(0.25)
    assert response is not None
    if response.status_code != 200:
        # Do not echo a downstream body: it may contain private source details.
        raise HTTPException(response.status_code if response.status_code in {401, 403, 404, 422, 503}
                            else 502, "Gateway rejected the manager operation")
    data = response.json()
    if data.get("role") != role.value or data.get("tool") != tool:
        raise HTTPException(502, "Gateway identity mismatch")
    return data["result"]


@router.get("")
def page(request: Request, mission_id: str | None = None):
    with session_scope() as db:
        me = _ceo(request, db)
        managers = db.execute(select(members.c.id, members.c.display_name, members.c.unit_id)
            .join(units, units.c.id == members.c.unit_id)
            .join(Owner, Owner.id == members.c.account_id)
            .where(members.c.organization_id == ORG_ID, members.c.manager_id == me["id"],
                   members.c.kind == "manager", members.c.active, units.c.active,
                   Owner.is_active, Owner.role == "dot_member")
            .order_by(members.c.unit_id)).mappings().all()
        rows = db.execute(select(Mission, MissionContract)
            .join(MissionContract, MissionContract.mission_id == Mission.id)
            .where(Mission.organization_id == ORG_ID,
                   MissionContract.request_key.startswith(PREFIX))
            .order_by(Mission.id.desc()).limit(100)).all()
        current = _mission(db, mission_id)[0] if mission_id else None
        events = db.scalars(select(MissionEvent).where(MissionEvent.mission_id == mission_id)
                            .order_by(MissionEvent.revision)).all() if current else []
        role = UNIT_ROLES[current.assignee] if current else None
        allowed = sorted(name for name in READ_TOOLS if role and role in TOOLS[name]["roles"])
        return templates.TemplateResponse(request, "dot_operations_bridge.html", {
            "managers": managers, "rows": rows, "mission": current, "events": events,
            "allowed": allowed, "csrf": _csrf(request), "key": uuid4().hex,
            "contract": db.get(MissionContract, current.id).details if current else None,
            "error": request.query_params.get("error"),
        }, headers={"Cache-Control": "no-store", "Content-Security-Policy":
                    "default-src 'none'; style-src 'self'; frame-ancestors 'none'; form-action 'self'"})


def _submit(request, form):
    with session_scope() as db:
        me = _ceo(request, db)
        _check_form(request, form)
        action = form.get("action")
        if action == "create":
            db.execute(select(Organization.id).where(Organization.id == ORG_ID).with_for_update()).scalar_one()
            manager_id, key = form.get("manager", ""), form.get("key", "")
            title, brief = form.get("title", ""), form.get("brief", "")
            criteria, deadline = form.get("criteria", ""), form.get("deadline", "")
            if not isinstance(criteria, str) or not isinstance(deadline, str):
                raise HTTPException(422, "Invalid mission criteria or deadline")
            criteria, deadline = criteria.strip(), deadline.strip()
            case_id = form.get("customer_case_id", "")
            if not isinstance(case_id, str) or (case_id and
                    (len(case_id) != 32 or any(ch not in "0123456789abcdef" for ch in case_id))):
                raise HTTPException(422, "Invalid customer case ID")
            if bool(criteria) != bool(deadline) or len(criteria) > 4000:
                raise HTTPException(422, "Provide both deadline and acceptance criteria")
            if deadline:
                try:
                    due = datetime.fromisoformat(deadline)
                    if due.tzinfo is None:
                        raise ValueError
                    deadline = due.astimezone(timezone.utc).isoformat()
                except ValueError as exc:
                    raise HTTPException(422, "Deadline must have a timezone") from exc
            if (not isinstance(manager_id, str) or not isinstance(key, str)
                    or not isinstance(title, str) or not isinstance(brief, str)
                    or len(key) != 32 or any(ch not in "0123456789abcdef" for ch in key)
                    or not 1 <= len(title.strip()) <= 160 or not 1 <= len(brief.strip()) <= 4000):
                raise HTTPException(422)
            target = db.execute(select(members).join(units, units.c.id == members.c.unit_id)
                .join(Owner, Owner.id == members.c.account_id).where(
                    members.c.id == manager_id, members.c.organization_id == ORG_ID,
                    members.c.manager_id == me["id"], members.c.kind == "manager",
                    members.c.active, units.c.active, Owner.is_active, Owner.role == "dot_member")
                ).mappings().one_or_none()
            if not target or target["unit_id"] not in UNIT_ROLES:
                raise HTTPException(403)
            role = UNIT_ROLES[target["unit_id"]]
            if case_id and role != Role.CUSTOMER_RELATIONS_MANAGER:
                raise HTTPException(422, "Only Customer Relations may receive a customer case")
            if machine_manager(db, role)["id"] != target["id"]:
                raise HTTPException(403)
            identity = [manager_id, title.strip(), brief.strip()]
            if criteria or deadline:
                identity.extend([criteria, deadline])
            if case_id:
                identity.append(case_id)
            fingerprint = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
            old = db.scalar(select(MissionContract).where(MissionContract.actor == me["id"],
                                                        MissionContract.request_key == PREFIX + key))
            if old:
                if old.fingerprint != fingerprint:
                    raise HTTPException(409)
                mission_id = old.mission_id
            else:
                row = Mission(organization_id=ORG_ID, assignee=target["unit_id"],
                              title=title.strip(), brief=brief.strip())
                db.add(row)
                db.flush()
                mission_id = row.id
                db.execute(insert(mission_access).values(mission_id=mission_id, member_id=target["id"]))
                db.add(MissionContract(mission_id=mission_id, actor=me["id"], request_key=PREFIX + key,
                                       fingerprint=fingerprint, details={"source": "dot-browser-bridge",
                                            "acceptance_criteria": criteria, "deadline": deadline,
                                            "customer_case_id": case_id or None}))
                db.add(MissionEvent(mission_id=mission_id, actor=me["id"], revision=1, status="queued"))
                hierarchy_audit(db, me, "bridge_created", mission_id, manager=target["id"])
        elif action == "run":
            mission_id, tool = form.get("mission_id", ""), form.get("tool", "")
            if not isinstance(mission_id, str) or not isinstance(tool, str):
                raise HTTPException(422)
            row, role, manager = _mission(db, mission_id, lock=True)
            if tool not in READ_TOOLS or role not in TOOLS[tool]["roles"]:
                raise HTTPException(403, "Tool is not allowed for this manager")
            if row.status not in {"queued", "running", "changes_requested"}:
                raise HTTPException(409, "Mission is not open")
            if row.revision >= 64:
                raise HTTPException(409, "Mission tool-call limit reached")
            raw = form.get("arguments", "{}")
            if not isinstance(raw, str) or len(raw) > 4000:
                raise HTTPException(422)
            try:
                arguments = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise HTTPException(422, "Invalid arguments") from exc
            if not isinstance(arguments, dict):
                raise HTTPException(422)
            call_id = hashlib.sha256(json.dumps([tool, arguments], sort_keys=True,
                                              ensure_ascii=False).encode()).hexdigest()
            prior = db.scalars(select(MissionEvent).where(MissionEvent.mission_id == mission_id,
                                                           MissionEvent.status == "running")).all()
            if any(event.report and json.loads(event.report).get("call_id") == call_id
                   for event in prior):
                raise HTTPException(409, "Tool step already recorded")
            try:
                result = _gateway(role, tool, arguments, mission_id=mission_id)
            except HTTPException as error:
                transition(db, row, row.revision, manager["id"], "blocked", json.dumps({
                    "tool": tool, "call_id": call_id, "status": error.status_code,
                    "reason": "Gateway did not complete the step"}))
                hierarchy_audit(db, me, "bridge_blocked", mission_id, manager=manager["id"], tool=tool)
                return RedirectResponse(f"/dot-console/bridge?mission_id={mission_id}", status_code=303)
            items = result.get("items", []) if isinstance(result, dict) else []
            if tool == "search_properties":
                # Preserve source order, not a fabricated ranking; never pad to ten.
                summary = {"count": len(items), "candidates": [
                    {key: item[key] for key in ("code", "title", "area", "space", "price",
                         "price_per_meter", "publication_status", "is_published", "is_rental",
                         "ptype", "link", "full_link") if key in item}
                    for item in items[:100] if isinstance(item, dict)],
                    "pagination": result.get("pagination"), "page": arguments.get("page", 1),
                    "source": result.get("source"), "observed_at": result.get("observed_at")}
            elif tool in {"get_property", "get_property_gallery"}:
                summary = {"property": result.get("data"), "gallery": result.get("gallery"),
                           "source": result.get("source"), "observed_at": result.get("observed_at")}
            elif tool == "get_property_image":
                summary = {key: result.get(key) for key in ("code", "index", "mime_type", "source", "observed_at")}
                summary["image_data_received"] = bool(result.get("data"))
            else:
                summary = {"count": len(items), "source": result.get("source") if isinstance(result, dict) else None}
            report = json.dumps({"tool": tool, "manager": manager["id"], "call_id": call_id,
                                 "result": summary}, ensure_ascii=False)
            transition(db, row, row.revision, manager["id"], "running", report)
            hierarchy_audit(db, me, "bridge_step", mission_id, manager=manager["id"], tool=tool)
        elif action in {"pause", "resume"}:
            mission_id, reason = form.get("mission_id", ""), form.get("reason", "")
            row, _, _ = _mission(db, mission_id, lock=True)
            allowed = {"pause": {"queued", "running", "changes_requested"}, "resume": {"blocked"}}
            if row.status not in allowed[action]:
                raise HTTPException(409, "Invalid stop or resume transition")
            if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 3000:
                raise HTTPException(422, "Provide a reason")
            status = "blocked" if action == "pause" else "running"
            transition(db, row, row.revision, me["id"], status, json.dumps({"reason": reason.strip()}))
            hierarchy_audit(db, me, f"bridge_{action}", mission_id)
        elif action == "report":
            mission_id, report = form.get("mission_id", ""), form.get("report", "")
            db.execute(select(Organization.id).where(Organization.id == ORG_ID).with_for_update()).scalar_one()
            row, role, manager = _mission(db, mission_id)
            if row.status != "running" or role != Role.FILING_MANAGER:
                raise HTTPException(409, "Filing mission is not ready for a report")
            evidence = [json.loads(event.report) for event in db.scalars(
                select(MissionEvent).where(MissionEvent.mission_id == mission_id,
                                           MissionEvent.status == "running")
                .order_by(MissionEvent.revision)).all() if event.report]
            if not isinstance(report, str) or len(report) > 16000:
                raise HTTPException(422, "A structured report is required")
            try:
                validated = build_report(FilingSubmission.model_validate_json(report), evidence)
            except ValueError:
                raise HTTPException(422, "Invalid report or missing mission evidence") from None
            transition(db, row, row.revision, me["id"], "completed",
                       json.dumps(validated, ensure_ascii=False))
            hierarchy_audit(db, me, "bridge_report", mission_id, manager=manager["id"])
        elif action == "review":
            mission_id, decision = form.get("mission_id", ""), form.get("decision", "")
            feedback = form.get("feedback", "")
            db.execute(select(Organization.id).where(Organization.id == ORG_ID).with_for_update()).scalar_one()
            row, _, _ = _mission(db, mission_id)
            if row.status != "completed" or decision not in {"accepted", "changes_requested", "rejected"}:
                raise HTTPException(409, "Mission is not awaiting CEO review")
            if not isinstance(feedback, str) or not 1 <= len(feedback.strip()) <= 3000:
                raise HTTPException(422, "CEO feedback is required")
            if (decision == "accepted" and db.get(MissionContract, row.id).details.get("acceptance_criteria")
                    and form.get("criteria_met") != "yes"):
                raise HTTPException(422, "CEO must confirm the acceptance criteria were met")
            transition(db, row, row.revision, me["id"], decision, feedback.strip())
            hierarchy_audit(db, me, "bridge_review", mission_id, decision=decision)
        else:
            raise HTTPException(422)
    return RedirectResponse(f"/dot-console/bridge?mission_id={mission_id}", status_code=303)


@router.post("")
async def submit(request: Request):
    if request.headers.get("content-type", "").split(";", 1)[0] != "application/x-www-form-urlencoded":
        raise HTTPException(415)
    async with request.form(max_fields=20) as form:
        return await run_in_threadpool(_submit, request, form)
