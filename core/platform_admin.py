"""Operator-provisioned platform authority; no network calls or automatic enrollment.

Only the authenticated private-update handler may call prove_enrollment. Knowing
an ID or the challenge is insufficient: the intended Bale sender must prove it,
then a local trusted operator must approve that exact receipt before expiry.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import timezone

from sqlalchemy import func, inspect, or_, select, update

from .models import (AdminAudit, BaleBotIdentity, ManagementChallenge, Owner,
                     PlatformAdministrator, PlatformAdminEnrollment, Subscription,
                     Tenant, utcnow)


def _denied(message="دسترسی مدیر ارشد سامانه تأیید نشد"):
    from .management_access import AccessDenied
    return AccessDenied(message)


def _operator(operator, reason):
    if not str(operator).strip() or not 1 <= len(str(operator)) <= 160:
        raise ValueError("An explicit operator identity is required (1..160 characters)")
    if not 1 <= len(str(reason).strip()) <= 500:
        raise ValueError("An explicit reason is required (1..500 characters)")


def _audit(db, action, target, detail):
    db.add(AdminAudit(action="platform_admin." + action, target=str(target),
                      detail=json.dumps(detail, ensure_ascii=False)))


def is_platform_admin(db, actor):
    """Always consult live authority; panel and Bale identities never imply each other."""
    if actor.account_id is not None:
        account = db.get(Owner, actor.account_id)
        return bool(account and account.is_active and account.role == "superadmin")
    if not re.fullmatch(r"[1-9][0-9]{0,19}", actor.bale_id or ""):
        return False
    # Unmigrated databases retain ordinary tenant access, with no implicit
    # authority. Inspect the session connection, never a second SQLite handle.
    schema = inspect(db.connection())
    if not all(schema.has_table(name) for name in ("platform_administrators", "platform_admin_enrollments")):
        return False
    row = db.get(PlatformAdministrator, actor.bale_id)
    if not row or row.status != "active" or row.revoked_at or not row.verified_at or not row.approved_at:
        return False
    proof = db.get(PlatformAdminEnrollment, row.enrollment_hash)
    return bool(proof and proof.bale_user_id == actor.bale_id and proof.proved_at
                and proof.approved_at and not proof.cancelled_at)


def require_platform_admin(db, actor):
    if not is_platform_admin(db, actor):
        raise _denied()


def issue_enrollment(db, *, source_bot_id, bale_user_id, operator, reason):
    from .management_access import challenge
    _operator(operator, reason)
    bale_user_id = str(bale_user_id)
    if not re.fullmatch(r"[1-9][0-9]{0,19}", bale_user_id):
        raise ValueError("Expected a positive Bale user ID")
    source = db.scalar(select(Tenant).where(Tenant.bot_id == source_bot_id, Tenant.bot_type == "advisor"))
    if source is None:
        raise ValueError("Source must be a registered advisor bot")
    token = challenge(db, source, "platform_enroll", bale_user_id,
                      {"source_bot_id": source.bot_id, "operator": operator, "reason": reason})
    _audit(db, "challenge_issued", bale_user_id, {"source_bot_id": source.bot_id, "operator": operator, "reason": reason})
    return token


def prove_enrollment(db, *, source_bot_id, bale_user_id, chat_id, chat_type, token):
    """Trusted authenticated Bale update only. A proof NEVER activates authority."""
    from .management_access import consume
    bale_user_id = str(bale_user_id)
    if chat_type != "private" or str(chat_id) != bale_user_id:
        raise _denied("اثبات هویت فقط در گفت‌وگوی خصوصی همان کاربر مجاز است")
    source = db.scalar(select(Tenant).where(Tenant.bot_id == source_bot_id, Tenant.bot_type == "advisor"))
    if source is None:
        raise _denied()
    value = consume(db, source, "platform_enroll", bale_user_id, token)
    if value.get("source_bot_id") != source_bot_id:
        raise _denied()
    receipt = hashlib.sha256(token.encode()).hexdigest()
    db.add(PlatformAdminEnrollment(token_hash=receipt, bale_user_id=bale_user_id, source_bot_id=source_bot_id))
    _audit(db, "identity_proved", bale_user_id, {"source_bot_id": source_bot_id, "receipt": receipt})
    return receipt


def approve_enrollment(db, *, receipt, operator, reason):
    _operator(operator, reason)
    if not re.fullmatch(r"[a-f0-9]{64}", str(receipt)):
        raise ValueError("Expected the full proof receipt hash")
    proof = db.scalar(select(PlatformAdminEnrollment).where(PlatformAdminEnrollment.token_hash == receipt).with_for_update())
    challenge = db.get(ManagementChallenge, receipt)
    now = utcnow()
    expires = challenge.expires_at if challenge else None
    if expires is not None and expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if (not proof or not challenge or proof.approved_at or proof.cancelled_at or not proof.proved_at
            or not challenge.consumed_at or challenge.purpose != "platform_enroll" or expires <= now
            or challenge.subject != proof.bale_user_id):
        raise _denied("اثبات هویت معتبر و منقضی‌نشده برای تأیید اپراتور لازم است")
    source = db.get(Tenant, challenge.tenant_id)
    if not source or source.bot_id != proof.source_bot_id:
        raise _denied()
    # Conditional consumption also protects SQLite, where FOR UPDATE is ignored.
    result = db.execute(update(PlatformAdminEnrollment).where(
        PlatformAdminEnrollment.token_hash == receipt,
        PlatformAdminEnrollment.approved_at.is_(None), PlatformAdminEnrollment.cancelled_at.is_(None)
    ).values(approved_at=now).execution_options(synchronize_session=False))
    if result.rowcount != 1:
        raise _denied()
    row = db.scalar(select(PlatformAdministrator).where(PlatformAdministrator.bale_user_id == proof.bale_user_id).with_for_update())
    if row is None:
        row = PlatformAdministrator(bale_user_id=proof.bale_user_id)
        db.add(row)
    row.status, row.enrollment_hash = "active", receipt
    row.verified_at, row.approved_at, row.approved_by = proof.proved_at, now, operator
    row.revoked_at, row.revoked_by = None, ""
    db.expire(proof)
    _audit(db, "approved", row.bale_user_id, {"operator": operator, "reason": reason, "receipt": receipt})
    return row


def revoke(db, *, bale_user_id, operator, reason):
    _operator(operator, reason)
    bale_user_id = str(bale_user_id)
    if not re.fullmatch(r"[1-9][0-9]{0,19}", bale_user_id):
        raise ValueError("Expected a positive Bale user ID")
    now = utcnow()
    # Lock proof receipts in the same order as approval before changing registry.
    proofs = db.scalars(select(PlatformAdminEnrollment).where(
        PlatformAdminEnrollment.bale_user_id == bale_user_id).order_by(PlatformAdminEnrollment.token_hash).with_for_update()).all()
    for proof in proofs:
        proof.cancelled_at = now
    row = db.scalar(select(PlatformAdministrator).where(PlatformAdministrator.bale_user_id == bale_user_id).with_for_update())
    if row:
        row.status, row.revoked_at, row.revoked_by = "revoked", now, operator
    db.execute(update(ManagementChallenge).where(ManagementChallenge.purpose == "platform_enroll",
        ManagementChallenge.subject == bale_user_id, ManagementChallenge.consumed_at.is_(None)).values(consumed_at=now))
    _audit(db, "revoked", bale_user_id, {"operator": operator, "reason": reason})


def list_tenants(db, actor, search="", page=1, page_size=10):
    """Safe, DB-paginated registry view; disabled tenants remain troubleshootable."""
    from .feature_flags import feature_states
    require_platform_admin(db, actor)
    search = str(search or "").strip()[:100]
    page_size = max(1, min(int(page_size), 25))
    query = select(Tenant).outerjoin(BaleBotIdentity, BaleBotIdentity.tenant_id == Tenant.id).where(Tenant.bot_type == "advisor")
    if search:
        pattern = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        query = query.where(or_(Tenant.display_name.ilike(pattern, escape="\\"), Tenant.bot_id.ilike(pattern, escape="\\"), BaleBotIdentity.username.ilike(pattern, escape="\\")))
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    pages = max(1, (total + page_size - 1) // page_size)
    page = min(max(1, int(page)), pages)
    items = []
    for tenant in db.scalars(query.order_by(Tenant.bot_id).offset((page - 1) * page_size).limit(page_size)):
        try:
            config = json.loads(tenant.config_json or '{}')
        except (ValueError, TypeError):
            config = {}
        runtime_status = config.get('runtime_status') if isinstance(config,dict) else None
        known_statuses = {'running','stopped','starting','restarting','backoff','error','failed','disabled',
                          'active','pending','stale','offline','unknown'}
        operational_status = runtime_status if isinstance(runtime_status,str) and runtime_status in known_statuses else 'unknown'
        identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id))
        subscription = db.scalar(select(Subscription).where(Subscription.bot_id == tenant.bot_id).order_by(Subscription.id.desc()).limit(1))
        items.append({"bot_id": tenant.bot_id, "name": tenant.display_name,
                      "username": identity.username if identity else "", "status": tenant.status,
                      "subscription": subscription.status if subscription else "none",
                      "subscription_ends_at": subscription.ends_at.isoformat() if subscription and subscription.ends_at else None,
                      "operational_status": operational_status, "environment": tenant.environment,
                      "execution_mode": tenant.execution_mode,
                      "features": feature_states(db, tenant)})
    _audit(db, "selector_viewed", "registry", {"actor": actor.key, "page": page, "total": total})
    return {"items": items, "page": page, "pages": pages, "total": total, "search": search}


def select_target(db, actor, *, source_bot_id, bot_id):
    require_platform_admin(db, actor)
    source = db.scalar(select(Tenant).where(Tenant.bot_id == source_bot_id, Tenant.bot_type == "advisor"))
    target = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id, Tenant.bot_type == "advisor"))
    if source is None or target is None:
        raise _denied("بات ثبت‌شده پیدا نشد")
    _audit(db, "tenant_selected", bot_id, {"actor": actor.key, "source_bot_id": source_bot_id})
    return target


# Web central selector contract, shared with the Bale selector above.
is_superadmin = is_platform_admin


def bot_inventory(db, actor, q="", page=1, page_size=10):
    result = list_tenants(db, actor, search=q, page=page, page_size=page_size)
    bots = []
    for row in result['items']:
        tenant_id = db.scalar(select(Tenant.id).where(Tenant.bot_id == row['bot_id']))
        bots.append({**row, 'display_name':row['name'], 'tenant_id':tenant_id,
                     'subscription_status':row['subscription']})
    return {'bots':bots, 'page':result['page'], 'page_size':max(1,min(int(page_size),25)),
            'total':result['total'], 'has_next':result['page'] < result['pages']}
