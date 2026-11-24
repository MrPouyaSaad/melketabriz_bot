"""Separate metadata: analytics migrations never touch runtime/Radar tables."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def now():
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Scope(Base):
    __tablename__ = "ai_source_scopes"
    __table_args__ = (UniqueConstraint("tenant_id", "fingerprint"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tenant_id: Mapped[int] = mapped_column(index=True)
    bot_id: Mapped[str] = mapped_column(String(80))
    source_id: Mapped[str] = mapped_column(String(120))
    source_version: Mapped[str] = mapped_column(String(120))
    fingerprint: Mapped[str] = mapped_column(String(64))
    config_json: Mapped[str] = mapped_column(Text)
    advertisement_count: Mapped[int] = mapped_column(default=0)
    snapshot_count: Mapped[int] = mapped_column(default=0)


class Budget(Base):
    __tablename__ = "ai_queue_budget"
    __table_args__ = (CheckConstraint("outstanding >= 0"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    outstanding: Mapped[int] = mapped_column(default=0)
    capacity: Mapped[int]


class SourceRate(Base):
    __tablename__ = "ai_source_rates"
    # Rate budget shared across tenants and workers for the same API host.
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    next_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Task(Base):
    __tablename__ = "ai_tasks"
    __table_args__ = (UniqueConstraint("scope_id", "submission_key", "code"),
                      Index("ix_ai_task_due", "status", "available_at"),
                      Index("ix_ai_task_scope_created", "scope_id", "created_at"),
                      CheckConstraint("attempts >= 0 AND max_attempts BETWEEN 1 AND 10"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    scope_id: Mapped[str] = mapped_column(ForeignKey("ai_source_scopes.id"))
    submission_key: Mapped[str] = mapped_column(String(64))
    code: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(24), default="pending")
    attempts: Mapped[int] = mapped_column(default=0)
    max_attempts: Mapped[int] = mapped_column(default=3)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_token: Mapped[str | None] = mapped_column(String(32), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    duration_ms: Mapped[int | None] = mapped_column(nullable=True)
    queue_lag_ms: Mapped[int | None] = mapped_column(nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)


class Slot(Base):
    __tablename__ = "ai_worker_slots"
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[str | None] = mapped_column(ForeignKey("ai_tasks.id"), nullable=True)
    token: Mapped[str | None] = mapped_column(String(32), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WorkerState(Base):
    __tablename__ = "ai_workers"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    state: Mapped[str] = mapped_column(String(24))
    active_tasks: Mapped[int]


class TaskEvent(Base):
    __tablename__ = "ai_task_events"
    __table_args__ = (Index("ix_ai_event_time_code", "created_at", "code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("ai_tasks.id",ondelete="CASCADE"),index=True)
    attempt: Mapped[int]
    code: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),default=now)
    duration_ms: Mapped[int | None] = mapped_column(nullable=True)


class Building(Base):
    __tablename__ = "ai_buildings"
    __table_args__ = (UniqueConstraint("scope_id", "source_identifier"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    scope_id: Mapped[str] = mapped_column(ForeignKey("ai_source_scopes.id"), index=True)
    source_identifier: Mapped[str | None] = mapped_column(String(160), nullable=True)
    verification: Mapped[str] = mapped_column(String(24), default="unknown")


class Unit(Base):
    __tablename__ = "ai_units"
    __table_args__ = (UniqueConstraint("scope_id", "source_identifier"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    scope_id: Mapped[str] = mapped_column(ForeignKey("ai_source_scopes.id"), index=True)
    building_id: Mapped[str | None] = mapped_column(ForeignKey("ai_buildings.id"), nullable=True)
    source_identifier: Mapped[str | None] = mapped_column(String(160), nullable=True)
    identity_state: Mapped[str] = mapped_column(String(24), default="provisional")


class Advertisement(Base):
    __tablename__ = "ai_advertisements"
    __table_args__ = (UniqueConstraint("scope_id", "code"), Index("ix_ai_ad_last_seen", "scope_id", "last_seen"))
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    scope_id: Mapped[str] = mapped_column(ForeignKey("ai_source_scopes.id"))
    code: Mapped[str] = mapped_column(String(32))
    unit_id: Mapped[str] = mapped_column(ForeignKey("ai_units.id"))
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    current_snapshot_id: Mapped[str | None] = mapped_column(String(32), nullable=True)


class Snapshot(Base):
    __tablename__ = "ai_snapshots"
    __table_args__ = (UniqueConstraint("advertisement_id", "revision"),
                      Index("ix_ai_snapshot_asof", "advertisement_id", "observed_at", "revision"),
                      Index("ix_ai_snapshot_match", "area", "neighborhood", "city", "floor"))
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    advertisement_id: Mapped[str] = mapped_column(ForeignKey("ai_advertisements.id"))
    revision: Mapped[int]
    fingerprint: Mapped[str] = mapped_column(String(64))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    source_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    extractor_version: Mapped[str] = mapped_column(String(40))
    asking_price: Mapped[Decimal | None] = mapped_column(Numeric(24, 4), nullable=True)
    price_unit: Mapped[str] = mapped_column(String(24), default="unknown")
    price_per_sqm: Mapped[Decimal | None] = mapped_column(Numeric(24, 4), nullable=True)
    area: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    floor: Mapped[int | None] = mapped_column(nullable=True)
    rooms: Mapped[int | None] = mapped_column(nullable=True)
    year: Mapped[int | None] = mapped_column(nullable=True)
    total_floors: Mapped[int | None] = mapped_column(nullable=True)
    units_per_floor: Mapped[int | None] = mapped_column(nullable=True)
    parking: Mapped[bool | None] = mapped_column(nullable=True)
    elevator: Mapped[bool | None] = mapped_column(nullable=True)
    city: Mapped[str | None] = mapped_column(String(200), nullable=True)
    neighborhood: Mapped[str | None] = mapped_column(String(200), nullable=True)
    availability: Mapped[str] = mapped_column(String(24), default="unknown")
    coverage: Mapped[Decimal] = mapped_column(Numeric(5, 4))
    minimized_raw_json: Mapped[str] = mapped_column(Text)


class FieldOrigin(Base):
    __tablename__ = "ai_field_origins"
    __table_args__ = (UniqueConstraint("snapshot_id", "field"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    snapshot_id: Mapped[str] = mapped_column(ForeignKey("ai_snapshots.id"), index=True)
    field: Mapped[str] = mapped_column(String(60))
    kind: Mapped[str] = mapped_column(String(32))
    state: Mapped[str] = mapped_column(String(32))
    path: Mapped[str] = mapped_column(String(160))
    value_json: Mapped[str] = mapped_column(Text)
    verification: Mapped[str] = mapped_column(String(24), default="unverified")
    evidence_reference: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), nullable=True)
    extractor_version: Mapped[str] = mapped_column(String(40))


class Change(Base):
    __tablename__ = "ai_snapshot_changes"
    __table_args__ = (UniqueConstraint("snapshot_id", "field"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    snapshot_id: Mapped[str] = mapped_column(ForeignKey("ai_snapshots.id"), index=True)
    field: Mapped[str] = mapped_column(String(60))
    change_type: Mapped[str] = mapped_column(String(32))
    before_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    after_json: Mapped[str] = mapped_column(Text)


class IdentityLink(Base):
    __tablename__ = "ai_identity_links"
    __table_args__ = (UniqueConstraint("left_ad_id", "right_ad_id", "relationship"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    left_ad_id: Mapped[str] = mapped_column(ForeignKey("ai_advertisements.id"), index=True)
    right_ad_id: Mapped[str] = mapped_column(ForeignKey("ai_advertisements.id"))
    relationship: Mapped[str] = mapped_column(String(40))
    evidence_json: Mapped[str] = mapped_column(Text)
    verification: Mapped[str] = mapped_column(String(24), default="unverified")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class LocationFeature(Base):
    __tablename__ = "ai_location_features"
    id: Mapped[int] = mapped_column(primary_key=True)
    scope_id: Mapped[str] = mapped_column(ForeignKey("ai_source_scopes.id"), index=True)
    neighborhood_key: Mapped[str] = mapped_column(String(200))
    feature: Mapped[str] = mapped_column(String(80))
    value: Mapped[Decimal] = mapped_column(Numeric(24, 6))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    evidence: Mapped[str] = mapped_column(Text)


class MarketSignal(Base):
    __tablename__ = "ai_market_signals"
    __table_args__ = (Index("ix_ai_signal_asof", "scope_id", "observed_at"), CheckConstraint("kind IN ('demand','supply')"))
    id: Mapped[int] = mapped_column(primary_key=True)
    scope_id: Mapped[str] = mapped_column(ForeignKey("ai_source_scopes.id"))
    kind: Mapped[str] = mapped_column(String(16))
    feature: Mapped[str] = mapped_column(String(80))
    value: Mapped[Decimal] = mapped_column(Numeric(24, 6))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    evidence: Mapped[str] = mapped_column(Text)
    access_class: Mapped[str] = mapped_column(String(24), default="tenant_private")


class Dataset(Base):
    __tablename__ = "ai_datasets"
    __table_args__ = (UniqueConstraint("scope_id", "version"), CheckConstraint("period_start <= period_end AND period_end <= knowledge_cutoff"))
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    scope_id: Mapped[str] = mapped_column(ForeignKey("ai_source_scopes.id"))
    version: Mapped[str] = mapped_column(String(64))
    feature_schema: Mapped[str] = mapped_column(String(64))
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    knowledge_cutoff: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    manifest_hash: Mapped[str] = mapped_column(String(64))


class DatasetMember(Base):
    __tablename__ = "ai_dataset_members"
    __table_args__ = (UniqueConstraint("dataset_id", "snapshot_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[str] = mapped_column(ForeignKey("ai_datasets.id"), index=True)
    snapshot_id: Mapped[str] = mapped_column(ForeignKey("ai_snapshots.id"))


class ModelVersion(Base):
    __tablename__ = "ai_model_versions"
    __table_args__ = (UniqueConstraint("scope_id", "name", "version"),CheckConstraint("training_start <= training_end"))
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    scope_id: Mapped[str] = mapped_column(ForeignKey("ai_source_scopes.id"))
    name: Mapped[str] = mapped_column(String(120))
    model_type: Mapped[str] = mapped_column(String(40))
    version: Mapped[str] = mapped_column(String(64))
    dataset_id: Mapped[str] = mapped_column(ForeignKey("ai_datasets.id"))
    feature_schema: Mapped[str] = mapped_column(String(64))
    training_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    training_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    artifact_reference: Mapped[str] = mapped_column(Text)
    artifact_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(24), default="registered")


class ModelMetric(Base):
    __tablename__ = "ai_model_metrics"
    __table_args__ = (UniqueConstraint("model_id", "name", "partition"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    model_id: Mapped[str] = mapped_column(ForeignKey("ai_model_versions.id"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    partition: Mapped[str] = mapped_column(String(32))
    value: Mapped[Decimal] = mapped_column(Numeric(24, 8))
    measured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),default=now)


class ModelDeployment(Base):
    __tablename__ = "ai_model_deployments"
    __table_args__ = (UniqueConstraint("scope_id", "prediction_type"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    scope_id: Mapped[str] = mapped_column(ForeignKey("ai_source_scopes.id"))
    prediction_type: Mapped[str] = mapped_column(String(48))
    champion_id: Mapped[str | None] = mapped_column(ForeignKey("ai_model_versions.id"), nullable=True)
    challenger_id: Mapped[str | None] = mapped_column(ForeignKey("ai_model_versions.id"), nullable=True)
    previous_champion_id: Mapped[str | None] = mapped_column(ForeignKey("ai_model_versions.id"), nullable=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    changed_by: Mapped[int]
    reason: Mapped[str] = mapped_column(Text)


class Prediction(Base):
    __tablename__ = "ai_predictions"
    __table_args__ = (CheckConstraint("horizon_days >= 0"),CheckConstraint("lower_bound IS NULL OR lower_bound <= value"),
                      CheckConstraint("upper_bound IS NULL OR upper_bound >= value"))
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    model_id: Mapped[str] = mapped_column(ForeignKey("ai_model_versions.id"), index=True)
    snapshot_id: Mapped[str] = mapped_column(ForeignKey("ai_snapshots.id"), index=True)
    prediction_type: Mapped[str] = mapped_column(String(48))
    predicted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    horizon_days: Mapped[int]
    value: Mapped[Decimal] = mapped_column(Numeric(24, 6))
    unit: Mapped[str] = mapped_column(String(24))
    lower_bound: Mapped[Decimal | None] = mapped_column(Numeric(24, 6), nullable=True)
    upper_bound: Mapped[Decimal | None] = mapped_column(Numeric(24, 6), nullable=True)
    uncertainty_method: Mapped[str | None] = mapped_column(String(80), nullable=True)


class Outcome(Base):
    __tablename__ = "ai_outcomes"
    __table_args__ = (CheckConstraint("origin_kind IN ('verified_external','human_evidence')"),
                      CheckConstraint("verification IN ('unknown','reported','verified','rejected')"),
                      CheckConstraint("length(source_reference) > 0"),
                      Index("ix_ai_outcome_asof", "advertisement_id", "recorded_at"))
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    advertisement_id: Mapped[str] = mapped_column(ForeignKey("ai_advertisements.id"))
    kind: Mapped[str] = mapped_column(String(40))
    amount: Mapped[Decimal | None] = mapped_column(Numeric(24, 6), nullable=True)
    unit: Mapped[str | None] = mapped_column(String(24), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    origin_kind: Mapped[str] = mapped_column(String(32))
    source_reference: Mapped[str] = mapped_column(Text)
    verification: Mapped[str] = mapped_column(String(24))
    verified_by: Mapped[int | None] = mapped_column(nullable=True)


class Feedback(Base):
    __tablename__ = "ai_prediction_feedback"
    __table_args__ = (UniqueConstraint("prediction_id", "outcome_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    prediction_id: Mapped[str] = mapped_column(ForeignKey("ai_predictions.id"), index=True)
    outcome_id: Mapped[str] = mapped_column(ForeignKey("ai_outcomes.id"))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    provenance: Mapped[str] = mapped_column(Text)


class Exposure(Base):
    __tablename__ = "ai_prediction_exposures"
    id: Mapped[int] = mapped_column(primary_key=True)
    prediction_id: Mapped[str] = mapped_column(ForeignKey("ai_predictions.id"), index=True)
    actor_id: Mapped[int]
    action: Mapped[str] = mapped_column(String(40))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    evidence: Mapped[str] = mapped_column(Text)


class ModelDeploymentEvent(Base):
    __tablename__ = "ai_model_deployment_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    scope_id: Mapped[str] = mapped_column(ForeignKey("ai_source_scopes.id"),index=True)
    prediction_type: Mapped[str] = mapped_column(String(48))
    previous_model_id: Mapped[str | None] = mapped_column(ForeignKey("ai_model_versions.id"),nullable=True)
    next_model_id: Mapped[str | None] = mapped_column(ForeignKey("ai_model_versions.id"),nullable=True)
    actor_id: Mapped[int]
    reason: Mapped[str] = mapped_column(Text)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),default=now)


class ComparableLink(Base):
    __tablename__ = "ai_comparable_links"
    __table_args__ = (UniqueConstraint("subject_snapshot_id","comparable_snapshot_id","method"),
                      CheckConstraint("subject_snapshot_id <> comparable_snapshot_id"))
    id: Mapped[int] = mapped_column(primary_key=True)
    subject_snapshot_id: Mapped[str] = mapped_column(ForeignKey("ai_snapshots.id"),index=True)
    comparable_snapshot_id: Mapped[str] = mapped_column(ForeignKey("ai_snapshots.id"))
    method: Mapped[str] = mapped_column(String(80))
    model_id: Mapped[str | None] = mapped_column(ForeignKey("ai_model_versions.id"),nullable=True)
    relevance: Mapped[Decimal | None] = mapped_column(Numeric(5,4),nullable=True)
    evidence: Mapped[str] = mapped_column(Text)
    verification: Mapped[str] = mapped_column(String(24),default="unknown")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),default=now)


class ExtractedFeature(Base):
    __tablename__ = "ai_extracted_features"
    __table_args__ = (UniqueConstraint("snapshot_id","field","extractor_version","evidence_hash"),
                      CheckConstraint("modality IN ('text','image')"),
                      CheckConstraint("confidence IS NULL OR (confidence >= 0 AND confidence <= 1)"))
    id: Mapped[int] = mapped_column(primary_key=True)
    snapshot_id: Mapped[str] = mapped_column(ForeignKey("ai_snapshots.id"),index=True)
    field: Mapped[str] = mapped_column(String(80))
    modality: Mapped[str] = mapped_column(String(16))
    value_text: Mapped[str | None] = mapped_column(Text,nullable=True)
    value_numeric: Mapped[Decimal | None] = mapped_column(Numeric(24,6),nullable=True)
    extractor_version: Mapped[str] = mapped_column(String(80))
    model_id: Mapped[str | None] = mapped_column(ForeignKey("ai_model_versions.id"),nullable=True)
    evidence_reference: Mapped[str] = mapped_column(Text)
    evidence_hash: Mapped[str] = mapped_column(String(64))
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5,4),nullable=True)
    validation_state: Mapped[str] = mapped_column(String(24),default="unverified")
    extracted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),default=now)
