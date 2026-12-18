"""Backend authorization contracts for AI Chat CRM (Phase 03).

These contracts are intentionally independent of any complete CRM model. They
are the reusable boundary that later phases must call before touching customer
or case data, assigning roles, or creating advisor accounts.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlsplit

from ai_chat.core.ai_chat_crm_auth import (
    PANEL_ADVISOR,
    PANEL_MANAGER,
    PANEL_SUPERADMIN,
    ROLE_ADVISOR,
    ROLE_MANAGER,
    ROLE_SUPER_ADMIN,
    AuthError,
    SessionContext,
    authorize_panel_role,
)

ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    ROLE_SUPER_ADMIN: frozenset(
        {
            "panel.superadmin.access",
            "superadmin.dashboard.read",
            "customers.manage",
            "cases.refer",
            "cases.followup",
            "accounts.manager.create",
            "accounts.manager.manage",
            "accounts.advisor.read",
            "accounts.advisor.manage",
            "roles.read",
            "roles.assign",
            "modules.manage",
            "settings.read",
            "settings.write",
            "reporter.read",
            "reporter.write",
            "services.read",
            "errors.read",
            "audit.read",
            "sessions.read",
            "sessions.revoke",
            "stats.read",
            "campaigns.manage",
            "advisors.manage",
            "story.access.manage",
        }
    ),  # Phase 10: independent super-admin panel (enforced with MFA in auth).
    ROLE_MANAGER: frozenset(
        {
            "panel.manager.access",
            "customers.manage",
            "advisors.manage",
            "cases.refer",
            "cases.followup",
            "roles.assign_advisor",
            "accounts.disable_advisor",
            "campaigns.manage",
        }
    ),
    ROLE_ADVISOR: frozenset(
        {
            "panel.advisor.access",
            "customers.read_assigned",
            "cases.read_assigned",
            "cases.followup_assigned",
        }
    ),
}

ROLE_RANK = {ROLE_ADVISOR: 1, ROLE_MANAGER: 2, ROLE_SUPER_ADMIN: 3}

CUSTOMER_ACTIONS = {
    ROLE_MANAGER: frozenset({"read", "manage"}),
    ROLE_ADVISOR: frozenset({"read", "followup"}),
}

CASE_ACTIONS = {
    ROLE_MANAGER: frozenset({"read", "refer", "followup"}),
    ROLE_ADVISOR: frozenset({"read", "followup"}),
}

_ADVISOR_USERNAME = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")
_BALE_USER_ID = re.compile(r"^[0-9]{4,32}$")
_MAX_INVITATION_TTL_SECONDS = 24 * 60 * 60


@dataclass(frozen=True)
class CustomerResource:
    customer_id: str
    assigned_advisor_subject: str | None = None


@dataclass(frozen=True)
class CaseResource:
    case_id: str
    customer_id: str
    assigned_advisor_subject: str | None = None


@dataclass(frozen=True)
class AdvisorInvitationContract:
    """Prepared input for the future Phase 05 advisor invitation flow.

    The contract never carries a permanent password. The invited advisor must
    choose a personal password after opening a one-time expiring link.
    """

    advisor_username: str
    role: str
    bale_user_id: str
    one_time_token_hash: str
    expires_at: datetime
    panel_url: str = f"https://orbit-c9.advisor24.ir/"


def actor_role(actor: SessionContext | str) -> str:
    return actor.role if isinstance(actor, SessionContext) else actor


def acting_panel(actor: SessionContext | str) -> str:
    if isinstance(actor, SessionContext):
        return actor.panel
    return {
        ROLE_MANAGER: PANEL_MANAGER,
        ROLE_ADVISOR: PANEL_ADVISOR,
        ROLE_SUPER_ADMIN: PANEL_SUPERADMIN,
    }.get(actor, "")


def can(actor: SessionContext | str, permission: str) -> bool:
    role = actor_role(actor)
    if role not in ROLE_PERMISSIONS:
        return False
    # A role is only valid for its own panel. MFA is enforced at login/
    # session revalidation (auth layer), not by this pure role mapping.
    panel = acting_panel(actor)
    if not authorize_panel_role(panel, {"realm_access": {"roles": [role]}}, check_mfa=False):
        return False
    return permission in ROLE_PERMISSIONS[role]


def require_permission(actor: SessionContext | str, permission: str) -> None:
    if not can(actor, permission):
        raise AuthError(403, "insufficient permission")


def require_panel_access(panel: str, actor: SessionContext | str) -> None:
    role = actor_role(actor)
    expected = {PANEL_MANAGER: ROLE_MANAGER, PANEL_ADVISOR: ROLE_ADVISOR}.get(panel)
    if expected is None or role != expected or acting_panel(actor) != panel:
        raise AuthError(403, "not authorized for this panel")


def _valid_actor(actor: SessionContext | str) -> bool:
    role = actor_role(actor)
    if role not in ROLE_PERMISSIONS:
        return False
    if isinstance(actor, SessionContext) and actor.panel not in {PANEL_MANAGER, PANEL_ADVISOR, PANEL_SUPERADMIN}:
        return False
    return True


def authorize_customer_access(
    actor: SessionContext | str,
    customer: CustomerResource,
    action: str,
) -> bool:
    """Resource-level customer contract. Advisors only see assigned customers."""
    if not _valid_actor(actor) or not isinstance(customer, CustomerResource):
        return False
    role = actor_role(actor)
    if action not in CUSTOMER_ACTIONS.get(role, frozenset()):
        return False
    if role == ROLE_MANAGER:
        return can(actor, "customers.manage")
    if role == ROLE_ADVISOR:
        subject = actor.subject if isinstance(actor, SessionContext) else ""
        return bool(
            subject
            and customer.assigned_advisor_subject
            and customer.assigned_advisor_subject == subject
            and can(actor, "customers.read_assigned")
        )
    return False


def authorize_case_access(
    actor: SessionContext | str,
    case: CaseResource,
    action: str,
) -> bool:
    """Resource-level case contract. Advisors only see their assigned cases."""
    if not _valid_actor(actor) or not isinstance(case, CaseResource):
        return False
    role = actor_role(actor)
    if action not in CASE_ACTIONS.get(role, frozenset()):
        return False
    if role == ROLE_MANAGER:
        return can(actor, "cases.followup")
    if role == ROLE_ADVISOR:
        subject = actor.subject if isinstance(actor, SessionContext) else ""
        return bool(
            subject
            and case.assigned_advisor_subject
            and case.assigned_advisor_subject == subject
            and can(actor, "cases.read_assigned")
        )
    return False


def can_assign_role(actor: SessionContext | str, target_role: str) -> bool:
    """Managers can assign only the advisor role; nobody can self-elevate."""
    role = actor_role(actor)
    if target_role not in ROLE_RANK or role not in ROLE_RANK:
        return False
    if not _valid_actor(actor):
        return False
    if role == ROLE_MANAGER:
        return target_role == ROLE_ADVISOR and can(actor, "roles.assign_advisor")
    if role == ROLE_ADVISOR:
        return False
    # Super-admin can assign any CRM role except creating a new super-admin.
    if role == ROLE_SUPER_ADMIN:
        return target_role in (ROLE_MANAGER, ROLE_ADVISOR) and can(
            actor, "roles.assign" if isinstance(actor, SessionContext) else "panel.superadmin.access"
        )
    return False


def require_role_assignment(actor: SessionContext | str, target_role: str) -> None:
    if not can_assign_role(actor, target_role):
        raise AuthError(403, "role assignment is not allowed")


def can_manage_account(actor: SessionContext | str, target_role: str, *, disable: bool = False) -> bool:
    if not _valid_actor(actor):
        return False
    if disable:
        return actor_role(actor) == ROLE_MANAGER and target_role == ROLE_ADVISOR and can(
            actor, "accounts.disable_advisor"
        )
    return can_assign_role(actor, target_role)


def validate_advisor_invitation(
    *,
    advisor_username: str,
    role: str,
    bale_user_id: str,
    one_time_token_hash: str,
    expires_at: datetime,
    now: datetime | None = None,
    permanent_password: str | None = None,
) -> AdvisorInvitationContract:
    """Validate the future advisor invite contract (no messenger or form here)."""
    if role != ROLE_ADVISOR:
        raise ValueError("advisor invitation can only grant AI_CHAT_CRM_ADVISOR")
    if permanent_password:
        raise ValueError("permanent passwords must never be sent in an invitation")
    username = (advisor_username or "").strip().lower()
    if not _ADVISOR_USERNAME.fullmatch(username):
        raise ValueError("invalid advisor username")
    if not _BALE_USER_ID.fullmatch((bale_user_id or "").strip()):
        raise ValueError("verified numeric Bale user ID is required")
    token_hash = (one_time_token_hash or "").strip()
    if not re.fullmatch(r"[0-9a-f]{64}", token_hash):
        raise ValueError("one-time token hash must be SHA-256 hex")
    if expires_at.tzinfo is None:
        raise ValueError("invitation expiry must include timezone")
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    ttl = (expires_at.astimezone(timezone.utc) - current.astimezone(timezone.utc)).total_seconds()
    if ttl <= 0 or ttl > _MAX_INVITATION_TTL_SECONDS:
        raise ValueError("invitation expiry must be in the future and at most 24 hours")
    panel_url = "https://orbit-c9.advisor24.ir/"
    parsed = urlsplit(panel_url)
    if parsed.scheme != "https" or parsed.hostname != "orbit-c9.advisor24.ir" or parsed.path != "/":
        raise ValueError("invalid advisor panel URL")
    return AdvisorInvitationContract(
        advisor_username=username,
        role=ROLE_ADVISOR,
        bale_user_id=bale_user_id.strip(),
        one_time_token_hash=token_hash,
        expires_at=expires_at,
        panel_url=panel_url,
    )
