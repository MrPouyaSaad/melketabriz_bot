from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, event, inspect, update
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


class PanelSession(Base):
    __tablename__ = "panel_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("owners.id"), index=True)
    credential_fingerprint: Mapped[str] = mapped_column(String(64))
    persistent: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


@event.listens_for(Owner, "after_update")
def _revoke_changed_account_sessions(mapper, connection, target):
    state = inspect(target)
    if any(state.attrs[key].history.has_changes() for key in ("password_hash", "is_active", "role")):
        connection.execute(update(PanelSession).where(PanelSession.owner_id == target.id,
            PanelSession.revoked_at.is_(None)).values(revoked_at=utcnow()))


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


class TenantFeature(Base):
    """Per-tenant overrides; absence means the registry's compatible default."""

    __tablename__ = "tenant_features"
    __table_args__ = (UniqueConstraint("tenant_id", "feature_key", name="uq_tenant_feature"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    feature_key: Mapped[str] = mapped_column(String(100))
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("owners.id"), nullable=True)


class CatalogSettings(Base):
    """Additive per-tenant PDF settings and expiring generation lease."""
    __tablename__ = "catalog_settings"
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    settings_json: Mapped[str] = mapped_column(Text, default="{}")
    logo_png: Mapped[str] = mapped_column(Text, default="")
    lease_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_generation_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class PropertyCatalog(Base):
    """Private reviewed selection and immutable generated PDF revision."""
    __tablename__ = "property_catalogs"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    actor_key: Mapped[str] = mapped_column(String(100), index=True)
    selection_json: Mapped[str] = mapped_column(Text, default="{}")
    settings_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(24), default="draft")
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    byte_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class PublishingDestination(Base):
    """A public group/channel verified with the advisor bot itself.

    This is intentionally not a ``ReporterRecipient``. Reporter recipients
    belong to the private consultation/visit reporting pipeline and must never
    become a public publishing target by accident.
    """
    __tablename__ = "publishing_destinations"
    __table_args__ = (
        UniqueConstraint("tenant_id", "bale_chat_id", name="uq_publishing_destination_tenant_chat"),
        Index("ix_publishing_destination_tenant_enabled", "tenant_id", "enabled"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    destination_type: Mapped[str] = mapped_column(String(20), index=True)
    bale_chat_id: Mapped[str] = mapped_column(String(100), index=True)
    display_name: Mapped[str] = mapped_column(String(240), default="")
    username: Mapped[str] = mapped_column(String(160), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", index=True)
    verification_status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    verification_method: Mapped[str] = mapped_column(String(80), default="bot_chat_membership")
    can_post: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_by: Mapped[int | None] = mapped_column(ForeignKey("owners.id"), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(240), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class BotAdministrator(Base):
    """Delegation, not a second login or a replacement for tenant ownership."""
    __tablename__ = "bot_administrators"
    __table_args__ = (UniqueConstraint("tenant_id", "bale_user_id"), UniqueConstraint("tenant_id", "panel_owner_id"))
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    bale_user_id: Mapped[str] = mapped_column(String(100))
    panel_owner_id: Mapped[int | None] = mapped_column(ForeignKey("owners.id"), nullable=True, index=True)
    permissions_json: Mapped[str] = mapped_column(Text, default="[]")
    status: Mapped[str] = mapped_column(String(20), default="invited")
    version: Mapped[int] = mapped_column(Integer, default=1)
    granted_by: Mapped[int] = mapped_column(ForeignKey("owners.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ManagementChallenge(Base):
    __tablename__ = "management_challenges"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    purpose: Mapped[str] = mapped_column(String(30))
    subject: Mapped[str] = mapped_column(String(100))
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RevokedMiniAppSession(Base):
    __tablename__ = "revoked_miniapp_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    bot_id: Mapped[str] = mapped_column(String(80), index=True)
    user_id: Mapped[str] = mapped_column(String(100), index=True)
    feature: Mapped[str] = mapped_column(String(30))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PlatformAdminEnrollment(Base):
    """Private Bale proof receipt; approval is a separate operator action."""
    __tablename__ = "platform_admin_enrollments"
    token_hash: Mapped[str] = mapped_column(ForeignKey("management_challenges.token_hash"), primary_key=True)
    bale_user_id: Mapped[str] = mapped_column(String(100), index=True)
    source_bot_id: Mapped[str] = mapped_column(ForeignKey("tenants.bot_id"))
    proved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PlatformAdministrator(Base):
    """Explicit Bale registry. Owner.role remains the panel authority."""
    __tablename__ = "platform_administrators"
    bale_user_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    status: Mapped[str] = mapped_column(String(20), default="revoked")
    enrollment_hash: Mapped[str] = mapped_column(ForeignKey("platform_admin_enrollments.token_hash"))
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    approved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[str] = mapped_column(String(160))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by: Mapped[str] = mapped_column(String(160), default="")


class PublishingDestinationProof(Base):
    """Control evidence attached to the existing destination, never a send target."""
    __tablename__ = "publishing_destination_proofs"
    destination_id: Mapped[int] = mapped_column(ForeignKey("publishing_destinations.id"), primary_key=True)
    # A destination cannot silently be shared/claimed across tenants.
    chat_key: Mapped[str] = mapped_column(String(100), unique=True)
    manager_bale_id: Mapped[str] = mapped_column(String(100), default="")
    method: Mapped[str] = mapped_column(String(80))
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    connected_by: Mapped[str] = mapped_column(String(100))
    tenant_owner_id: Mapped[int | None] = mapped_column(ForeignKey("owners.id"), nullable=True)
    evidence: Mapped[str] = mapped_column(Text, default="")


class PublishingJob(Base):
    """Durable owner-created public publishing schedule."""
    __tablename__ = "publishing_jobs"
    __table_args__ = (
        Index("ix_publishing_job_due", "status", "next_run_at"),
        Index("ix_publishing_job_tenant_status", "tenant_id", "status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("owners.id"), nullable=True, index=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("owners.id"), nullable=True)
    created_by_bale_id: Mapped[str] = mapped_column(String(100), default="", server_default="")
    status: Mapped[str] = mapped_column(String(24), default="draft", index=True)
    schedule_type: Mapped[str] = mapped_column(String(16), default="one_time")
    timezone_name: Mapped[str] = mapped_column(String(64), default="Asia/Tehran")
    interval_seconds: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    delivery_format: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    local_time: Mapped[str] = mapped_column(String(5), default="00:00")
    weekdays_json: Mapped[str] = mapped_column(Text, default="[]")
    scheduled_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    intro_text: Mapped[str] = mapped_column(Text, default="")
    conclusion_text: Mapped[str] = mapped_column(Text, default="")
    selection_json: Mapped[str] = mapped_column(Text, default="{}")
    destination_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    version: Mapped[int] = mapped_column(Integer, default=1)
    run_count: Mapped[int] = mapped_column(Integer, default=0)
    last_run_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    last_run_status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    lease_token: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class PublishingDelivery(Base):
    """One logical publication/component in one destination for one run.

    Older rows remain text messages. New property rows may map to a media
    album containing multiple physical Bale message IDs.
    """
    __tablename__ = "publishing_deliveries"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_publishing_delivery_idempotency"),
        UniqueConstraint("job_id", "run_key", "destination_id", "sequence", name="uq_publishing_delivery_sequence"),
        Index("ix_publishing_delivery_due", "status", "next_attempt_at"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("publishing_jobs.id"), index=True)
    destination_id: Mapped[int] = mapped_column(ForeignKey("publishing_destinations.id"), index=True)
    run_key: Mapped[str] = mapped_column(String(80), index=True)
    sequence: Mapped[int] = mapped_column(Integer)
    message_kind: Mapped[str] = mapped_column(String(20), default="property")
    property_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    payload_text: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    lease_token: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(220), index=True)
    bale_message_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    publication_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    attempt_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    attempt_history_json: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    bale_message_ids_json: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    media_delivery_status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    media_message_ids_json: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    caption_message_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    text_delivery_status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    companion_text: Mapped[str] = mapped_column(Text, default="", server_default="")
    delivery_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivery_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_type: Mapped[str | None] = mapped_column(String(80), nullable=True)
    uncertain: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    error: Mapped[str | None] = mapped_column(String(240), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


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
    last_contact_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    worker_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ReporterAdmin(Base):
    """Unified admin directory and invite workflow for both reporter bots."""
    __tablename__ = "reporter_admins"
    __table_args__ = (
        UniqueConstraint("reporter_id", "bale_user_id", name="uq_reporter_admin_bale_user"),
        Index("ix_reporter_admin_reporter_status", "reporter_id", "status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    reporter_id: Mapped[int] = mapped_column(ForeignKey("reporter_bots.id"), index=True)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("owners.id"), nullable=True, index=True)
    organization_id: Mapped[str] = mapped_column(String(120), default="melketabriz", index=True)
    display_name: Mapped[str] = mapped_column(String(200), default="")
    bale_user_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    bale_chat_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="pending_connection", index=True)
    receive_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    invite_token: Mapped[str | None] = mapped_column(String(120), nullable=True, unique=True, index=True)
    invite_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    invite_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("owners.id"), nullable=True)
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ReporterSetting(Base):
    """Per-reporter report type, recipient, and schedule settings."""
    __tablename__ = "reporter_settings"
    reporter_id: Mapped[int] = mapped_column(ForeignKey("reporter_bots.id"), primary_key=True)
    setting_key: Mapped[str] = mapped_column(String(120), primary_key=True)
    setting_value: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AIChatReporterAdmin(Base):
    """Independent private destinations for the AI Chat reporter."""
    __tablename__ = "ai_chat_reporter_admins"
    __table_args__ = (UniqueConstraint("reporter_id", "owner_id", "bale_user_id", name="uq_ai_chat_reporter_admin"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    reporter_id: Mapped[int] = mapped_column(ForeignKey("reporter_bots.id"), index=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("owners.id"), index=True)
    organization_id: Mapped[str] = mapped_column(String(120), index=True)
    bale_user_id: Mapped[str] = mapped_column(String(100), index=True)
    bale_chat_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AIChatReporterChallenge(Base):
    """One-use private test receipt challenge; raw values are never stored."""
    __tablename__ = "ai_chat_reporter_challenges"
    id: Mapped[int] = mapped_column(primary_key=True)
    admin_id: Mapped[int] = mapped_column(ForeignKey("ai_chat_reporter_admins.id"), index=True)
    nonce_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AIChatAdvisor(Base):
    __tablename__ = "ai_chat_advisors"
    __table_args__ = (UniqueConstraint("organization_id", "display_name", name="uq_ai_chat_advisor_name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[str] = mapped_column(String(120), index=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("owners.id"), index=True)
    display_name: Mapped[str] = mapped_column(String(200))
    tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id"), nullable=True, index=True)
    bale_user_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    bale_chat_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="pending_connection", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AIChatAdvisorInvite(Base):
    __tablename__ = "ai_chat_advisor_invites"
    id: Mapped[int] = mapped_column(primary_key=True)
    advisor_id: Mapped[int] = mapped_column(ForeignKey("ai_chat_advisors.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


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


class ReporterRecipient(Base):
    """A verified destination for reports belonging to one advisor tenant.

    This is deliberately separate from ``Owner``/``BaleOwnerIdentity`` so an
    advisor can add operational staff, groups, or channels without changing
    the existing owner identity or subscription records.
    """
    __tablename__ = "reporter_recipients"
    __table_args__ = (
        UniqueConstraint("tenant_id", "bale_chat_id", name="uq_reporter_recipient_tenant_chat"),
        Index("ix_reporter_recipient_tenant_enabled", "tenant_id", "enabled"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    reporter_id: Mapped[int] = mapped_column(ForeignKey("reporter_bots.id"), index=True)
    destination_type: Mapped[str] = mapped_column(String(20), index=True)
    display_name: Mapped[str] = mapped_column(String(240), default="")
    bale_chat_id: Mapped[str] = mapped_column(String(100), index=True)
    bale_user_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", index=True)
    consultation_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    visit_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    verification_status: Mapped[str] = mapped_column(String(24), default="verified", index=True)
    verification_method: Mapped[str] = mapped_column(String(60), default="bale_chat_metadata")
    can_post: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_by: Mapped[int | None] = mapped_column(ForeignKey("owners.id"), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ReporterRecipientDelivery(Base):
    """Per-destination durable idempotency and retry history."""
    __tablename__ = "reporter_recipient_deliveries"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_reporter_recipient_delivery_key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    recipient_id: Mapped[int] = mapped_column(ForeignKey("reporter_recipients.id"), index=True)
    reporter_id: Mapped[int] = mapped_column(ForeignKey("reporter_bots.id"), index=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    event_type: Mapped[str] = mapped_column(String(100), index=True)
    status: Mapped[str] = mapped_column(String(30), index=True)
    error: Mapped[str | None] = mapped_column(String(200), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(200), index=True)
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
    created_by_bale_id: Mapped[str] = mapped_column(String(100), default="", server_default="")
    content_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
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
        Index("ix_app_logs_service_created", "service", "created_at"),
        Index("ix_app_logs_status_created", "http_status", "created_at"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    level: Mapped[str] = mapped_column(String(12), default="INFO", index=True)
    category: Mapped[str] = mapped_column(String(80), default="runtime", index=True)
    bot_id: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    message: Mapped[str] = mapped_column(String(500), default="")
    technical_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    service: Mapped[str] = mapped_column(String(32), default="unknown")
    component: Mapped[str] = mapped_column(String(80), default="application", index=True)
    error_type: Mapped[str | None] = mapped_column(String(160), nullable=True, index=True)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    release_version: Mapped[str] = mapped_column(String(100), default="unknown")
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)


class ShareReferral(Base):
    """Stable, opaque per-user referral identity for one advisor bot.

    ``owner_fingerprint`` is a keyed digest of the Bale user id.  The raw
    identity is deliberately not persisted by the sharing subsystem.
    """
    __tablename__ = "share_referrals"
    __table_args__ = (
        UniqueConstraint("bot_id", "owner_fingerprint", name="uq_share_referral_owner"),
        UniqueConstraint("referral_code", name="uq_share_referral_code"),
        Index("ix_share_referrals_bot_created", "bot_id", "created_at"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[str] = mapped_column(ForeignKey("tenants.bot_id"), index=True)
    owner_fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    referral_code: Mapped[str] = mapped_column(String(40), index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    last_shared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ShareEvent(Base):
    """Privacy-safe, bounded sharing telemetry.

    Event values and source labels are allowlisted by ``core.share``.  The
    dedupe key is a keyed digest, never an IP, user id, cookie or URL.
    """
    __tablename__ = "share_events"
    __table_args__ = (
        UniqueConstraint("dedupe_key", name="uq_share_event_dedupe"),
        Index("ix_share_events_bot_created", "bot_id", "occurred_at"),
        Index("ix_share_events_referral_created", "referral_id", "occurred_at"),
        Index("ix_share_events_type_created", "event_type", "occurred_at"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[str] = mapped_column(ForeignKey("tenants.bot_id"), index=True)
    referral_id: Mapped[int | None] = mapped_column(ForeignKey("share_referrals.id"), nullable=True, index=True)
    event_type: Mapped[str] = mapped_column(String(32), index=True)
    source: Mapped[str] = mapped_column(String(24), default="web", server_default="web")
    dedupe_key: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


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
