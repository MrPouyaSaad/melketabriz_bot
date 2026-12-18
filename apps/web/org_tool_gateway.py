"""Central, role-scoped gateway for existing Advisor24 tools (Staging only)."""
from __future__ import annotations

import base64
import hashlib
import json
import os
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from apps.web.org_core_routes import machine_audit, machine_visible, principal, transition
from apps.web.org_core_routes import (CreateMission, DelegationRequest, FilingReport, FilingReview,
                                      Progress, create_mission, delegate_to_specialist,
                                      machine_filing_properties, machine_filing_report,
                                      machine_mission, machine_missions, machine_progress,
                                      read_mission, review_filing_report, ceo_member_mission,
                                      ceo_all_missions)
from apps.web.property_api_routes import _lookup_property, _normalize_code, _public_property
from ai_chat.core.ai_chat_store import ChatStore
from core.central_customer import CentralCRM
from core.db import session_scope
from core.models import AdminAudit
from core.org_core import Mission, MissionContract, MissionEvent, ORG_ID, Role

router = APIRouter(prefix="/api/internal/org/v1/gateway", include_in_schema=False)

TOOLS: dict[str, dict[str, Any]] = {
    "create_mission": {"roles": {Role.CEO}, "source": "Advisor24 organization workflow", "mode": "write/internal"},
    "list_my_missions": {"roles": {Role.CEO, Role.FILING_MANAGER, Role.CUSTOMER_RELATIONS_MANAGER, Role.SALES_MANAGER, Role.MARKET_RESEARCH_MANAGER, Role.MARKETING_MANAGER, Role.MONITORING_MANAGER}, "source": "Advisor24 organization workflow", "mode": "read"},
    "get_my_mission": {"roles": {Role.CEO, Role.FILING_MANAGER, Role.CUSTOMER_RELATIONS_MANAGER, Role.SALES_MANAGER, Role.MARKET_RESEARCH_MANAGER, Role.MARKETING_MANAGER, Role.MONITORING_MANAGER}, "source": "Advisor24 organization workflow", "mode": "read"},
    "update_mission_progress": {"roles": {Role.FILING_MANAGER, Role.CUSTOMER_RELATIONS_MANAGER, Role.SALES_MANAGER, Role.MARKET_RESEARCH_MANAGER, Role.MARKETING_MANAGER}, "source": "Advisor24 organization workflow", "mode": "write/internal"},
    "delegate_to_specialist": {"roles": {Role.FILING_MANAGER, Role.CUSTOMER_RELATIONS_MANAGER, Role.SALES_MANAGER, Role.MARKET_RESEARCH_MANAGER, Role.MARKETING_MANAGER}, "source": "Advisor24 organization workflow", "mode": "write/internal"},
    "submit_filing_report": {"roles": {Role.FILING_MANAGER}, "source": "Advisor24 organization workflow", "mode": "write/internal"},
    "get_mission_properties": {"roles": {Role.FILING_MANAGER}, "source": "Advisor24 property adapter", "mode": "read"},
    "review_mission": {"roles": {Role.CEO}, "source": "Advisor24 organization workflow", "mode": "write/internal"},
    "search_properties": {"roles": {Role.CEO, Role.FILING_MANAGER, Role.CUSTOMER_RELATIONS_MANAGER, Role.SALES_MANAGER, Role.MARKET_RESEARCH_MANAGER, Role.MARKETING_MANAGER}, "source": "Advisor24 bot property search adapter", "mode": "read"},
    "get_property": {"roles": {Role.CEO, Role.FILING_MANAGER, Role.CUSTOMER_RELATIONS_MANAGER, Role.SALES_MANAGER, Role.MARKET_RESEARCH_MANAGER, Role.MARKETING_MANAGER}, "source": "Advisor24 property adapter", "mode": "read"},
    "get_property_gallery": {"roles": {Role.CEO, Role.FILING_MANAGER, Role.CUSTOMER_RELATIONS_MANAGER, Role.SALES_MANAGER, Role.MARKET_RESEARCH_MANAGER, Role.MARKETING_MANAGER}, "source": "Advisor24 property image adapter", "mode": "read"},
    "get_property_image": {"roles": {Role.CEO, Role.FILING_MANAGER, Role.CUSTOMER_RELATIONS_MANAGER, Role.SALES_MANAGER, Role.MARKET_RESEARCH_MANAGER, Role.MARKETING_MANAGER}, "source": "Advisor24 property image adapter", "mode": "read"},
    "download_property_images": {"roles": {Role.CEO, Role.FILING_MANAGER}, "source": "Advisor24 property image adapter", "mode": "read/cache"},
    "list_customer_cases": {"roles": {Role.CEO, Role.CUSTOMER_RELATIONS_MANAGER}, "source": "Advisor24 AI Chat CRM", "mode": "read"},
    "get_customer_case": {"roles": {Role.CEO, Role.CUSTOMER_RELATIONS_MANAGER}, "source": "Advisor24 AI Chat CRM", "mode": "read"},
    "get_customer_case_messages": {"roles": {Role.CEO, Role.CUSTOMER_RELATIONS_MANAGER}, "source": "Advisor24 AI Chat CRM", "mode": "read"},
    "record_customer_reply_draft": {"roles": {Role.CEO, Role.CUSTOMER_RELATIONS_MANAGER}, "source": "Advisor24 AI Chat CRM", "mode": "draft-only"},
    "record_synthetic_visit": {"roles": {Role.CUSTOMER_RELATIONS_MANAGER},
                              "source": "Advisor24 isolated staging mission events", "mode": "write/internal"},
    "get_organization_metrics": {"roles": {Role.CEO, Role.MONITORING_MANAGER}, "source": "Advisor24 organization mission queue", "mode": "read"},
    "list_organization_audit": {"roles": {Role.CEO, Role.MONITORING_MANAGER}, "source": "Advisor24 organization audit", "mode": "read"},
}


class ToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool: str = Field(min_length=1, max_length=80)
    arguments: dict[str, Any] = Field(default_factory=dict)
    mission_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")


PROPERTY_TOOLS = {"search_properties", "get_property", "get_property_gallery",
                  "get_property_image", "download_property_images"}
CRM_TOOLS = {"list_customer_cases", "get_customer_case", "get_customer_case_messages",
             "record_customer_reply_draft"}
MONITOR_TOOLS = {"get_organization_metrics", "list_organization_audit"}


class SyntheticVisit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mission_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    request_key: str = Field(pattern=r"^[A-Za-z0-9_-]{12,80}$")
    fixture: Literal["staging-visit-ready-v1"]


def _synthetic_visit(payload: SyntheticVisit, role: Role) -> dict:
    from uuid import uuid4

    with session_scope() as db:
        db.execute(select(Mission.id).where(Mission.id == payload.mission_id)
                   .with_for_update()).scalar_one_or_none()
        mission, manager = machine_visible(db, payload.mission_id, role)
        contract = db.get(MissionContract, mission.id)
        if contract is None:
            raise HTTPException(409, "Synthetic visit requires a mission contract")
        previous = contract.details.get("staging_synthetic_visit")
        if previous:
            if previous["request_key"] != payload.request_key:
                raise HTTPException(409, "Synthetic visit already registered for this mission")
            return {**previous, "replayed": True}
        history = db.scalars(select(MissionEvent).where(
            MissionEvent.mission_id == mission.id, MissionEvent.actor == manager["id"])).all()
        for event in history:
            try:
                record = json.loads(event.report or "null")
            except ValueError:
                continue
            if isinstance(record, dict) and record.get("type") == "staging_synthetic_visit":
                if record["request_key"] != payload.request_key:
                    raise HTTPException(409, "Synthetic visit already registered for this mission")
                contract.details = {**contract.details, "staging_synthetic_visit": record}
                return {**record, "replayed": True}
        if mission.status not in {"queued", "running", "changes_requested"}:
            raise HTTPException(409, "Mission is not open")
        record = {"type": "staging_synthetic_visit", "mission_id": mission.id,
                  "visit_id": uuid4().hex, "status": "pending_assignment",
                  "fixture": payload.fixture, "request_key": payload.request_key,
                  "external_delivery": "disabled", "advisor_assigned": False}
        contract.details = {**contract.details, "staging_synthetic_visit": record}
        transition(db, mission, mission.revision, manager["id"], "running", json.dumps(record))
        machine_audit(db, manager, "synthetic_visit", mission.id, visit_id=record["visit_id"])
        return {**record, "replayed": False}


def _staging_only():
    if os.getenv("BOT_ENVIRONMENT") != "staging" or os.getenv("ADVISOR24_ORG_CORE_ENABLED") != "1":
        raise HTTPException(404)


