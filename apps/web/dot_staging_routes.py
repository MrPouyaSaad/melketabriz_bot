"""Synthetic-only tools on the existing internal organization API."""
import os
import sqlite3
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException

from apps.web.central_customer_routes import invoke
from apps.web.org_core_routes import principal
from core.ai_chat_store import ChatStore
from core.dot_staging import DotStagingCRM, StagingSearch, StagingVisit
from core.org_core import Role


def require_staging():
    if os.getenv("BOT_ENVIRONMENT") != "staging" or os.getenv("ADVISOR24_DOT_STAGING_TOOLS_ENABLED") != "1":
        raise HTTPException(404)


router = APIRouter(prefix="/api/internal/org/v1/dot-staging", include_in_schema=False,
                   dependencies=[Depends(require_staging)])
READERS = {Role.CEO, Role.FILING_MANAGER, Role.CUSTOMER_RELATIONS_MANAGER, Role.MARKETING_MANAGER,
           Role.SALES_MANAGER, Role.MARKET_RESEARCH_MANAGER, Role.MONITORING_MANAGER}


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
