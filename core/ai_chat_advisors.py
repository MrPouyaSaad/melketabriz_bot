"""Server-side lifecycle for AI Chat advisor invitations."""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from core.models import AIChatAdvisor, AIChatAdvisorInvite


def create_advisor_invite(db, *, owner_id: int, display_name: str,
                          organization_id: str = "melketabriz", ttl_minutes: int = 15) -> tuple[AIChatAdvisor, str]:
    name = " ".join(display_name.split()).strip()
    if not name or len(name) > 200:
        raise ValueError("advisor name is required")
    advisor = AIChatAdvisor(organization_id=organization_id, owner_id=owner_id,
                           display_name=name, status="pending_connection")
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
    advisor.bale_user_id, advisor.bale_chat_id = str(bale_user_id), str(bale_chat_id)
    invite.used_at = now
    # Owner must explicitly approve this pending identity before any case access.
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
