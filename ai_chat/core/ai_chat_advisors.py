"""Server-side lifecycle for AI Chat advisor invitations."""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update

from core.models import AIChatAdvisor, AIChatAdvisorInvite, Tenant


def create_advisor_invite(db, *, owner_id: int, display_name: str, tenant_id: int | None = None,
                          organization_id: str = "melketabriz", ttl_minutes: int = 15) -> tuple[AIChatAdvisor, str]:
    name = " ".join(display_name.split()).strip()
    if not name or len(name) > 200:
        raise ValueError("advisor name is required")
    tenant = db.get(Tenant, tenant_id) if tenant_id is not None else None
    if tenant_id is not None and (not tenant or tenant.owner_id != owner_id or tenant.bot_type != "advisor" or tenant.status != "active"):
        raise ValueError("advisor tenant is not active for this owner")
    advisor = AIChatAdvisor(organization_id=organization_id, owner_id=owner_id,
                           display_name=name, tenant_id=tenant_id, status="pending_connection")
    db.add(advisor)
    db.flush()
    raw = secrets.token_urlsafe(24)
    db.add(AIChatAdvisorInvite(advisor_id=advisor.id,
        token_hash=hashlib.sha256(raw.encode()).hexdigest(),
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=max(1, min(ttl_minutes, 60)))))
    return advisor, raw


def redeem_advisor_invite(db, *, raw_token: str, bale_user_id: str, bale_chat_id: str) -> AIChatAdvisor:
    digest = hashlib.sha256(raw_token.encode()).hexdigest()
    invite = db.scalar(select(AIChatAdvisorInvite).where(
        AIChatAdvisorInvite.token_hash == digest, AIChatAdvisorInvite.used_at.is_(None),
        AIChatAdvisorInvite.revoked_at.is_(None)))
    now = datetime.now(timezone.utc)
    if not invite or (invite.expires_at.replace(tzinfo=timezone.utc) if invite.expires_at.tzinfo is None else invite.expires_at) <= now:
        raise ValueError("invite is invalid or expired")
    advisor = db.get(AIChatAdvisor, invite.advisor_id)
    if not advisor or advisor.status != "pending_connection" or not bale_user_id or not bale_chat_id:
        raise ValueError("advisor connection is unavailable")
    if advisor.tenant_id is not None:
        tenant = db.get(Tenant, advisor.tenant_id)
        if not tenant or tenant.owner_id != advisor.owner_id or tenant.bot_type != "advisor" or tenant.status != "active":
            raise ValueError("advisor tenant is no longer active")
    claimed = db.execute(update(AIChatAdvisorInvite).where(
        AIChatAdvisorInvite.id == invite.id, AIChatAdvisorInvite.used_at.is_(None),
        AIChatAdvisorInvite.revoked_at.is_(None),
        AIChatAdvisorInvite.expires_at > now,
    ).values(used_at=now).execution_options(synchronize_session=False))
    if claimed.rowcount != 1:
        raise ValueError("invite is invalid or expired")
    advisor.bale_user_id, advisor.bale_chat_id = str(bale_user_id), str(bale_chat_id)
    if advisor.tenant_id is not None:
        advisor.status = "verified"
    # Owner must explicitly approve this pending identity before any case access.
    return advisor


def advisor_invite_preview(db, *, raw_token: str) -> AIChatAdvisor:
    """Validate an invite without consuming it; acceptance is a separate callback."""
    digest = hashlib.sha256(raw_token.encode()).hexdigest()
    invite = db.scalar(select(AIChatAdvisorInvite).where(
        AIChatAdvisorInvite.token_hash == digest, AIChatAdvisorInvite.used_at.is_(None),
        AIChatAdvisorInvite.revoked_at.is_(None)))
    now = datetime.now(timezone.utc)
    expires = invite.expires_at.replace(tzinfo=timezone.utc) if invite and invite.expires_at.tzinfo is None else (invite.expires_at if invite else None)
    advisor = db.get(AIChatAdvisor, invite.advisor_id) if invite else None
    if not advisor or not expires or expires <= now or advisor.status != "pending_connection":
        raise ValueError("invite is invalid or expired")
    return advisor


def decline_advisor_invite(db, *, raw_token: str) -> AIChatAdvisor:
    advisor = advisor_invite_preview(db, raw_token=raw_token)
    digest = hashlib.sha256(raw_token.encode()).hexdigest()
    invite = db.scalar(select(AIChatAdvisorInvite).where(
        AIChatAdvisorInvite.token_hash == digest, AIChatAdvisorInvite.used_at.is_(None),
        AIChatAdvisorInvite.revoked_at.is_(None)))
    now = datetime.now(timezone.utc)
    claimed = db.execute(update(AIChatAdvisorInvite).where(
        AIChatAdvisorInvite.id == invite.id, AIChatAdvisorInvite.used_at.is_(None),
        AIChatAdvisorInvite.revoked_at.is_(None), AIChatAdvisorInvite.expires_at > now,
    ).values(used_at=now, revoked_at=now).execution_options(synchronize_session=False))
    if claimed.rowcount != 1:
        raise ValueError("invite is invalid or expired")
    advisor.status = "declined"
    return advisor


def approve_advisor(db, *, owner_id: int, advisor_id: int, tenant_id: int) -> AIChatAdvisor:
    advisor = db.scalar(select(AIChatAdvisor).where(
        AIChatAdvisor.id == advisor_id, AIChatAdvisor.owner_id == owner_id,
        AIChatAdvisor.status == "pending_connection"))
    if not advisor or not advisor.bale_user_id or not advisor.bale_chat_id:
        raise ValueError("advisor identity is not connected")
    advisor.tenant_id, advisor.status = tenant_id, "verified"
    return advisor


def revoke_advisor_invite(db, *, owner_id: int, invite_id: int) -> bool:
    invite = db.get(AIChatAdvisorInvite, invite_id)
    advisor = db.get(AIChatAdvisor, invite.advisor_id) if invite else None
    if not invite or not advisor or advisor.owner_id != owner_id or invite.used_at:
        return False
    invite.revoked_at = datetime.now(timezone.utc)
    return True
