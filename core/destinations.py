"""Resolve actual Bale destinations and prove control; no test posts, no polling."""
from __future__ import annotations

import asyncio
import json
import re
from datetime import timedelta
from urllib.parse import urlsplit

from baleRobot import NetworkError, ServerError
from sqlalchemy import select
from .bale import default_client_factory
from .db import session_scope
from .models import BaleBotIdentity, PublishingDestination, PublishingDestinationProof, Tenant, utcnow
from .security import decrypt_token
from .management_access import Actor, AccessDenied, audit, challenge, consume, manager_bale_id, require

GUIDE = ('۱. بات همین مشاور را به کانال یا گروه اضافه کنید.\n'
         '۲. در کانال بات را مدیر کنید و مجوز ارسال پست را فعال کنید. در گروه دسترسی ارسال لازم است.\n'
         '۳. آیدی عمومی مانند @example یا لینک https://ble.ir/example را وارد کنید.\n'
         '۴. حساب بلهٔ شما باید در پنل احراز/متصل شده و مالک یا مدیر دارای اختیار تغییر اطلاعات مقصد باشد.\n'
         'برای گروه خصوصی، کد اتصال را با فرمان /connect در خود گروه بفرستید. لینک دعوت خصوصی قابل حدس‌زدن نیست.\n'
         'برای کانال خصوصی، تا زمانی که API راه اثبات امن و شناسهٔ مقصد را ارائه نکند، اتصال فعال نمی‌شود.\n'
         'اگر API هویت یا مجوز را ثابت نکند، مقصد در انتظار بررسی می‌ماند؛ هیچ پیام آزمایشی خودکاری ارسال نمی‌شود.')
LABELS = {'verified':'تأییدشده', 'missing_bot':'بات عضو نیست', 'not_admin':'بات مدیر نیست',
          'insufficient_permissions':'مجوز ارسال کافی نیست', 'awaiting_proof':'در انتظار اثبات کنترل',
          'unsupported':'روش یا اطلاعات مجوز پشتیبانی نمی‌شود', 'verification_failed':'بررسی ناموفق؛ دوباره تلاش کنید',
          'api_unavailable':'ارتباط با بله موقتاً برقرار نشد؛ بررسی مجدد را امتحان کنید',
          'disconnected':'قطع اتصال'}


def normalize_public(value):
    value = str(value or '').strip()
    if value.startswith('https://'):
        parsed = urlsplit(value)
        if parsed.netloc.lower() != 'ble.ir' or parsed.query or parsed.fragment:
            raise ValueError('فقط لینک عمومی https://ble.ir/username قابل قبول است')
        value = parsed.path.strip('/')
    else:
        value = value.removeprefix('@')
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{2,63}', value):
        raise ValueError('آیدی عمومی معتبر وارد کنید؛ لینک دعوت خصوصی و شناسهٔ عددی پذیرفته نمی‌شود')
    return '@' + value


async def inspect_destination(token, reference, expected_bot, manager='', *, client_factory=None):
    """All permission fields must be positive; absent fields never grant access."""
    result = {'status':'verification_failed', 'can_post':False, 'control':False}
    client = (client_factory or default_client_factory)(token)
    try:
        async with asyncio.timeout(20):
            me = await client.get_me()
            if not getattr(me, 'is_bot', False) or str(me.id) != str(expected_bot):
                return {**result, 'error':'هویت بات با بات ثبت‌شده مطابقت ندارد'}
            chat = await client.get_chat(reference)
            chat_id = str(getattr(chat, 'id', ''))
            if not re.fullmatch(r'-?[1-9][0-9]{0,19}', chat_id):
                return {**result, 'error':'شناسهٔ واقعی مقصد از API دریافت نشد'}
            kind = str(getattr(chat, 'type', ''))
            if kind not in {'group', 'supergroup', 'channel'}:
                return {**result, 'status':'unsupported'}
            result.update(chat_id=chat_id, type='group' if kind == 'supergroup' else kind,
                          title=str(getattr(chat,'title','') or 'مقصد بله')[:240],
                          username=str(getattr(chat,'username','') or '')[:160])
            member = await client.get_chat_member(chat_id, int(me.id))
            if not getattr(member,'user',None) or str(member.user.id) != str(me.id):
                return {**result, 'error':'هویت عضو بات در پاسخ API تأیید نشد'}
            status = str(member.status)
            if status in {'left','kicked','banned'}:
                return {**result, 'status':'missing_bot'}
            if status not in {'creator','administrator'}:
                return {**result, 'status':'not_admin'}
            permission = getattr(member,'can_post_messages' if kind == 'channel' else 'can_send_messages',None)
            if status == 'creator':
                permission = True
            if permission is False:
                return {**result, 'status':'insufficient_permissions'}
            # This SDK's group administrator model has no effective send flag.
            # Do not infer it from Telegram semantics or missing fields.
            if permission is not True:
                return {**result, 'status':'unsupported'}
            result['can_post'] = True
            if manager:
                human = await client.get_chat_member(chat_id, int(manager))
                identity_ok = bool(getattr(human,'user',None) and str(human.user.id) == str(manager) and not getattr(human.user,'is_bot',False))
                result['control'] = identity_ok and (human.status == 'creator' or
                    (human.status == 'administrator' and getattr(human,'can_change_info',None) is True))
            result['status'] = 'verified' if result['control'] else 'awaiting_proof'
            return result
    except asyncio.CancelledError:
        raise
    except (TimeoutError, NetworkError, ServerError):
        return {**result, 'status':'api_unavailable'}
    except Exception:
        # API failures (including 403/404) are never positive evidence.
        return {**result, 'status':'verification_failed', 'can_post':False, 'control':False}
    finally:
        await client.aclose()


