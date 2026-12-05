"""Central, role-scoped gateway for existing Advisor24 tools (Staging only)."""
from __future__ import annotations

import base64
import json
import os
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from apps.web.org_core_routes import principal
from apps.web.org_core_routes import (CreateMission, DelegationRequest, FilingReport, FilingReview,
                                      Progress, create_mission, delegate_to_specialist,
                                      machine_filing_properties, machine_filing_report,
                                      machine_mission, machine_missions, machine_progress,
                                      read_mission, review_filing_report, ceo_member_mission,
                                      ceo_all_missions)
from apps.web.property_api_routes import _lookup_property, _normalize_code, _public_property
from core.ai_chat_store import ChatStore
from core.central_customer import CentralCRM
from core.db import session_scope
from core.models import AdminAudit
from core.org_core import Role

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
}


class ToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool: str = Field(min_length=1, max_length=80)
    arguments: dict[str, Any] = Field(default_factory=dict)


def _staging_only():
    if os.getenv("BOT_ENVIRONMENT") != "staging" or os.getenv("ADVISOR24_ORG_CORE_ENABLED") != "1":
        raise HTTPException(404)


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
    result = fetch_properties(source_filters, page=page, limit=limit)
    if result.get("source_unavailable") or result.get("status") is not True:
        raise HTTPException(503, "Advisor24 property source unavailable")
    rows = [_public_property(parse_property(row)) for row in result.get("list", []) if isinstance(row, dict)]
    return {"ok": True, "items": rows, "count": len(rows),
            "pagination": result.get("pagination", {}),
            "source": "Advisor24 bot property search adapter",
            "observed_at": datetime.now(timezone.utc).isoformat()}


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
        return {"items": crm.cases(), "source": spec["source"], "observed_at": datetime.now(timezone.utc).isoformat()}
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
    ]}


@router.post("/call")
def call_tool(payload: ToolCall, role: Role = Depends(principal)):
    _staging_only()
    result = _dispatch(role, payload.tool, payload.arguments)
    with session_scope() as db:
        db.add(AdminAudit(owner_id=None, action="organization.gateway_call", target=payload.tool,
                          detail=json.dumps({"role": role.value, "arguments": sorted(payload.arguments),
                                             "external_delivery": "disabled"}, sort_keys=True)))
    return {"tool": payload.tool, "role": role, "result": result,
            "audit": "organization.gateway_call", "environment": "staging"}
