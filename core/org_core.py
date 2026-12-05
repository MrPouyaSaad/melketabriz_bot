"""Private single-organization mission storage; explicitly migrated."""
from datetime import datetime
from enum import StrEnum
from uuid import uuid4

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from core.models import Owner, utcnow


ORG_ID = "melketabriz"


class Role(StrEnum):
    CEO = "CEO"
    FILING_MANAGER = "FILING_MANAGER"
    MARKETING_MANAGER = "MARKETING_MANAGER"
    CUSTOMER_RELATIONS_MANAGER = "CUSTOMER_RELATIONS_MANAGER"
    SALES_MANAGER = "SALES_MANAGER"
    MARKET_RESEARCH_MANAGER = "MARKET_RESEARCH_MANAGER"
    MONITORING_MANAGER = "MONITORING_MANAGER"


class OrgBase(DeclarativeBase):
    pass


class Organization(OrgBase):
    __tablename__ = "org_identity"
    __table_args__ = (CheckConstraint("id = 'melketabriz'"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey(Owner.__table__.c.id))


class Mission(OrgBase):
    __tablename__ = "org_missions"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid4().hex)
    organization_id: Mapped[str] = mapped_column(ForeignKey(Organization.id), index=True)
    assignee: Mapped[str] = mapped_column(String(32), index=True)
    title: Mapped[str] = mapped_column(String(160))
    brief: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="queued")
    revision: Mapped[int] = mapped_column(default=1)


class FilingBrief(OrgBase):
    __tablename__ = "org_filing_briefs"
    mission_id: Mapped[str] = mapped_column(ForeignKey(Mission.id), primary_key=True)
    details: Mapped[dict] = mapped_column(JSON)


class MissionContract(OrgBase):
    __tablename__ = "org_mission_contracts"
    __table_args__ = (UniqueConstraint("actor", "request_key"),)
    mission_id: Mapped[str] = mapped_column(ForeignKey(Mission.id), primary_key=True)
    actor: Mapped[str] = mapped_column(String(32))
    request_key: Mapped[str] = mapped_column(String(80))
    fingerprint: Mapped[str] = mapped_column(String(64))
    details: Mapped[dict] = mapped_column(JSON)


class MissionEvent(OrgBase):
    __tablename__ = "org_mission_events"
    __table_args__ = (UniqueConstraint("mission_id", "revision"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    mission_id: Mapped[str] = mapped_column(ForeignKey(Mission.id), index=True)
    revision: Mapped[int]
    actor: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(20))
    report: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class MarketingAnalysis(OrgBase):
    __tablename__ = "org_marketing_analyses"
    mission_id: Mapped[str] = mapped_column(ForeignKey(Mission.id), primary_key=True)
    snapshot: Mapped[dict] = mapped_column(JSON)


class MissionAssessment(OrgBase):
    __tablename__ = "org_mission_assessments"
    mission_id: Mapped[str] = mapped_column(ForeignKey(Mission.id), primary_key=True)
    revision: Mapped[int] = mapped_column(primary_key=True)
    quality: Mapped[int]
    criteria_met: Mapped[bool]


class ExecutiveDecision(OrgBase):
    __tablename__ = "org_executive_decisions"
    __table_args__ = (UniqueConstraint("run_id", "request_key"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid4().hex)
    run_id: Mapped[str] = mapped_column(ForeignKey(Mission.id), index=True)
    request_key: Mapped[str] = mapped_column(String(80))
    proposal: Mapped[dict] = mapped_column(JSON)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey(Owner.__table__.c.id))
    approved: Mapped[bool | None]
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ExecutiveCycle(OrgBase):
    __tablename__ = "org_executive_cycles"
    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    config: Mapped[dict] = mapped_column(JSON)
    run_id: Mapped[str | None] = mapped_column(ForeignKey(Mission.id))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    fence: Mapped[int] = mapped_column(default=0)
    next_at: Mapped[float] = mapped_column(index=True)
    lease_until: Mapped[float] = mapped_column(default=0)
    last_error: Mapped[str | None] = mapped_column(String(80))
    report: Mapped[dict | None] = mapped_column(JSON)


class AutomationDecision(OrgBase):
    __tablename__ = "org_automation_decisions"
    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey(Mission.id), index=True)
    details: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


def migrate_org_core(engine):
    """Add only organization tables. Seed an unbound identity, never an owner."""
    from sqlalchemy.orm import Session

    OrgBase.metadata.create_all(engine)
    with Session(engine) as db, db.begin():
        if db.get(Organization, ORG_ID) is None:
            db.add(Organization(id=ORG_ID))