@router.get("/synthetic-visit-inbox/{mission_id}")
def synthetic_visit_inbox(mission_id: str, role: Role = Depends(principal)):
    _staging_only()
    with session_scope() as db:
        if role != Role.CEO:
            if role != Role.CUSTOMER_RELATIONS_MANAGER:
                raise HTTPException(403)
            machine_visible(db, mission_id, role)
        contract = db.get(MissionContract, mission_id)
        record = contract.details.get("staging_synthetic_visit") if contract else None
        if not record:
            raise HTTPException(404)
        return {key: value for key, value in record.items() if key != "request_key"}


def _crm() -> CentralCRM:
    path = os.getenv("AI_CHAT_DB_PATH", "")
    if not path:
        raise HTTPException(503, "AI Chat source unavailable")
    return CentralCRM(ChatStore(path))


def _property(code: str) -> dict:
    normalized = _normalize_code(code)
    status, value = _lookup_property(normalized)
    if status == "unavailable":
        raise HTTPException(503, "Advisor24 property source unavailable")
    if status == "not_found":
        raise HTTPException(404, "Published property not found")
    return {"ok": True, "data": value, "source": "Advisor24 property adapter",
            "observed_at": datetime.now(timezone.utc).isoformat()}


def _search(args: dict[str, Any]) -> dict:
    filters = args.get("filters") or {}
    if not isinstance(filters, dict):
        raise HTTPException(422, "filters must be an object")
    supported = {
        "trade", "ptype", "area_ids", "area_all_selected", "space_min", "space_max",
        "price_min", "price_max", "floor_min", "floor_max", "rooms_min", "rooms_max",
        "total_floors_min", "total_floors_max", "units_min", "units_max",
        "construct_types", "deed_types", "elevator", "parking", "warehouse",
        "installation", "luxury", "ocasion", "urgent",
    }
    unknown = set(filters) - supported
    if unknown:
        raise HTTPException(422, f"Unsupported property search filters: {', '.join(sorted(unknown))}")
    page, limit = args.get("page", 1), args.get("limit", 24)
    if type(page) is not int or page < 1 or type(limit) is not int or not 1 <= limit <= 100:
        raise HTTPException(422, "invalid page or limit")
    # Reuse the bot's own filter mapper before invoking its source adapter.
    from core.search_link_cache import _build_filters
    from bot.api_client import fetch_properties, parse_property
    try:
        source_filters = _build_filters(filters)
    except (TypeError, ValueError, KeyError) as exc:
        raise HTTPException(422, "Unsupported property search filter") from exc
    # The bot's historical Persian literals may be misencoded in older releases.
    # Use the source API's canonical values for these explicit user intents.
    if filters.get("trade") in {"خرید", "فروش"}:
        source_filters["tradeTypeName"] = "فروش"
    if filters.get("ptype") == "آپارتمان":
        source_filters["buildingTypeName"] = "مسکونی"
        source_filters["propertyTypeName"] = "آپارتمان"
    result = fetch_properties(source_filters, page=page, limit=limit)
    if result.get("source_unavailable") or result.get("status") is not True:
        raise HTTPException(503, "Advisor24 property source unavailable")
    rows = [_public_property(parse_property(row)) for row in result.get("list", []) if isinstance(row, dict)]
    return {"ok": True, "items": rows, "count": len(rows),
            "pagination": result.get("pagination", {}),
            "source": "Advisor24 bot property search adapter",
            "observed_at": datetime.now(timezone.utc).isoformat()}


def _organization_metrics(mission_id=None) -> dict:
    """Return bounded operational facts from the existing mission/audit store."""
    with session_scope() as db:
        scope = [Mission.organization_id == ORG_ID]
        audit_scope = [AdminAudit.action.like("organization.%")]
        if mission_id:
            scope.append(Mission.id == mission_id)
            audit_scope.append(AdminAudit.target == mission_id)
        counts = dict(db.execute(
            select(Mission.status, func.count(Mission.id))
            .where(*scope)
            .group_by(Mission.status)
        ).all())
        last_event = db.scalar(select(func.max(MissionEvent.created_at)).join(
            Mission, Mission.id == MissionEvent.mission_id
        ).where(*scope))
        audit_count = db.scalar(select(func.count(AdminAudit.id)).where(
            *audit_scope
        )) or 0
    return {"organization": ORG_ID, "mission_counts": counts,
            "last_mission_event_at": last_event, "organization_audit_count": audit_count,
            "source": "Advisor24 organization mission queue and audit"}


