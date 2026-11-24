"""One live authorization evaluator for panel accounts and authenticated Bale senders."""
from __future__ import annotations

import hashlib
import json
import re
import secrets
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select, update
from .models import (AdminAudit, BaleOwnerIdentity, BotAdministrator, ManagementChallenge,
                     Owner, Tenant, utcnow)

PERMISSIONS = frozenset('analytics.view requests.view requests.manage links.create links.view links.manage publishing.view publishing.create publishing.edit publishing.cancel destinations.view destinations.create destinations.verify destinations.manage settings.view settings.edit admins.view admins.manage'.split())


class AccessDenied(ValueError):
    pass


@dataclass(frozen=True)
class Actor:
    account_id: int | None = None
    bale_id: str = ''

    @property
    def key(self):
        return f'panel:{self.account_id}' if self.account_id is not None else f'bale:{self.bale_id}'


def panel_actor(session):
    return Actor(account_id=int(session['owner_id']))


def owner_identity(db, tenant):
    row = db.scalar(select(BaleOwnerIdentity).where(BaleOwnerIdentity.tenant_id == tenant.id))
    cfg = json.loads(tenant.config_json or '{}')
    return row if (row and row.status == 'verified' and row.owner_id == tenant.owner_id
                   and row.verified_by is not None and row.verification_method in {'admin_mapping', 'superadmin_mapping'}
                   and row.bale_user_id == str(cfg.get('bale_owner_id', ''))) else None


def is_owner(db, tenant, actor):
    from .platform_admin import is_platform_admin
    if tenant.bot_type == 'advisor' and is_platform_admin(db, actor):
        return True
    owner = db.get(Owner, tenant.owner_id) if tenant.owner_id else None
    if not owner or not owner.is_active:
        return False
    if actor.account_id is not None:
        account = db.get(Owner, actor.account_id)
        return bool(account and account.is_active and (account.id == tenant.owner_id or account.role == 'superadmin'))
    identity = owner_identity(db, tenant)
    return bool(identity and identity.bale_user_id == actor.bale_id)


def membership(db, tenant, actor):
    query = select(BotAdministrator).where(BotAdministrator.tenant_id == tenant.id, BotAdministrator.status == 'active', BotAdministrator.granted_by == tenant.owner_id)
    if actor.account_id is not None:
        account = db.get(Owner, actor.account_id)
        if not account or not account.is_active:
            return None
        query = query.where(BotAdministrator.panel_owner_id == actor.account_id)
    else:
        query = query.where(BotAdministrator.bale_user_id == actor.bale_id)
    return db.scalar(query)


def permissions(db, tenant, actor):
    from .platform_admin import is_platform_admin
    if tenant.bot_type == 'advisor' and is_platform_admin(db, actor):
        audit(db, tenant, actor, 'platform_access')
        return PERMISSIONS
    # Managing drafts/pending-token bots is valid; runtime activation is a
    # separate publishing gate. Suspended/deleted tenants remain fail-closed.
    if tenant.bot_type != 'advisor' or tenant.status in {'suspended','deleted','disabled','expired'}:
        return frozenset()
    owner = db.get(Owner, tenant.owner_id) if tenant.owner_id else None
    if not owner or not owner.is_active:
        return frozenset()
    if is_owner(db, tenant, actor):
        return PERMISSIONS
    row = membership(db, tenant, actor)
    return frozenset(json.loads(row.permissions_json)) & (PERMISSIONS - {'admins.manage'}) if row else frozenset()


def require(db, tenant, actor, permission):
    if permission not in permissions(db, tenant, actor):
        raise AccessDenied('مجوز این عملیات را ندارید یا دسترسی شما لغو شده است')


def manager_bale_id(db, tenant, actor):
    if actor.bale_id:
        return actor.bale_id
    if actor.account_id == tenant.owner_id:
        row = owner_identity(db, tenant)
    else:
        row = membership(db, tenant, actor)
    return row.bale_user_id if row else ''


def audit(db, tenant, actor, action, detail=''):
    db.add(AdminAudit(owner_id=actor.account_id, action='management.' + action, target=tenant.bot_id,
                      detail=json.dumps({'actor': actor.key, 'detail': detail}, ensure_ascii=False)))


def challenge(db, tenant, purpose, subject, payload=None):
    token = secrets.token_urlsafe(24)
    db.add(ManagementChallenge(token_hash=hashlib.sha256(token.encode()).hexdigest(), tenant_id=tenant.id,
        purpose=purpose, subject=str(subject), payload_json=json.dumps(payload or {}), expires_at=utcnow() + timedelta(minutes=10)))
    return token


