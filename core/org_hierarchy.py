"""Staging hierarchy metadata; no changes to mission execution or tenant ownership."""
import os
from uuid import uuid4

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, MetaData, String, Table, func, inspect, select

from core.org_core import Mission, Organization
from core.models import Owner

metadata = MetaData()
units = Table(
    "org_units", metadata,
    Column("id", String(32), primary_key=True),
    Column("organization_id", ForeignKey(Organization.__table__.c.id), nullable=False),
    Column("name", String(100), nullable=False),
    Column("active", Boolean, nullable=False, server_default="true"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)
members = Table(
    "org_members", metadata,
    Column("id", String(32), primary_key=True, default=lambda: uuid4().hex),
    Column("organization_id", ForeignKey(Organization.__table__.c.id), nullable=False),
    Column("account_id", Integer, ForeignKey(Owner.__table__.c.id), nullable=False),
    Column("unit_id", ForeignKey(units.c.id)),
    Column("manager_id", ForeignKey("org_members.id")),
    Column("display_name", String(160), nullable=False),
    Column("kind", String(16), nullable=False),
    Column("position", String(100), nullable=False),
    Column("active", Boolean, nullable=False, server_default="true"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)
mission_access = Table(
    "org_member_mission_access", metadata,
    Column("mission_id", ForeignKey(Mission.__table__.c.id), primary_key=True),
    Column("member_id", ForeignKey(members.c.id), nullable=False),
)

UNIT_NAMES = {
    "filing": "Filing", "customer-relations": "Customer Relations", "sales-crm": "Sales & CRM",
    "marketing-content": "Marketing & Content", "market-valuation": "Market Research & Valuation",
    "monitoring-reporting": "Monitoring & Reporting",
}


def membership_schema_available(db):
    if os.getenv("BOT_ENVIRONMENT") != "staging":
        return False
    return (os.getenv("ADVISOR24_ORG_HIERARCHY_ENABLED") == "1"
            or inspect(db.connection()).has_table(mission_access.name))


def legacy_missions(db, query):
    if membership_schema_available(db):
        return query.where(Mission.id.not_in(select(mission_access.c.mission_id)))
    return query


def member_scoped(db, mission_id):
    return membership_schema_available(db) and bool(db.scalar(
        select(mission_access.c.mission_id).where(mission_access.c.mission_id == mission_id)))