def _organization_audit(args: dict[str, Any]) -> dict:
    limit = args.get("limit", 50)
    action = args.get("action", "")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise HTTPException(422, "limit must be between 1 and 100")
    if not isinstance(action, str) or len(action) > 120:
        raise HTTPException(422, "invalid audit action")
    with session_scope() as db:
        query = select(AdminAudit).where(AdminAudit.action.like("organization.%"))
        if args.get("mission_id"):
            query = query.where(AdminAudit.target == args["mission_id"])
        if action:
            query = query.where(AdminAudit.action == action)
        rows = db.scalars(query.order_by(AdminAudit.id.desc()).limit(limit)).all()
    return {"items": [{"id": row.id, "action": row.action, "target": row.target,
                       "detail": row.detail, "created_at": row.created_at} for row in rows],
            "count": len(rows), "source": "Advisor24 organization audit"}


def _image_module():
    try:
        from property_mcp_impl import property_images
        return property_images
    except (ImportError, KeyError, OSError):
        raise HTTPException(503, "Advisor24 image adapter unavailable") from None


def _dispatch(role: Role, tool: str, args: dict[str, Any]) -> dict:
    spec = TOOLS.get(tool)
    if spec is None:
        raise HTTPException(404, "Tool is not registered")
    if role not in spec["roles"]:
        raise HTTPException(403, "Tool is not allowed for this role")
    if tool == "record_synthetic_visit":
        try:
            visit = SyntheticVisit.model_validate(args)
        except ValueError:
            raise HTTPException(422, "Only the fixed staging fixture is permitted") from None
        return _synthetic_visit(visit, role)
    if tool == "create_mission":
        return create_mission(CreateMission.model_validate(args), Role.CEO)
    if tool == "list_my_missions":
        return machine_missions(role) if role != Role.CEO else ceo_all_missions(args.get("after", ""))
    if tool == "get_my_mission":
        mission_id = args.get("mission_id", "")
        return machine_mission(mission_id, role) if role != Role.CEO else ceo_member_mission(mission_id)
    if tool == "update_mission_progress":
        return machine_progress(args.get("mission_id", ""), Progress.model_validate({k: v for k, v in args.items() if k != "mission_id"}), role)
    if tool == "delegate_to_specialist":
        return delegate_to_specialist(args.get("mission_id", ""), DelegationRequest.model_validate({k: v for k, v in args.items() if k != "mission_id"}), role)
    if tool == "submit_filing_report":
        return machine_filing_report(args.get("mission_id", ""), FilingReport.model_validate({k: v for k, v in args.items() if k != "mission_id"}), role)
    if tool == "get_mission_properties":
        return machine_filing_properties(args.get("mission_id", ""), args.get("code"), bool(args.get("images", False)), role)
    if tool == "review_mission":
        return review_filing_report(args.get("mission_id", ""), FilingReview.model_validate({k: v for k, v in args.items() if k != "mission_id"}), Role.CEO)
    if tool == "search_properties":
        return _search(args)
    if tool == "get_organization_metrics":
        return _organization_metrics(args.get("mission_id"))
    if tool == "list_organization_audit":
        return _organization_audit(args)
    if tool == "get_property":
        return _property(args.get("code", ""))
    if tool == "get_property_gallery":
        result = _property(args.get("code", ""))
        return {**result, "gallery": result["data"].get("images", [])}
    if tool == "download_property_images":
        prop = _property(args.get("code", ""))["data"]
        code = prop["code"]
        from bot.images import download_property_images_sync, select_property_images
        paths, _ = download_property_images_sync(prop)
        selected = select_property_images(prop)
        return {"ok": True, "code": code, "source": spec["source"],
                "observed_at": datetime.now(timezone.utc).isoformat(),
                "image_count": len(paths), "downloaded_count": len(paths),
                "images": [{"index": i + 1, "image": item.get("image")} for i, item in enumerate(selected[:len(paths)])]}
    if tool == "get_property_image":
        code = _normalize_code(args.get("code", ""))
        index = args.get("index", 1)
        if type(index) is not int or not 1 <= index <= 20:
            raise HTTPException(422, "Image index must be between 1 and 20")
        prop = _property(code)["data"]
        from bot.images import fetch_image_bytes, media_url, select_property_images
        selected = select_property_images(prop)
        if index > len(selected):
            raise HTTPException(404, "Property image not found")
        import mimetypes
        data = fetch_image_bytes(media_url(selected[index - 1]["image"]), __import__("time").monotonic() + 20)
        mime = mimetypes.guess_type(selected[index - 1]["image"])[0] or "image/jpeg"
        return {"ok": True, "code": code, "index": index, "mime_type": mime,
                "data": base64.b64encode(data).decode("ascii"), "source": spec["source"],
                "observed_at": datetime.now(timezone.utc).isoformat()}
    crm = _crm()
    if tool == "list_customer_cases":
        items = [crm.case(args["case_id"])] if args.get("case_id") else crm.cases()
        return {"items": items, "source": spec["source"], "observed_at": datetime.now(timezone.utc).isoformat()}
    case_id = args.get("case_id", "")
    if tool == "get_customer_case":
        return {**crm.case(case_id), "source": spec["source"], "observed_at": datetime.now(timezone.utc).isoformat()}
    if tool == "get_customer_case_messages":
        return {"items": crm.messages(case_id), "source": spec["source"], "external_delivery": "disabled", "observed_at": datetime.now(timezone.utc).isoformat()}
    if tool == "record_customer_reply_draft":
        return crm.record_manager_reply(case_id, args.get("request_id", ""), args.get("content", ""), actor=role.value)
    raise HTTPException(404, "Tool is not implemented")