def connection_challenge(db, tenant, actor):
    require(db, tenant, actor, 'destinations.create')
    manager = manager_bale_id(db, tenant, actor)
    if not manager:
        raise AccessDenied('ابتدا هویت بلهٔ مدیر را احراز یا حساب پنل را به آن متصل کنید')
    return challenge(db, tenant, 'destination', 'bale:' + manager)


async def resolve(bot_id, actor, public=None, *, verified_chat=None, challenge_token=None, client_factory=None):
    """verified_chat is accepted ONLY by the authenticated polling adapter, never HTTP input."""
    reference = normalize_public(public) if verified_chat is None else str(verified_chat)
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
        if not tenant:
            raise AccessDenied('بات پیدا نشد')
        require(db, tenant, actor, 'destinations.create')
        # Destination setup is a management operation, not a publication.
        # The subscription/feature gate remains in job creation and delivery.
        if not tenant.token_ciphertext:
            raise AccessDenied('توکن بات برای بررسی مقصد ثبت نشده است')
        if verified_chat is not None:
            consume(db, tenant, 'destination', actor.key, challenge_token)
        identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id))
        if not identity:
            raise ValueError('هویت بات ثبت نشده است')
        token, expected, manager = decrypt_token(tenant.token_ciphertext), identity.bale_bot_id, manager_bale_id(db, tenant, actor)
    result = await inspect_destination(token, reference, expected, manager, client_factory=client_factory)
    if verified_chat is not None and result.get('chat_id') != str(verified_chat):
        raise AccessDenied('شناسهٔ مقصد با پیام معتبر مطابقت ندارد')
    if not result.get('chat_id'):
        return {**result, 'message':LABELS[result['status']]}
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
        require(db, tenant, actor, 'destinations.create')
        # Binding may have changed while the network call was in flight.
        if manager_bale_id(db, tenant, actor) != manager or not tenant.token_ciphertext or decrypt_token(tenant.token_ciphertext) != token:
            raise AccessDenied('هویت مدیریت یا بات تغییر کرده است؛ بررسی را تکرار کنید')
        row = db.scalar(select(PublishingDestination).where(PublishingDestination.tenant_id == tenant.id, PublishingDestination.bale_chat_id == result['chat_id']))
        if row is not None:
            require(db, tenant, actor, 'destinations.manage')
        if row is None:
            row = PublishingDestination(tenant_id=tenant.id, bale_chat_id=result['chat_id'], destination_type=result['type'], enabled=False)
            db.add(row); db.flush()
        row.display_name, row.username = result['title'], result['username']
        row.verification_status, row.can_post = result['status'], result['can_post']
        row.verified_at, row.last_error = utcnow(), LABELS[result['status']]
        # Resolution is a review step. Saving/enabling requires explicit confirmation.
        row.enabled = False
        if result['status'] == 'verified':
            proof = db.get(PublishingDestinationProof, row.id)
            conflict = db.scalar(select(PublishingDestinationProof).where(PublishingDestinationProof.chat_key == result['chat_id']))
            if conflict and conflict.destination_id != row.id:
                row.verification_status, row.can_post = 'awaiting_proof', False
                audit(db, tenant, actor, 'destination.claim_conflict', str(row.id))
            else:
                if not proof:
                    proof = PublishingDestinationProof(destination_id=row.id, chat_key=result['chat_id'], method='api_manager_control', connected_by=actor.key)
                    db.add(proof)
                proof.manager_bale_id, proof.checked_at, proof.method = manager, utcnow(), 'api_manager_control'
                proof.tenant_owner_id = tenant.owner_id
                row.verification_method = 'api_manager_control_and_bot_permission'
        audit(db, tenant, actor, 'destination.resolved', f'{row.id}:{row.verification_status}')
        return view(db, row)


def view(db, row):
    proof = db.get(PublishingDestinationProof, row.id)
    return {'id':row.id, 'title':row.display_name, 'display_name':row.display_name, 'username':row.username,
        'type':row.destination_type, 'status':row.verification_status, 'verification_status':row.verification_status,
        'status_label':LABELS.get(row.verification_status,'نیازمند بررسی مجدد'), 'can_post':row.can_post,
        'enabled':row.enabled, 'eligible':bool(row.enabled and row.verification_status == 'verified' and row.can_post and proof and proof.tenant_owner_id == db.get(Tenant,row.tenant_id).owner_id),
        'checked_at':row.verified_at.isoformat() if row.verified_at else None,
        'connected_by':proof.connected_by if proof else '', 'permission_summary':'ارسال متن مجاز؛ مجوز آلبوم بررسی نشده' if row.can_post else 'مجوز ارسال اثبات نشده'}


