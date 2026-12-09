"""Staging Dot Console views and member-scoped access."""
import json
import os
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import insert, select, update

from apps.web import dot_console
from core import security
from core.db import session_scope
from core.models import AdminAudit, Owner
from core.org_core import Mission, ORG_ID, Organization
from core.org_hierarchy import UNIT_NAMES, members, mission_access, units

router = APIRouter(prefix="/dot-console/organization", route_class=dot_console.ConsoleRoute,
                   include_in_schema=False)


def actor(request, db, *, write=False, ceo_only=False):
    if os.getenv("ADVISOR24_ORG_HIERARCHY_ENABLED") != "1":
        raise HTTPException(404)
    session = security.read_session(request.cookies.get(dot_console.COOKIE))
    if not session or session["role"] not in {"dot_ceo", "dot_member"}:
        raise HTTPException(401)
    row = db.execute(select(members).where(members.c.organization_id == ORG_ID,
                    members.c.account_id == session["owner_id"], members.c.active.is_(True))).mappings().one_or_none()
    if not row or (row["kind"] == "ceo") != (session["role"] == "dot_ceo"):
        raise HTTPException(403)
    request.state.dot_actor = session["owner_id"]
    if (write or ceo_only) and row["kind"] != "ceo":
        raise HTTPException(403)
    if row["kind"] == "ceo":
        request.state.dot_session_ref = dot_console._session_audit_ref(request.cookies[dot_console.COOKIE])
    if write:
        dot_console.same_origin(request)
        db.execute(select(Organization.id).where(Organization.id == ORG_ID).with_for_update()).scalar_one()
    return row


def member_in_org(db, member_id):
    row = db.execute(select(members).where(members.c.id == member_id,
                    members.c.organization_id == ORG_ID)).mappings().one_or_none()
    if row is None:
        raise HTTPException(404)
    return row


def hierarchy_audit(db, by, action, target, **detail):
    db.add(AdminAudit(owner_id=by["account_id"], action=f"organization.{action}", target=target,
                      detail=json.dumps(detail, sort_keys=True)))


