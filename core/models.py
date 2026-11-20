from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Owner(Base):
    __tablename__ = "owners"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(200), default="")
    password_hash: Mapped[str] = mapped_column(String(300))
    role: Mapped[str] = mapped_column(String(30), default="owner", index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    tenants: Mapped[list["Tenant"]] = relationship(back_populates="owner")


class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(200))
    bot_type: Mapped[str] = mapped_column(String(20), default="advisor", server_default="advisor", index=True)
    environment: Mapped[str] = mapped_column(String(20), default="production", server_default="production", index=True)
    execution_mode: Mapped[str] = mapped_column(String(20), default="central", server_default="central", index=True)
    status: Mapped[str] = mapped_column(String(40), default="pending_token", index=True)
    token_ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    config_json: Mapped[str] = mapped_column(Text, default="{}")
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("owners.id"), nullable=True, index=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    owner: Mapped[Owner | None] = relationship(back_populates="tenants")


class BaleBotIdentity(Base):
    __tablename__ = "bale_bot_identities"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), unique=True, index=True)
    bale_bot_id: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    username: Mapped[str] = mapped_column(String(160), default="")
    display_name: Mapped[str] = mapped_column(String(200), default="")
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ReporterBot(Base):
    """The platform-level reporter bot; deliberately not a customer Tenant."""
    __tablename__ = "reporter_bots"
    id: Mapped[int] = mapped_column(primary_key=True)
    singleton_key: Mapped[str] = mapped_column(String(30), unique=True, default="central")
    token_ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    bale_bot_id: Mapped[str | None] = mapped_column(String(100), unique=True, nullable=True, index=True)
    username: Mapped[str] = mapped_column(String(160), default="")
    display_name: Mapped[str] = mapped_column(String(200), default="")
    connection_status: Mapped[str] = mapped_column(String(30), default="not_configured", index=True)
    status: Mapped[str] = mapped_column(String(30), default="inactive", index=True)
    last_delivery_status: Mapped[str] = mapped_column(String(30), default="never")
    last_delivery_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ReporterDeliveryLog(Base):
    """Audited delivery result; the report text is retained for safe retry, never tokens."""
    __tablename__ = "reporter_delivery_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    reporter_id: Mapped[int] = mapped_column(ForeignKey("reporter_bots.id"), index=True)
    tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id"), nullable=True, index=True)
    bale_owner_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    event_type: Mapped[str] = mapped_column(String(100), index=True)
    status: Mapped[str] = mapped_column(String(30), index=True)
    error: Mapped[str | None] = mapped_column(String(200), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(200), unique=True, nullable=True)
    payload_text: Mapped[str] = mapped_column(Text, default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BaleOwnerIdentity(Base):
    """Verified human identity used by owner menus and future notifications.

    ``bale_user_id`` is the identity from ``update.from_user``; ``bale_chat_id``
    is stored separately because a future notification target is a chat, not a
    substitute for the user's identity.
    """

    __tablename__ = "bale_owner_identities"
    __table_args__ = (
        UniqueConstraint("bale_user_id", name="uq_bale_owner_identity_user"),
        UniqueConstraint("tenant_id", name="uq_bale_owner_identity_tenant"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("owners.id"), nullable=True, index=True)
    bale_user_id: Mapped[str] = mapped_column(String(100), index=True)
    bale_chat_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    phone_snapshot: Mapped[str | None] = mapped_column(String(80), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="verified", index=True)
    verification_method: Mapped[str] = mapped_column(String(60), default="admin_mapping")
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    verified_by: Mapped[int | None] = mapped_column(ForeignKey("owners.id"), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reporter_chat_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    reporter_bot_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    reporter_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class RuntimeCommand(Base):
    __tablename__ = "runtime_commands"
    id: Mapped[int] = mapped_column(primary_key=True)
    command_id: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    bot_id: Mapped[str] = mapped_column(ForeignKey("tenants.bot_id"), index=True)
    command: Mapped[str] = mapped_column(String(20), index=True)
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    requested_by: Mapped[int | None] = mapped_column(ForeignKey("owners.id"), nullable=True)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class BotActivationNotice(Base):
    """Durable, one-time owner activation notice for a tenant lifecycle."""
    __tablename__ = "bot_activation_notices"
    __table_args__ = (
        UniqueConstraint("tenant_id", name="uq_bot_activation_notice_tenant"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    lifecycle_key: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    recipient_bale_user_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    payload_text: Mapped[str] = mapped_column(Text, default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BotUser(Base):
    __tablename__ = "bot_users"
    __table_args__ = (UniqueConstraint("bot_id", "bale_user_id", name="uq_bot_user"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[str] = mapped_column(ForeignKey("tenants.bot_id"), index=True)
    bale_user_id: Mapped[str] = mapped_column(String(100), index=True)
    chat_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    username: Mapped[str] = mapped_column(String(160), default="")
    first_name: Mapped[str] = mapped_column(String(160), default="")
    last_name: Mapped[str] = mapped_column(String(160), default="")
    phone: Mapped[str | None] = mapped_column(String(80), nullable=True)
    phone_source: Mapped[str | None] = mapped_column(String(40), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class CentralUser(Base):
    """Canonical customer identity shared safely across bot memberships.

    The Bale user id is the only merge key. Phone and display name are
    attributes, never identity keys.
    """
    __tablename__ = "central_users"
    id: Mapped[int] = mapped_column(primary_key=True)
    bale_user_id: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    chat_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    display_name: Mapped[str] = mapped_column(String(320), default="")
    username: Mapped[str] = mapped_column(String(160), default="")
    phone: Mapped[str | None] = mapped_column(String(80), nullable=True)
    phone_source: Mapped[str | None] = mapped_column(String(60), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class Event(Base):
    __tablename__ = "events"
    __table_args__ = (UniqueConstraint("dedupe_key", name="uq_event_dedupe"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[str] = mapped_column(ForeignKey("tenants.bot_id"), index=True)
    bale_user_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    event_type: Mapped[str] = mapped_column(String(100), index=True)
    outcome: Mapped[str] = mapped_column(String(40), default="ok")
    dedupe_key: Mapped[str | None] = mapped_column(String(300), nullable=True)
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class BotSearchLink(Base):
    """A server-side filter preset shared through a Bale start deep-link."""
    __tablename__ = "bot_search_links"
    __table_args__ = (UniqueConstraint("bot_id", "short_id", name="uq_bot_search_link_short_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[str] = mapped_column(ForeignKey("tenants.bot_id"), index=True)
    short_id: Mapped[str] = mapped_column(String(40), index=True)
    title: Mapped[str] = mapped_column(String(200))
    filters_json: Mapped[str] = mapped_column(Text, default="{}")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("owners.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class LinkCacheRefreshState(Base):
    """Singleton schedule, lease and last-run summary for saved-link refreshes."""
    __tablename__ = "link_cache_refresh_state"
    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    schedule_time: Mapped[str] = mapped_column(String(5), default="03:30")
    timezone_name: Mapped[str] = mapped_column(String(64), default="Asia/Tehran")
    status: Mapped[str] = mapped_column(String(20), default="idle", index=True)
    lease_token: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    last_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_scheduled_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    refreshed_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    stale_count: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class RegionGroup(Base):
    """Reusable named region set; links keep their resolved ID snapshot."""
    __tablename__ = "region_groups"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    region_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("owners.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AppLog(Base):
    """Bounded, redacted operational log records shown to superadmins only."""
    __tablename__ = "app_logs"
    __table_args__ = (
        Index("ix_app_logs_bot_created", "bot_id", "created_at"),
        Index("ix_app_logs_level_created", "level", "created_at"),
        Index("ix_app_logs_category_created", "category", "created_at"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    level: Mapped[str] = mapped_column(String(12), default="INFO", index=True)
    category: Mapped[str] = mapped_column(String(80), default="runtime", index=True)
    bot_id: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    message: Mapped[str] = mapped_column(String(500), default="")
    technical_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)


class BotSearchLinkEvent(Base):
    """Idempotent metrics for a filter link; never treated as story clicks."""
    __tablename__ = "bot_search_link_events"
    __table_args__ = (
        UniqueConstraint("bot_id", "link_id", "event_type", "update_key", name="uq_bot_search_link_event"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[str] = mapped_column(ForeignKey("tenants.bot_id"), index=True)
    link_id: Mapped[int] = mapped_column(ForeignKey("bot_search_links.id"), index=True)
    bale_user_id: Mapped[str] = mapped_column(String(100), index=True)
    event_type: Mapped[str] = mapped_column(String(30), index=True)
    update_key: Mapped[str] = mapped_column(String(300), index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class PropertyCache(Base):
    """Short-lived, per-bot cache of source responses already verified as published."""
    __tablename__ = "property_cache"
    __table_args__ = (UniqueConstraint("bot_id", "cache_key", name="uq_property_cache_bot_key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[str] = mapped_column(ForeignKey("tenants.bot_id"), index=True)
    cache_key: Mapped[str] = mapped_column(String(64), index=True)
    query_json: Mapped[str] = mapped_column(Text, default="{}")
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class CacheMetric(Base):
    """Aggregate, non-sensitive cache metrics for one bot."""
    __tablename__ = "cache_metrics"
    bot_id: Mapped[str] = mapped_column(ForeignKey("tenants.bot_id"), primary_key=True)
    source_id: Mapped[str] = mapped_column(String(120), default="")
    source_version: Mapped[str] = mapped_column(String(120), default="")
    search_hits: Mapped[int] = mapped_column(Integer, default=0)
    search_misses: Mapped[int] = mapped_column(Integer, default=0)
    code_hits: Mapped[int] = mapped_column(Integer, default=0)
    code_misses: Mapped[int] = mapped_column(Integer, default=0)
    image_hits: Mapped[int] = mapped_column(Integer, default=0)
    image_misses: Mapped[int] = mapped_column(Integer, default=0)
    source_calls: Mapped[int] = mapped_column(Integer, default=0)
    image_bytes: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(String(120), nullable=True)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ButtonClick(Base):
    __tablename__ = "button_clicks"
    __table_args__ = (UniqueConstraint("bot_id", "update_key", name="uq_button_click_update"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[str] = mapped_column(ForeignKey("tenants.bot_id"), index=True)
    bale_user_id: Mapped[str] = mapped_column(String(100), index=True)
    chat_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    update_key: Mapped[str] = mapped_column(String(300), index=True)
    message_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    button_id: Mapped[str] = mapped_column(String(100), index=True)
    button_label: Mapped[str] = mapped_column(String(200), default="")
    menu_step: Mapped[str] = mapped_column(String(100), default="", index=True)
    trade_type: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class Lead(Base):
    __tablename__ = "leads"
    __table_args__ = (UniqueConstraint("bot_id", "source_key", name="uq_lead_source"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[str] = mapped_column(ForeignKey("tenants.bot_id"), index=True)
    bale_user_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    lead_type: Mapped[str] = mapped_column(String(80), index=True)
    source_key: Mapped[str] = mapped_column(String(300))
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class Plan(Base):
    __tablename__ = "plans"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    environment: Mapped[str] = mapped_column(String(20), default="production", index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    features_json: Mapped[str] = mapped_column(Text, default="[]")
    price: Mapped[int] = mapped_column(Integer)
    duration_days: Mapped[int] = mapped_column(Integer)
    duration_unit: Mapped[str] = mapped_column(String(10), default="day")
    duration_value: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[str | None] = mapped_column(ForeignKey("tenants.bot_id"), nullable=True, index=True)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("owners.id"), nullable=True)
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("plans.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(40), default="pending", index=True)
    base_amount: Mapped[int] = mapped_column(Integer, default=0)
    discount_amount: Mapped[int] = mapped_column(Integer, default=0)
    discount_code: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    final_amount: Mapped[int] = mapped_column(Integer, default=0)
    snapshot_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Subscription(Base):
    __tablename__ = "subscriptions"
    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[str] = mapped_column(ForeignKey("tenants.bot_id"), index=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"), nullable=True)
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("plans.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(40), default="pending", index=True)
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)


class Receipt(Base):
    __tablename__ = "receipts"
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), primary_key=True)
    bot_id: Mapped[str] = mapped_column(ForeignKey("tenants.bot_id"), index=True)
    bale_user_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    storage_path: Mapped[str] = mapped_column(Text)
    original_name: Mapped[str] = mapped_column(String(240), default="receipt")
    mime_type: Mapped[str] = mapped_column(String(120), default="application/octet-stream")
    status: Mapped[str] = mapped_column(String(30), default="pending", index=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("owners.id"), nullable=True)


class DiscountCode(Base):
    __tablename__ = "discount_codes"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    kind: Mapped[str] = mapped_column(String(20), default="percent")
    percent: Mapped[int] = mapped_column(Integer, default=0)
    amount: Mapped[int] = mapped_column(Integer, default=0)
    max_uses: Mapped[int | None] = mapped_column(Integer, nullable=True)
    used_count: Mapped[int] = mapped_column(Integer, default=0)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    plan_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class SalesSetting(Base):
    __tablename__ = "sales_settings"
    environment: Mapped[str] = mapped_column(String(20), primary_key=True)
    welcome_text: Mapped[str] = mapped_column(Text, default="")
    demo_text: Mapped[str] = mapped_column(Text, default="")
    faq_text: Mapped[str] = mapped_column(Text, default="")
    support_text: Mapped[str] = mapped_column(Text, default="")
    card_number: Mapped[str] = mapped_column(String(40), default="")
    card_owner: Mapped[str] = mapped_column(String(200), default="")
    bank_name: Mapped[str] = mapped_column(String(120), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SalesMenuButton(Base):
    """Published sales-bot menu definition; button keys are stable analytics IDs."""
    __tablename__ = "sales_menu_buttons"
    __table_args__ = (UniqueConstraint("environment", "button_key", name="uq_sales_menu_button_key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    environment: Mapped[str] = mapped_column(String(20), index=True)
    button_key: Mapped[str] = mapped_column(String(100), index=True)
    title: Mapped[str] = mapped_column(String(200))
    emoji: Mapped[str] = mapped_column(String(20), default="")
    row: Mapped[int] = mapped_column(Integer, default=1)
    position: Mapped[int] = mapped_column(Integer, default=1)
    target: Mapped[str] = mapped_column(String(40), default="text")
    target_value: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    is_published: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SalesMessage(Base):
    """Draft/published copy for one environment and stable message key."""
    __tablename__ = "sales_messages"
    __table_args__ = (UniqueConstraint("environment", "message_key", name="uq_sales_message_key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    environment: Mapped[str] = mapped_column(String(20), index=True)
    message_key: Mapped[str] = mapped_column(String(100), index=True)
    title: Mapped[str] = mapped_column(String(200))
    draft_text: Mapped[str] = mapped_column(Text, default="")
    published_text: Mapped[str] = mapped_column(Text, default="")
    allowed_variables_json: Mapped[str] = mapped_column(Text, default="[]")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_by: Mapped[int | None] = mapped_column(ForeignKey("owners.id"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SalesMessageRevision(Base):
    __tablename__ = "sales_message_revisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("sales_messages.id"), index=True)
    environment: Mapped[str] = mapped_column(String(20), index=True)
    message_key: Mapped[str] = mapped_column(String(100), index=True)
    text: Mapped[str] = mapped_column(Text, default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("owners.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class SalesMenuRevision(Base):
    __tablename__ = "sales_menu_revisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    environment: Mapped[str] = mapped_column(String(20), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    snapshot_json: Mapped[str] = mapped_column(Text, default="[]")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("owners.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class SalesConversation(Base):
    __tablename__ = "sales_conversations"
    __table_args__ = (UniqueConstraint("bot_id", "bale_user_id", name="uq_sales_conversation_user"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[str] = mapped_column(ForeignKey("tenants.bot_id"), index=True)
    bale_user_id: Mapped[str] = mapped_column(String(100), index=True)
    chat_id: Mapped[str] = mapped_column(String(100), default="")
    step: Mapped[str] = mapped_column(String(50), default="idle", index=True)
    data_json: Mapped[str] = mapped_column(Text, default="{}")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SalesActivationInvite(Base):
    __tablename__ = "sales_activation_invites"
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    bot_id: Mapped[str | None] = mapped_column(ForeignKey("tenants.bot_id"), nullable=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SupportTicket(Base):
    __tablename__ = "support_tickets"
    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[str | None] = mapped_column(ForeignKey("tenants.bot_id"), nullable=True, index=True)
    bale_user_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    subject: Mapped[str] = mapped_column(String(240))
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(30), default="open", index=True)
    response: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AdminAudit(Base):
    __tablename__ = "admin_audits"
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("owners.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(120), index=True)
    target: Mapped[str] = mapped_column(String(160), default="")
    detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class SubscriptionHistory(Base):
    __tablename__ = "subscription_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    subscription_id: Mapped[int] = mapped_column(ForeignKey("subscriptions.id"), index=True)
    action: Mapped[str] = mapped_column(String(40), index=True)
    old_status: Mapped[str | None] = mapped_column(String(40), nullable=True)
    new_status: Mapped[str | None] = mapped_column(String(40), nullable=True)
    old_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    new_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    acted_by: Mapped[int | None] = mapped_column(ForeignKey("owners.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
