"""Additive radar tables. Revisions, evidence, decisions and rules are append-only."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base
from .models import utcnow


class GoldenRule(Base):
    __tablename__ = "golden_rules"
    __table_args__ = (UniqueConstraint("tenant_id", "version"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    version: Mapped[int]
    config_json: Mapped[str] = mapped_column(Text)
    actor_id: Mapped[int] = mapped_column(ForeignKey("owners.id"))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GoldenProperty(Base):
    __tablename__ = "golden_properties"
    __table_args__ = (UniqueConstraint("tenant_id", "code"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    code: Mapped[str] = mapped_column(String(32))
    version: Mapped[int] = mapped_column(default=1)


class GoldenEvaluation(Base):
    __tablename__ = "golden_evaluations"
    __table_args__ = (UniqueConstraint("property_id", "version"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    property_id: Mapped[str] = mapped_column(ForeignKey("golden_properties.id"), index=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    version: Mapped[int]
    rule_version: Mapped[int]
    snapshot_json: Mapped[str] = mapped_column(Text)
    actor_id: Mapped[int] = mapped_column(ForeignKey("owners.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GoldenFactor(Base):
    __tablename__ = "golden_factors"
    __table_args__ = (UniqueConstraint("evaluation_id", "key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    evaluation_id: Mapped[str] = mapped_column(ForeignKey("golden_evaluations.id"), index=True)
    key: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(40))
    verification: Mapped[str] = mapped_column(String(30))
    explanation: Mapped[str] = mapped_column(Text)
    actor_id: Mapped[int] = mapped_column(ForeignKey("owners.id"))
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GoldenEvidence(Base):
    __tablename__ = "golden_evidence"
    id: Mapped[int] = mapped_column(primary_key=True)
    evaluation_id: Mapped[str] = mapped_column(ForeignKey("golden_evaluations.id"), index=True)
    factor_key: Mapped[str] = mapped_column(String(30))
    source: Mapped[str] = mapped_column(String(40))
    reference: Mapped[str] = mapped_column(Text)
    observed_at: Mapped[str] = mapped_column(String(40))
    notes: Mapped[str] = mapped_column(Text)


class GoldenDecision(Base):
    __tablename__ = "golden_decisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    evaluation_id: Mapped[str] = mapped_column(ForeignKey("golden_evaluations.id"), index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey("owners.id"))
    action: Mapped[str] = mapped_column(String(30))
    previous_class: Mapped[str | None] = mapped_column(String(40), nullable=True)
    classification: Mapped[str | None] = mapped_column(String(40), nullable=True)
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


TABLES = (GoldenRule, GoldenProperty, GoldenEvaluation, GoldenFactor, GoldenEvidence, GoldenDecision)