async def recheck(bot_id, actor, destination_id, *, client_factory=None):
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
        require(db, tenant, actor, 'destinations.verify')
        row = db.get(PublishingDestination, destination_id)
        if not row or row.tenant_id != tenant.id:
            raise AccessDenied('مقصد متعلق به این بات نیست')
        proof = db.get(PublishingDestinationProof, row.id)
        identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id))
        token = decrypt_token(tenant.token_ciphertext)
        chat_id, manager = row.bale_chat_id, proof.manager_bale_id if proof else ''
        expected = identity.bale_bot_id if identity else ''
    result = await inspect_destination(token, chat_id, expected, manager, client_factory=client_factory)
    with session_scope() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.bot_id == bot_id))
        require(db, tenant, actor, 'destinations.verify')
        row = db.get(PublishingDestination, destination_id)
        proof = db.get(PublishingDestinationProof, destination_id)
        if result.get('chat_id') not in {None, row.bale_chat_id}:
            raise AccessDenied('هویت مقصد تغییر کرده است')
        valid_proof = bool(proof and proof.tenant_owner_id == tenant.owner_id)
        # Missing control proof must not hide a more actionable bot/API failure.
        row.verification_status = (result['status'] if valid_proof or result['status'] != 'verified'
                                   else 'awaiting_proof')
        row.can_post, row.verified_at = bool(result['can_post'] and valid_proof), utcnow()
        if row.verification_status != 'verified':
            row.enabled = False
        audit(db, tenant, actor, 'destination.rechecked', f'{row.id}:{row.verification_status}')
        return view(db,row)


def action(db, tenant, actor, row_id, operation, label='', reason=''):
    require(db, tenant, actor, 'destinations.manage')
    row = db.get(PublishingDestination, row_id)
    if not row or row.tenant_id != tenant.id:
        raise AccessDenied('مقصد در محدودهٔ این بات نیست')
    if operation == 'confirm':
        proof = db.get(PublishingDestinationProof,row.id)
        if not proof or proof.tenant_owner_id != tenant.owner_id or row.verification_status != 'verified' or not row.can_post or not row.verified_at or utcnow() - row.verified_at.replace(tzinfo=utcnow().tzinfo) > timedelta(minutes=5):
            raise AccessDenied('ابتدا کنترل مقصد و مجوزهای تازه را اثبات کنید')
        row.enabled, row.verified_by = True, actor.account_id
    elif operation in {'disable','remove'}:
        row.enabled, row.verification_status = False, 'disconnected'
        # Soft removal preserves schedules, ledger and exclusive claim history.
    elif operation == 'rename':
        if not 1 <= len(label.strip()) <= 240:
            raise ValueError('عنوان داخلی معتبر وارد کنید')
        row.display_name = label.strip()
    else:
        raise ValueError('عملیات معتبر نیست')
    audit(db,tenant,actor,'destination.'+operation,str(row.id))
    return view(db,row)


async def refresh_before_delivery(destination_id, *, client_factory=None):
    """Called once per due job, before any ledger row is claimed/sent."""
    with session_scope() as db:
        row = db.get(PublishingDestination, destination_id)
        if not row or not row.enabled:
            return False
        tenant = db.get(Tenant,row.tenant_id)
        proof = db.get(PublishingDestinationProof,row.id)
        identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id))
        if not proof or proof.tenant_owner_id != tenant.owner_id or not identity:
            row.enabled, row.verification_status = False, 'awaiting_proof'
            return False
        token, chat_id = decrypt_token(tenant.token_ciphertext), row.bale_chat_id
        manager, expected = proof.manager_bale_id, identity.bale_bot_id
    result = await inspect_destination(token,chat_id,expected,manager,client_factory=client_factory)
    with session_scope() as db:
        row = db.get(PublishingDestination,destination_id)
        tenant = db.get(Tenant,row.tenant_id)
        proof = db.get(PublishingDestinationProof,row.id)
        current_identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id))
        if not proof or proof.tenant_owner_id != tenant.owner_id or not current_identity or current_identity.bale_bot_id != expected or decrypt_token(tenant.token_ciphertext) != token:
            row.enabled, row.verification_status = False, 'awaiting_proof'
            return False
        row.verified_at = utcnow()
        row.verification_status = result['status'] if result.get('chat_id') in {None,chat_id} else 'verification_failed'
        row.can_post = result['can_post'] and result.get('chat_id') == chat_id
        if result['status'] != 'verified':
            row.enabled = False
        return bool(row.enabled and row.can_post and result['status'] == 'verified')
