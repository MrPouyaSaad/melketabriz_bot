"""Separate metadata for the Divar collector.

These tables never touch the runtime, bot, CRM or pricing tables. The module
owns its own ``Base`` so its migrations and ``create_all`` calls stay isolated
from ``core.models``. All timestamps are timezone-aware UTC.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, Numeric,
    String, Text, UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class DivarCrawlJob(Base):
    __tablename__ = "divar_crawl_jobs"
    __table_args__ = (
        UniqueConstraint("submission_key"),
        Index("ix_divar_job_status_created", "status", "created_at"),
        Index("ix_divar_job_fingerprint", "query_fingerprint"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    submission_key: Mapped[str] = mapped_column(String(64))
    query_fingerprint: Mapped[str] = mapped_column(String(64))
    search_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    search_url: Mapped[str] = mapped_column(Text)
    city_slug: Mapped[str] = mapped_column(String(80), default="tabriz")
    category_slug: Mapped[str] = mapped_column(String(120), default="buy-apartment")
    query_text: Mapped[str] = mapped_column(String(200), default="")
    bbox_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="queued", index=True)
    stop_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    policy_version: Mapped[str] = mapped_column(String(40))
    parser_version: Mapped[str] = mapped_column(String(40))
    max_pages: Mapped[int] = mapped_column(Integer, default=1)
    max_posts: Mapped[int] = mapped_column(Integer, default=0)
    max_runtime_seconds: Mapped[int] = mapped_column(Integer, default=0)
    detail_fetch_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    pages_seen: Mapped[int] = mapped_column(Integer, default=0)
    cards_seen: Mapped[int] = mapped_column(Integer, default=0)
    new_posts: Mapped[int] = mapped_column(Integer, default=0)
    details_fetched: Mapped[int] = mapped_column(Integer, default=0)
    errors_count: Mapped[int] = mapped_column(Integer, default=0)
    lease_token: Mapped[str | None] = mapped_column(String(32), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    checkpoint_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class DivarCrawlPage(Base):
    __tablename__ = "divar_crawl_pages"
    __table_args__ = (
        UniqueConstraint("job_id", "page_sequence"),
        Index("ix_divar_page_job", "job_id", "page_sequence"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("divar_crawl_jobs.id"), index=True)
    page_sequence: Mapped[int] = mapped_column(Integer)
    page_url: Mapped[str] = mapped_column(Text)
    cursor_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    response_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content_type: Mapped[str | None] = mapped_column(String(120), nullable=True)
    cards_count: Mapped[int] = mapped_column(Integer, default=0)
    new_cards_count: Mapped[int] = mapped_column(Integer, default=0)
    page_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    parse_status: Mapped[str] = mapped_column(String(24), default="pending")
    error_code: Mapped[str | None] = mapped_column(String(40), nullable=True)


class DivarPost(Base):
    __tablename__ = "divar_posts"
    __table_args__ = (
        Index("ix_divar_post_first_seen", "first_seen_at"),
        Index("ix_divar_post_last_seen", "last_seen_at"),
        Index("ix_divar_post_validation", "validation_status"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    source_post_id: Mapped[str] = mapped_column(String(64), unique=True)
    canonical_url: Mapped[str] = mapped_column(Text)
    title_raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    title_normalized: Mapped[str | None] = mapped_column(Text, nullable=True)
    price_text_raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    price_amount_normalized: Mapped[Decimal | None] = mapped_column(Numeric(24, 4), nullable=True)
    price_unit: Mapped[str] = mapped_column(String(24), default="unknown")
    area_sqm: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    build_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rooms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    floor: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_floors: Mapped[int | None] = mapped_column(Integer, nullable=True)
    parking_status: Mapped[str] = mapped_column(String(16), default="UNKNOWN")
    elevator_status: Mapped[str] = mapped_column(String(16), default="UNKNOWN")
    storage_status: Mapped[str] = mapped_column(String(16), default="UNKNOWN")
    balcony_status: Mapped[str] = mapped_column(String(16), default="UNKNOWN")
    description_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    location_text_raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    location_candidate: Mapped[str | None] = mapped_column(String(200), nullable=True)
    location_confidence: Mapped[str | None] = mapped_column(String(24), nullable=True)
    published_at_source: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at_source: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    detail_status: Mapped[str] = mapped_column(String(24), default="pending")
    validation_status: Mapped[str] = mapped_column(String(24), default="unverified")
    parser_version: Mapped[str] = mapped_column(String(40))
    raw_fields_json: Mapped[str | None] = mapped_column(Text, nullable=True)


class DivarPostObservation(Base):
    __tablename__ = "divar_post_observations"
    __table_args__ = (
        Index("ix_divar_observation_post", "post_id", "observed_at"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    post_id: Mapped[str] = mapped_column(ForeignKey("divar_posts.id"), index=True)
    source_post_id: Mapped[str] = mapped_column(String(64), index=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    price_raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    price_normalized: Mapped[Decimal | None] = mapped_column(Numeric(24, 4), nullable=True)
    title_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    detail_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    availability_status: Mapped[str] = mapped_column(String(24), default="unknown")
    crawl_job_id: Mapped[str | None] = mapped_column(ForeignKey("divar_crawl_jobs.id"), nullable=True)


class DivarCrawlError(Base):
    __tablename__ = "divar_crawl_errors"
    __table_args__ = (
        Index("ix_divar_error_job", "job_id", "occurred_at"),
        Index("ix_divar_error_code", "error_code"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    job_id: Mapped[str | None] = mapped_column(ForeignKey("divar_crawl_jobs.id"), nullable=True, index=True)
    post_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    stage: Mapped[str] = mapped_column(String(40))
    error_code: Mapped[str] = mapped_column(String(40))
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    message_sanitized: Mapped[str] = mapped_column(Text, default="")
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class DivarQueueTask(Base):
    __tablename__ = "divar_queue_tasks"
    __table_args__ = (
        UniqueConstraint("job_id", "kind"),
        Index("ix_divar_task_due", "status", "available_at"),
        CheckConstraint("attempts >= 0 AND max_attempts BETWEEN 1 AND 10"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("divar_crawl_jobs.id"), index=True)
    kind: Mapped[str] = mapped_column(String(24), default="search_pages")
    status: Mapped[str] = mapped_column(String(24), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_token: Mapped[str | None] = mapped_column(String(32), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    checkpoint_json: Mapped[str | None] = mapped_column(Text, nullable=True)


class DivarWorkerSlot(Base):
    __tablename__ = "divar_worker_slots"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[str | None] = mapped_column(ForeignKey("divar_queue_tasks.id"), nullable=True)
    token: Mapped[str | None] = mapped_column(String(32), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DivarSourceRate(Base):
    __tablename__ = "divar_source_rates"
    # Rate budget shared across jobs and workers for the same Divar host.
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    next_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class DivarWorker(Base):
    __tablename__ = "divar_workers"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    state: Mapped[str] = mapped_column(String(24))
    active_tasks: Mapped[int] = mapped_column(Integer, default=0)


class DivarSearch(Base):
    """A named, independently managed public search definition (Phase D).

    Stores only public listing filters; it never holds private contact data.
    Jobs reference a search via ``DivarCrawlJob.search_id``.
    """
    __tablename__ = "divar_searches"
    __table_args__ = (
        Index("ix_divar_search_active", "is_active", "updated_at"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    city_slug: Mapped[str] = mapped_column(String(80), default="tabriz")
    category_slug: Mapped[str] = mapped_column(String(120), default="buy-apartment")
    query_text: Mapped[str] = mapped_column(String(200), default="")
    deal: Mapped[str | None] = mapped_column(String(16), nullable=True)
    min_area: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_area: Mapped[int | None] = mapped_column(Integer, nullable=True)
    min_price: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_price: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rooms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    build_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bbox_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    search_url: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    discovered_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class DivarSetting(Base):
    """Admin-tunable crawler settings (Phase D), additive key/value store.

    Source-security limits (live fetch, allowed hosts, rate floors) are NOT
    stored here and can never be relaxed from the panel.
    """
    __tablename__ = "divar_settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)