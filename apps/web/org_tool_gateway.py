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
from apps.web.property_api_routes import _lookup_property, _normalize_code
from core.ai_chat_store import ChatStore
from core.central_customer import CentralCRM
from core.db import session_scope
from core.models import AdminAudit
from core.org_core import Role

router = APIRouter(prefix="/api/internal/org/v1/gateway", include_in_schema=False)

TOOLS: dict[str, dict[str, Any]] = {
    "get_property": {"roles": {Role.CEO, Role.FILING_MANAGER, Role.MARKET_RESEARCH_MANAGER}, "source": "Advisor24 property adapter", "mode": "read"},
    "get_property_gallery": {"roles": {Role.CEO, Role.FILING_MANAGER, Role.MARKET_RESEARCH_MANAGER}, "source": "Advisor24 property image adapter", "mode": "read"},
    "get_property_image": {"roles": {Role.CEO, Role.FILING_MANAGER, Role.MARKET_RESEARCH_MANAGER}, "source": "Advisor24 property image adapter", "mode": "read"},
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
    if tool == "get_property":
        return _property(args.get("code", ""))
    if tool == "get_property_gallery":
        result = _property(args.get("code", ""))
        return {**result, "gallery": result["data"].get("images", [])}
    if tool == "download_property_images":
        code = _normalize_code(args.get("code", ""))
        manifest = _image_module().download_property_images(code, bool(args.get("force_refresh", False)))
        return {"ok": True, "code": code, "source": spec["source"],
                "observed_at": datetime.now(timezone.utc).isoformat(),
                "image_count": manifest.get("image_count", 0),
                "images": [{k: item[k] for k in ("index", "public_url", "mime_type", "width", "height") if k in item}
                           for item in manifest.get("images", [])]}
    if tool == "get_property_image":
        code = _normalize_code(args.get("code", ""))
        index = args.get("index", 1)
        if type(index) is not int or not 1 <= index <= 20:
            raise HTTPException(422, "Image index must be between 1 and 20")
        result = _image_module().get_image_bytes(code, index)
        if not result:
            raise HTTPException(404, "Property image not found")
        data, mime, _ = result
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
