"""Synthetic-only tools on the existing internal organization API."""
import os
import sqlite3
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException

from apps.web.central_customer_routes import invoke
from apps.web.org_core_routes import machine_visible, principal
from ai_chat.core.ai_chat_store import ChatStore
from core.dot_staging import (
    DotStagingCRM, FilingStagingSearch, PROPERTIES, SOURCE, StagingSearch, StagingVisit,
    filing_fixture, search,
)
from core.org_core import MissionContract, Role
from core.db import session_scope
from core.models import AdminAudit


def require_staging():
    if os.getenv("BOT_ENVIRONMENT") != "staging" or os.getenv("ADVISOR24_DOT_STAGING_TOOLS_ENABLED") != "1":
        raise HTTPException(404)


router = APIRouter(prefix="/api/internal/org/v1/dot-staging", include_in_schema=False,
                   dependencies=[Depends(require_staging)])
READERS = {Role.CEO, Role.FILING_MANAGER, Role.CUSTOMER_RELATIONS_MANAGER, Role.MARKETING_MANAGER,
           Role.SALES_MANAGER, Role.MARKET_RESEARCH_MANAGER, Role.MONITORING_MANAGER}
FILING_PILOT = "c143b6294a0d485194952b5a7fa88b11"


@router.post("/filing/{mission_id}/{operation}")
def filing_read(mission_id: str, operation: str, query: FilingStagingSearch | None = None,
                code: str | None = None, role: Role = Depends(principal)):
    if os.getenv("ADVISOR24_FILING_MCP_PILOT") != "1":
        raise HTTPException(404)
    if role != Role.FILING_MANAGER or mission_id != FILING_PILOT:
        raise HTTPException(403)
    with session_scope() as db:
        mission, manager = machine_visible(db, mission_id, role)
        contract = db.get(MissionContract, mission_id)
        if not contract or contract.details.get("reference") != "MT-REAL-FILING-01":
            raise HTTPException(404)
        if operation == "mission":
            result = {"id": mission.id, "title": mission.title, "objective": mission.brief,
                      "criteria": contract.details.get("acceptance_criteria"),
                      "status": mission.status, "revision": mission.revision, "data_scope": SOURCE,
                      "unsupported_filters": ["availability", "viewing_availability", "appraisal_amount"]}
        elif operation == "search":
            query = query or FilingStagingSearch()
            if query.dot_mission_id not in {None, mission_id}:
                raise HTTPException(403)
            page = invoke(search, query)
            result = {"items": page["properties"], "next_cursor": page["next_cursor"],
                      "has_more": page["next_cursor"] is not None, "total": page["total"],
                      "applied_filters": query.model_dump(exclude_none=True,
                           exclude={"limit", "cursor", "dot_mission_id"})}
        elif operation in {"property", "gallery"}:
            row = PROPERTIES.get(code or "")
            if row is None:
                raise HTTPException(404, "Use a synthetic catalog ID such as STG-P010")
            result = {"item": filing_fixture(row)} if operation == "property" else {"id": row["id"], "images": []}
        else:
            raise HTTPException(404)
        audit = AdminAudit(owner_id=manager["account_id"], action="organization.filing_mcp_read",
                           target=mission_id, detail=f"{role.value} {operation} HTTP 200")
        db.add(audit)
        db.flush()
        return {**result, "audit_id": audit.id, "source": SOURCE, "role": role.value,
                "data_as_of": max(row["updated_at"] for row in PROPERTIES.values())}


def run(role, allowed, operation, payload):
    if role not in allowed:
        raise HTTPException(403)
    path = os.getenv("AI_CHAT_DB_PATH")
    if not path or not Path(path).is_file():
        raise HTTPException(503, "Staging inbox database unavailable")
    try:
        crm = DotStagingCRM(ChatStore(path))
        return invoke(getattr(crm, operation), payload, f"dot-staging:{role}")
    except sqlite3.Error:
        raise HTTPException(503, "Staging inbox database unavailable") from None


@router.post("/properties/search")
def search_properties(payload: StagingSearch, role: Role = Depends(principal)):
    return run(role, READERS, "search_properties", payload)


@router.post("/visits")
def create_visit(payload: StagingVisit, role: Role = Depends(principal)):
    return run(role, {Role.CUSTOMER_RELATIONS_MANAGER}, "create_synthetic_visit", payload)