class AddMember(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    account_id: int = Field(gt=0, strict=True)
    display_name: str = Field(min_length=1, max_length=160)
    kind: Literal["manager", "specialist"]
    unit_id: str = Field(min_length=1, max_length=32)
    position: str = Field(min_length=1, max_length=100)
    manager_id: str = Field(pattern=r"^[a-f0-9]{32}$")


class ChangeManager(BaseModel):
    model_config = ConfigDict(extra="forbid")
    manager_id: str = Field(pattern=r"^[a-f0-9]{32}$")


class UpdateUnit(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    active: bool = Field(strict=True)


@router.get("/eligible-accounts")
def eligible_accounts(request: Request):
    with session_scope() as db:
        actor(request, db, ceo_only=True)
        assigned_accounts = select(members.c.account_id)
        rows = db.execute(select(Owner.id, Owner.username, Owner.display_name)
                          .where(Owner.role == "dot_member", Owner.is_active.is_(True),
                                 Owner.id.not_in(assigned_accounts))
                          .order_by(Owner.username).limit(100)).mappings()
        return {"items": [dict(row) for row in rows]}


@router.post("/units/initialize")
def initialize_units(request: Request):
    with session_scope() as db:
        me = actor(request, db, write=True)
        existing = set(db.scalars(select(units.c.id).where(units.c.organization_id == ORG_ID)))
        created = []
        for unit_id, name in UNIT_NAMES.items():
            if unit_id in existing:
                continue
            db.execute(insert(units).values(id=unit_id, organization_id=ORG_ID, name=name, active=True))
            hierarchy_audit(db, me, "unit_created", unit_id, name=name)
            created.append(unit_id)
        return {"created": created}


@router.put("/units/{unit_id}")
def update_unit(request: Request, unit_id: str, payload: UpdateUnit):
    with session_scope() as db:
        me = actor(request, db, write=True)
        row = db.execute(select(units).where(units.c.id == unit_id,
                         units.c.organization_id == ORG_ID)).mappings().one_or_none()
        if not row:
            raise HTTPException(404)
        if not payload.active and db.scalar(select(members.c.id).where(
                members.c.organization_id == ORG_ID, members.c.unit_id == unit_id,
                members.c.active.is_(True)).limit(1)):
            raise HTTPException(409, "Deactivate active unit members first")
        if db.scalar(select(units.c.id).where(units.c.organization_id == ORG_ID,
                    units.c.name == payload.name, units.c.id != unit_id)):
            raise HTTPException(409, "Unit name already exists")
        changes = payload.model_dump()
        old = {key: row[key] for key in changes}
        if changes != old:
            db.execute(update(units).where(units.c.id == unit_id).values(**changes))
            hierarchy_audit(db, me, "unit_updated", unit_id, before=old, after=changes)
        return {**row, **changes}


def view_member(row):
    return {key: row[key] for key in ("id", "display_name", "kind", "position", "unit_id",
                                      "manager_id", "active", "created_at")}


@router.get("")
def organization_page(request: Request):
    with session_scope() as db:
        actor(request, db)
    return FileResponse(Path(__file__).parent / "templates" / "dot_organization.html",
                        headers={"Content-Security-Policy": "default-src 'none'; script-src 'self'; "
                                 "style-src 'self'; connect-src 'self'; frame-ancestors 'none'; form-action 'none'"})


@router.get("/chart")
def chart(request: Request, unit_id: str | None = None):
    with session_scope() as db:
        me = actor(request, db)
        if me["kind"] != "ceo" and unit_id and unit_id != me["unit_id"]:
            raise HTTPException(403)
        unit_query = select(units).where(units.c.organization_id == ORG_ID)
        people_query = select(members).where(members.c.organization_id == ORG_ID)
        scope = unit_id if me["kind"] == "ceo" else me["unit_id"]
        if scope:
            unit_query = unit_query.where(units.c.id == scope)
            people_query = people_query.where(members.c.unit_id == scope)
        if me["kind"] == "manager":
            people_query = people_query.where((members.c.id == me["id"]) | (members.c.manager_id == me["id"]))
        elif me["kind"] == "specialist":
            people_query = people_query.where(members.c.id == me["id"])
        people = db.execute(people_query.order_by(members.c.display_name)).mappings().all()
        leads = {row["unit_id"]: row["id"] for row in people if row["kind"] == "manager" and row["active"]}
        departments = [{**row, "manager_id": leads.get(row["id"])}
                       for row in db.execute(unit_query.order_by(units.c.name)).mappings()]
        return {"viewer": view_member(me), "units": departments, "members": [view_member(row) for row in people]}


def validate_manager(db, target, kind, unit_id):
    manager = member_in_org(db, target)
    expected = "ceo" if kind == "manager" else "manager"
    if not manager["active"] or manager["kind"] != expected or (
            expected == "manager" and manager["unit_id"] != unit_id):
        raise HTTPException(422, "Invalid reporting relationship")
    return manager


@router.post("/members", status_code=201)
def add_member(request: Request, payload: AddMember):
    with session_scope() as db:
        me = actor(request, db, write=True)
        account = db.get(Owner, payload.account_id)
        if not account or not account.is_active or account.role != "dot_member":
            raise HTTPException(422, "Existing restricted Staging account required")
        if db.scalar(select(members.c.id).where(members.c.account_id == account.id)):
            raise HTTPException(409, "Account already registered")
        if not db.scalar(select(units.c.id).where(units.c.id == payload.unit_id, units.c.active.is_(True),
                                                 units.c.organization_id == ORG_ID)):
            raise HTTPException(404)
        validate_manager(db, payload.manager_id, payload.kind, payload.unit_id)
        if payload.kind == "manager" and db.scalar(select(members.c.id).where(
                members.c.unit_id == payload.unit_id, members.c.kind == "manager", members.c.active.is_(True))):
            raise HTTPException(409, "Unit already has an active manager")
        row = db.execute(insert(members).values(organization_id=ORG_ID, **payload.model_dump())
                         .returning(*members.c)).mappings().one()
        hierarchy_audit(db, me, "member_added", row["id"], kind=row["kind"], unit=row["unit_id"],
                        manager=row["manager_id"])
        return view_member(row)


@router.post("/members/{member_id}/manager")
def change_manager(request: Request, member_id: str, payload: ChangeManager):
    with session_scope() as db:
        me = actor(request, db, write=True)
        row = member_in_org(db, member_id)
        target = member_in_org(db, payload.manager_id)
        if row["kind"] == "ceo" or not row["active"] or row["id"] == target["id"]:
            raise HTTPException(422, "Invalid reporting relationship")
        unit_id = target["unit_id"] if row["kind"] == "specialist" else row["unit_id"]
        validate_manager(db, target["id"], row["kind"], unit_id)
        if unit_id != row["unit_id"] and db.scalar(select(mission_access.c.mission_id).where(
                mission_access.c.member_id == member_id).limit(1)):
            raise HTTPException(409, "Clear existing mission access before moving units")
        db.execute(update(members).where(members.c.id == member_id)
                   .values(manager_id=target["id"], unit_id=unit_id))
        hierarchy_audit(db, me, "manager_changed", member_id, before=row["manager_id"], after=target["id"],
                        old_unit=row["unit_id"], new_unit=unit_id)
        return view_member(member_in_org(db, member_id))


@router.post("/members/{member_id}/deactivate")
def deactivate(request: Request, member_id: str):
    with session_scope() as db:
        me = actor(request, db, write=True)
        row = member_in_org(db, member_id)
        if row["kind"] == "ceo" or db.scalar(select(members.c.id).where(
                members.c.manager_id == member_id, members.c.active.is_(True)).limit(1)):
            raise HTTPException(409, "CEO or member with active reports cannot be deactivated")
        if row["active"]:
            db.execute(update(members).where(members.c.id == member_id).values(active=False))
            hierarchy_audit(db, me, "member_deactivated", member_id)
        return {"active": False}


@router.get("/missions/{mission_id}")
def member_mission(request: Request, mission_id: str):
    with session_scope() as db:
        me = actor(request, db)
        row = db.get(Mission, mission_id)
        grant = db.scalar(select(mission_access.c.member_id).where(mission_access.c.mission_id == mission_id))
        if not row or row.organization_id != ORG_ID or not grant:
            raise HTTPException(404)
        target = member_in_org(db, grant)
        allowed = me["kind"] == "ceo" or (target["active"] and me["unit_id"] == target["unit_id"] and (
            me["id"] == target["id"] or (me["kind"] == "manager" and target["manager_id"] == me["id"])))
        if not allowed:
            raise HTTPException(404)
        return {"id": row.id, "title": row.title, "status": row.status, "revision": row.revision}