def consume(db, tenant, purpose, subject, token):
    if not re.fullmatch(r'[A-Za-z0-9_-]{32}', str(token)):
        raise AccessDenied('کد اتصال معتبر نیست')
    digest = hashlib.sha256(token.encode()).hexdigest()
    row = db.get(ManagementChallenge, digest)
    result = db.execute(update(ManagementChallenge).where(ManagementChallenge.token_hash == digest,
        ManagementChallenge.tenant_id == tenant.id, ManagementChallenge.purpose == purpose,
        ManagementChallenge.subject == str(subject), ManagementChallenge.consumed_at.is_(None),
        ManagementChallenge.expires_at > utcnow()).values(consumed_at=utcnow()).execution_options(synchronize_session=False))
    if result.rowcount != 1:
        raise AccessDenied('کد منقضی، مصرف‌شده یا متعلق به بات/کاربر دیگری است')
    return json.loads(row.payload_json)


def invite(db, tenant, actor, bale_id, grants):
    require(db, tenant, actor, 'admins.manage')
    bale_id = str(bale_id)
    if not re.fullmatch(r'[1-9][0-9]{0,19}', bale_id):
        raise ValueError('شناسهٔ کاربر بله معتبر نیست؛ شناسهٔ چت جایگزین هویت کاربر نیست')
    grants = set(grants)
    if not grants <= PERMISSIONS - {'admins.manage'}:
        raise ValueError('مجوز نامعتبر است؛ مدیریت سطح دسترسی فقط در اختیار مالک است')
    identity = owner_identity(db, tenant)
    if identity and identity.bale_user_id == bale_id:
        raise ValueError('مالک بات قابل تبدیل به ادمین یا حذف نیست')
    row = db.scalar(select(BotAdministrator).where(BotAdministrator.tenant_id == tenant.id, BotAdministrator.bale_user_id == bale_id))
    if row is None:
        row = BotAdministrator(tenant_id=tenant.id, bale_user_id=bale_id, granted_by=tenant.owner_id)
        db.add(row)
    row.permissions_json = json.dumps(sorted(grants))
    row.status, row.granted_by, row.panel_owner_id = 'invited', tenant.owner_id, None
    row.version = (row.version or 0) + 1
    db.flush()
    token = challenge(db, tenant, 'admin_invite', bale_id, {'id': row.id, 'version': row.version})
    audit(db, tenant, actor, 'admin.invited', f'{bale_id}:{sorted(grants)}')
    return token


def accept_invitation(db, tenant, bale_id, token):
    value = consume(db, tenant, 'admin_invite', bale_id, token)
    row = db.get(BotAdministrator, value['id'])
    if not row or row.version != value['version'] or row.status != 'invited' or row.granted_by != tenant.owner_id:
        raise AccessDenied('دعوت دیگر معتبر نیست')
    row.status = 'active'
    audit(db, tenant, Actor(bale_id=str(bale_id)), 'admin.accepted', str(row.id))


def change_admin(db, tenant, actor, row_id, *, grants=None, disable=False, version=None):
    require(db, tenant, actor, 'admins.manage')
    row = db.get(BotAdministrator, row_id)
    if not row or row.tenant_id != tenant.id:
        raise AccessDenied('ادمین در محدودهٔ این بات نیست')
    if version != row.version:
        raise ValueError('اطلاعات تغییر کرده است؛ فهرست را دوباره دریافت کنید')
    values = {'version':row.version + 1}
    if grants is not None:
        if not set(grants) <= PERMISSIONS - {'admins.manage'}:
            raise ValueError('مجوز نامعتبر است')
        values['permissions_json'] = json.dumps(sorted(set(grants)))
    if disable:
        values.update(status='disabled', panel_owner_id=None)
    result = db.execute(update(BotAdministrator).where(BotAdministrator.id == row.id,
        BotAdministrator.version == version).values(**values).execution_options(synchronize_session=False))
    if result.rowcount != 1:
        raise ValueError('نسخهٔ دسترسی هم‌زمان تغییر کرده است')
    db.expire(row)
    audit(db, tenant, actor, 'admin.changed', f'{row.id}:{row.status}:{row.permissions_json}')


def bind_panel(db, tenant, bale_id, token):
    value = consume(db, tenant, 'panel_bind', 'account', token)
    actor = Actor(bale_id=str(bale_id))
    row = membership(db, tenant, actor)
    account = db.get(Owner, value['account_id'])
    if not row or not account or not account.is_active or account.id == tenant.owner_id:
        raise AccessDenied('اتصال حساب مجاز نیست')
    other = db.scalar(select(BotAdministrator).where(BotAdministrator.tenant_id == tenant.id,
        BotAdministrator.panel_owner_id == account.id, BotAdministrator.id != row.id))
    if other:
        raise AccessDenied('این حساب قبلاً متصل است')
    row.panel_owner_id = account.id
    audit(db, tenant, actor, 'admin.panel_bound', str(account.id))