@router.get("/tools")
def list_tools(role: Role = Depends(principal)):
    _staging_only()
    return {"role": role, "environment": "staging", "tools": [
        {"name": name, "source": spec["source"], "mode": spec["mode"]}
        for name, spec in TOOLS.items() if role in spec["roles"]
        and not (role == Role.CEO and name in PROPERTY_TOOLS | CRM_TOOLS)
    ]}


@router.post("/call")
def call_tool(payload: ToolCall, role: Role = Depends(principal)):
    _staging_only()
    try:
        spec = TOOLS.get(payload.tool)
        if spec is None or role not in spec["roles"]:
            raise HTTPException(403, "Tool not authorized for role")
        args = payload.arguments
        if payload.tool in PROPERTY_TOOLS | CRM_TOOLS | MONITOR_TOOLS and role != Role.CEO:
            if not payload.mission_id:
                raise HTTPException(403, "Use a granted manager mission")
            with session_scope() as db:
                mission, _ = machine_visible(db, payload.mission_id, role)
                if payload.tool in CRM_TOOLS:
                    contract = db.get(MissionContract, mission.id)
                    case = contract.details.get("customer_case_id") if contract else None
                    if not case or args.get("case_id", case) != case:
                        raise HTTPException(403, "Customer case outside mission scope")
                    args = {**args, "case_id": case}
                if payload.tool in MONITOR_TOOLS:
                    args = {**args, "mission_id": mission.id}
        elif role == Role.CEO and payload.tool in PROPERTY_TOOLS | CRM_TOOLS:
            raise HTTPException(403, "Use the assigned specialist identity")
        result = _dispatch(role, payload.tool, args)
    except HTTPException as error:
        if error.status_code in {403, 404}:
            with session_scope() as db:
                db.add(AdminAudit(owner_id=None, action="organization.gateway_denied",
                                  target="gateway", detail=json.dumps({
                                      "role": role.value, "status": error.status_code, "mission_id": payload.mission_id,
                                      "tool": payload.tool if payload.tool in TOOLS else "unknown"})))
        raise
    result_digest = hashlib.sha256(json.dumps(result, ensure_ascii=False, sort_keys=True,
                                              default=str).encode()).hexdigest()
    result_shape = sorted(result) if isinstance(result, dict) else type(result).__name__
    with session_scope() as db:
        db.add(AdminAudit(owner_id=None, action="organization.gateway_call", target=payload.tool,
                          detail=json.dumps({"role": role.value, "arguments": sorted(payload.arguments),
                                             "mission_id": payload.mission_id,
                                             "external_delivery": "disabled", "result_sha256": result_digest,
                                             "result_shape": result_shape}, sort_keys=True)))
    return {"tool": payload.tool, "role": role, "result": result,
            "audit": "organization.gateway_call", "environment": "staging"}
