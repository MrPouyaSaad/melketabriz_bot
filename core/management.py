"""Application operations shared by the Bale management wizard and panel."""
from __future__ import annotations

import json
import re
import secrets
from datetime import timedelta

from sqlalchemy import func, select, update
from . import publishing
from .management_access import Actor, AccessDenied, audit, require
from .models import (BaleBotIdentity, BotSearchLink, BotUser, Event, Lead,
                     PublishingDelivery, PublishingDestination, PublishingDestinationProof, PublishingJob, utcnow)
from .search_link_cache import mark_link_preparing, link_status
from .property_selection import MAX_CODES
from .settings import LOCAL_MINIAPP_MOCKS


def parse_codes(value, *, max_codes=None):
    raw = ' '.join(str(item) for item in value) if isinstance(value,list) else str(value or '')
    if len(raw) > 200_000:
        raise ValueError('ورودی کدها بیش از حد مجاز است')
    raw = raw.translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩','01234567890123456789'))
    codes = list(dict.fromkeys(re.split(r'[\s,،;؛]+',raw.strip())))
    valid_code = lambda code: bool(re.fullmatch(r'[0-9]{1,32}', code) or (LOCAL_MINIAPP_MOCKS and re.fullmatch(r'TEST-[0-9]{1,32}', code)))
    if not codes or not codes[0] or any(not valid_code(code) for code in codes):
        raise ValueError('کدهای معتبر را با فاصله، ویرگول یا خط جدید وارد کنید')
    limit = max(1, min(int(max_codes or MAX_CODES), MAX_CODES))
    if len(codes) > limit:
        raise ValueError(f'حداکثر {limit} کد یکتا مجاز است')
    return codes


def code_link_policy(tenant) -> tuple[bool, int]:
    """Return the server-enforced code-link flag and per-link capacity."""
    try:
        config = json.loads(tenant.config_json or "{}")
    except (TypeError, ValueError):
        config = {}
    if not isinstance(config, dict):
        config = {}
    enabled = config.get("code_links_enabled", True)
    if isinstance(enabled, str):
        enabled = enabled.strip().lower() not in {"0", "false", "no", "off"}
    else:
        enabled = True if enabled is None else bool(enabled)
    try:
        limit = int(config.get("code_links_max_codes", MAX_CODES))
    except (TypeError, ValueError):
        limit = MAX_CODES
    return bool(enabled), max(1, min(limit, MAX_CODES))


def bale_link(username, short_id):
    if not re.fullmatch(r'[A-Za-z0-9_]{3,64}',str(username).lstrip('@')) or not re.fullmatch(r'[A-Za-z0-9_-]{1,40}',short_id):
        raise ValueError('نام کاربری واقعی بات در بله ثبت نشده است')
    return f'https://ble.ir/{username.lstrip("@")}?' + 'start=' + short_id


def _new_short_id(db, bot_id: str) -> str:
    for _ in range(8):
        candidate = secrets.token_urlsafe(7).rstrip("=")
        if not db.scalar(select(BotSearchLink.id).where(
                BotSearchLink.bot_id == bot_id,
                BotSearchLink.short_id == candidate)):
            return candidate
    raise ValueError("short id generation failed")


def create_filter_link(db, tenant, actor, filters, title="search link",
                       expires_at=None, *, cache_marker=None,
                       created_by=None):
    """Persist a validated filter link through the shared cache pipeline."""
    require(db, tenant, actor, "links.create")
    if not isinstance(filters, dict) or filters.get("mode") != "filters":
        raise ValueError("invalid search filters")
    if not 1 <= len(str(title or "").strip()) <= 200:
        raise ValueError("invalid link title")
    identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id))
    username = identity.username if identity else ""
    bale_link(username, "check")
    row = BotSearchLink(
        bot_id=tenant.bot_id,
        short_id=_new_short_id(db, tenant.bot_id),
        title=str(title).strip(),
        filters_json=json.dumps(filters, ensure_ascii=False),
        created_by=tenant.owner_id if created_by is None else created_by,
        expires_at=expires_at,
    )
    db.add(row)
    db.flush()
    (cache_marker or mark_link_preparing)(tenant.bot_id, row.short_id,
                                         filters, tenant.environment)
    audit(db, tenant, actor, "link.created", row.short_id)
    return row


def create_code_link(db, tenant, actor, codes, title='مجموعهٔ آگهی‌ها', expires_at=None, *, reuse=True, cache_marker=None):
    require(db,tenant,actor,'links.create')
    enabled, max_codes = code_link_policy(tenant)
    if not enabled:
        raise AccessDenied('ساخت لینک ثابت با کد برای این بات غیرفعال است')
    codes = parse_codes(codes, max_codes=max_codes)
    if not 1 <= len(title.strip()) <= 200:
        raise ValueError('عنوان معتبر وارد کنید')
    identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id))
    username = identity.username if identity else ''
    bale_link(username,'check')
    filters = {'mode':'codes','codes':codes}
    # Reuse exactly equal active code collections within this bot only.
    rows = db.scalars(select(BotSearchLink).where(BotSearchLink.bot_id == tenant.bot_id,BotSearchLink.is_active.is_(True)).order_by(BotSearchLink.id.desc()).limit(500)).all()
    row = next((item for item in rows if json.loads(item.filters_json) == filters and item.expires_at is None and expires_at is None),None) if reuse else None
    if row is None:
        row = BotSearchLink(bot_id=tenant.bot_id,short_id=_new_short_id(db, tenant.bot_id),title=title.strip(),
            filters_json=json.dumps(filters,ensure_ascii=False),created_by=actor.account_id or tenant.owner_id,
            created_by_bale_id=str(actor.bale_id or ''), content_version=1, expires_at=expires_at)
        db.add(row); db.flush()
        (cache_marker or mark_link_preparing)(tenant.bot_id,row.short_id,filters,tenant.environment)
        audit(db,tenant,actor,'link.created',row.short_id)
    status=link_status(tenant.bot_id,row.short_id,filters,tenant.environment)
    safe_status={key:status.get(key) for key in ('status','missing_codes','temporary_failed_codes','result_count')}
    return {'short_id':row.short_id,'url':bale_link(username,row.short_id),'codes':codes,'title':row.title,
            'content_version': int(row.content_version or 1), 'preparation':safe_status}


def update_link(db, tenant, actor, short_id, filters, title, expires_at, expected_version, *, cache_marker=None):
    """Atomically replace a code collection while retaining its public ID."""
    require(db, tenant, actor, 'links.manage')
    enabled, max_codes = code_link_policy(tenant)
    if not enabled:
        raise AccessDenied('مدیریت لینک ثابت با کد برای این بات غیرفعال است')
    if not isinstance(filters, dict) or filters.get('mode') != 'codes':
        raise ValueError('این عملیات فقط برای مجموعه کد آگهی است')
    codes = parse_codes(filters.get('codes'), max_codes=max_codes)
    title = str(title or '').strip()
    if not 1 <= len(title) <= 200:
        raise ValueError('عنوان معتبر وارد کنید')
    try:
        expected = int(expected_version)
    except (TypeError, ValueError):
        raise ValueError('نسخهٔ لینک معتبر نیست') from None
    row = db.scalar(select(BotSearchLink).where(
        BotSearchLink.bot_id == tenant.bot_id,
        BotSearchLink.short_id == str(short_id),
    ))
    if row is None:
        raise AccessDenied('لینک در این بات پیدا نشد')
    current = json.loads(row.filters_json or '{}')
    if current.get('mode') != 'codes':
        raise ValueError('این لینک مجموعه کد آگهی نیست')
    next_filters = {'mode': 'codes', 'codes': codes}
    result = db.execute(update(BotSearchLink).where(
        BotSearchLink.id == row.id,
        BotSearchLink.content_version == expected,
        BotSearchLink.is_active.is_(True),
    ).values(
        title=title,
        filters_json=json.dumps(next_filters, ensure_ascii=False),
        expires_at=expires_at,
        content_version=expected + 1,
        updated_at=utcnow(),
    ).execution_options(synchronize_session=False))
    if result.rowcount != 1:
        raise ValueError('نسخهٔ لینک تغییر کرده است؛ فهرست را دوباره دریافت کنید')
    db.expire(row)
    (cache_marker or mark_link_preparing)(tenant.bot_id, row.short_id, next_filters, tenant.environment)
    audit(db, tenant, actor, 'link.updated', f'{row.short_id}:{expected + 1}')
    return row


def links(db,tenant,actor):
    require(db,tenant,actor,'links.view')
    identity=db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == tenant.id))
    return [{'short_id':r.short_id,'title':r.title,'active':r.is_active,'content_version':int(r.content_version or 1),'url':bale_link(identity.username if identity else '',r.short_id)}
        for r in db.scalars(select(BotSearchLink).where(BotSearchLink.bot_id==tenant.bot_id).order_by(BotSearchLink.id.desc()).limit(50))]


def disable_link(db,tenant,actor,short_id):
    require(db,tenant,actor,'links.manage')
    row=db.scalar(select(BotSearchLink).where(BotSearchLink.bot_id==tenant.bot_id,BotSearchLink.short_id==short_id))
    if not row: raise AccessDenied('لینک در این بات پیدا نشد')
    row.is_active=False
    audit(db,tenant,actor,'link.disabled',short_id)


def save_job(db,tenant,actor,payload,selection):
    require(db,tenant,actor,'publishing.create')
    if reason := publishing.access_reason(db,tenant): raise AccessDenied(reason)
    ids = [int(i) for i in payload.get('destination_ids',[])]
    if not 1 <= len(ids) <= publishing.MAX_DESTINATIONS or len(ids) != len(set(ids)):
        raise ValueError('۱ تا ۲۰ مقصد یکتا انتخاب کنید')
    for key in ids:
        dest=db.get(PublishingDestination,key)
        if not dest or publishing.destination_access_reason(db,dest,tenant) or not db.get(PublishingDestinationProof,key):
            raise AccessDenied('مقصد فاقد اثبات کنترل یا مجوز انتشار معتبر است')
    creator_bale_id = actor.bale_id
    if not creator_bale_id and actor.account_id != tenant.owner_id:
        from .management_access import membership as admin_membership
        member = admin_membership(db,tenant,actor)
        creator_bale_id = member.bale_user_id if member else ''
    # A platform operator acts on behalf of the selected tenant; the durable
    # ownership gate must remain bound to its owner, not the operator account.
    job=publishing.create_job(db,tenant,tenant.owner_id,payload,selection,
                              creator_bale_id=creator_bale_id)
    audit(db,tenant,actor,'job.created',str(job.id))
    return publishing.job_view(db,job)


def job_action(db,tenant,actor,job_id,operation,version):
    require(db,tenant,actor,'publishing.cancel' if operation=='cancel' else 'publishing.edit')
    row=db.get(PublishingJob,int(job_id))
    if not row or row.tenant_id != tenant.id: raise AccessDenied('برنامه متعلق به این بات نیست')
    if row.version != int(version): raise ValueError('نسخهٔ برنامه تغییر کرده است؛ دوباره دریافت کنید')
    if operation not in {'pause','resume','cancel','retry_failed'}: raise ValueError('عملیات معتبر نیست')
    locked=db.execute(update(PublishingJob).where(PublishingJob.id==row.id,PublishingJob.version==int(version),
        PublishingJob.status==row.status).values(version=int(version)+1).execution_options(synchronize_session=False))
    if locked.rowcount!=1: raise ValueError('برنامه هم‌زمان تغییر کرده است')
    if operation=='resume':
        if reason := publishing.access_reason(db,tenant,job=row): raise AccessDenied(reason)
        if row.status not in {'draft','paused','partial_failure'}: raise ValueError('این برنامه قابل ادامه نیست')
        for dest_id in publishing._destination_ids(row):
            dest=db.get(PublishingDestination,dest_id)
            if not dest or publishing.destination_access_reason(db,dest,tenant) or not db.get(PublishingDestinationProof,dest_id):
                raise AccessDenied('مقصد مجاز نیست')
        at=row.scheduled_at_utc or utcnow()+timedelta(seconds=1)
        if row.schedule_type!='one_time':
            at=publishing._next_recurring_at(row.schedule_type,row.local_time,json.loads(row.weekdays_json),after=utcnow())
        row.next_run_at=max(publishing._utc(at),utcnow()+timedelta(seconds=1))
        row.status='scheduled';row.last_error=None
        db.execute(update(PublishingDelivery).where(PublishingDelivery.job_id==row.id,PublishingDelivery.status=='failed').values(status='pending',next_attempt_at=utcnow()))
    elif operation=='retry_failed':
        if row.status not in {'partial_failure','paused'}: raise ValueError('فقط برنامهٔ دارای خطاهای قابل‌تکرار مجاز است')
        if db.scalar(select(PublishingDelivery.id).where(PublishingDelivery.job_id==row.id,PublishingDelivery.uncertain.is_(True)).limit(1)):
            raise ValueError('برنامه تحویل با نتیجهٔ نامشخص دارد؛ ابتدا گزارش را بررسی کنید و آن را خودکار تکرار نکنید')
        failed=db.scalars(select(PublishingDelivery).where(PublishingDelivery.job_id==row.id,
            PublishingDelivery.uncertain.is_(False),
            PublishingDelivery.error_type.in_(['provider_rejected','provider_rejected_or_local_error','companion_text_rejected']),
            ((PublishingDelivery.status=='failed') | ((PublishingDelivery.status=='partial') &
             (PublishingDelivery.media_delivery_status=='sent') & (PublishingDelivery.text_delivery_status=='pending'))))).all()
        if not failed: raise ValueError('خطای قطعی و ایمنی برای تکرار نیست؛ نتیجه نامشخص را تکرار نکنید')
        for item in failed:
            item.status='partial' if item.media_delivery_status=='sent' else 'pending'
            item.attempts=0;item.next_attempt_at=utcnow();item.error=None;item.error_type=None
        row.status='scheduled';row.next_run_at=utcnow();row.last_error=None
    elif operation=='pause':
        if row.status not in {'running','scheduled'}: raise ValueError('برنامه قابل توقف نیست')
        row.status='paused'
    else:
        if row.status in {'completed','cancelled'}: raise ValueError('برنامه قبلاً نهایی شده است')
        row.status='cancelled'
        db.execute(update(PublishingDelivery).where(PublishingDelivery.job_id==row.id,PublishingDelivery.status.in_(['pending','failed','partial'])).values(status='cancelled'))
    row.version+=1
    audit(db,tenant,actor,'job.'+operation,str(row.id))
    return publishing.job_view(db,row)


def analytics(db,tenant,actor):
    require(db,tenant,actor,'analytics.view')
    return {'users':db.scalar(select(func.count()).select_from(BotUser).where(BotUser.bot_id==tenant.bot_id)),
            'events':db.scalar(select(func.count()).select_from(Event).where(Event.bot_id==tenant.bot_id))}


def reschedule_job(db,tenant,actor,job_id,version,payload):
    require(db,tenant,actor,'publishing.edit')
    row=db.get(PublishingJob,int(job_id))
    if not row or row.tenant_id!=tenant.id: raise AccessDenied('برنامه متعلق به این بات نیست')
    if row.status not in {'draft','scheduled','paused'} or row.version!=int(version): raise ValueError('این نسخهٔ برنامه قابل ویرایش نیست')
    has_delivery=db.scalar(select(PublishingDelivery.id).where(PublishingDelivery.job_id==row.id,PublishingDelivery.status.in_(['sent','sending','uncertain'])).limit(1))
    has_album=db.scalar(select(PublishingDelivery.id).where(PublishingDelivery.job_id==row.id,PublishingDelivery.media_delivery_status=='sent').limit(1))
    if has_delivery or has_album:
        raise ValueError('برنامه دارای ارسال انجام‌شده یا نامطمئن است؛ به‌جای ویرایش برنامهٔ تازه بسازید')
    if reason:=publishing.access_reason(db,tenant,job=row): raise AccessDenied(reason)
    next_run=publishing.calculate_next_run(payload)
    if next_run<=utcnow(): raise ValueError('زمان باید در آینده باشد')
    changed=db.execute(update(PublishingJob).where(PublishingJob.id==row.id,PublishingJob.version==int(version),PublishingJob.status==row.status)
        .values(version=int(version)+1).execution_options(synchronize_session=False))
    if changed.rowcount!=1: raise ValueError('برنامه هم‌زمان تغییر کرده است')
    db.execute(update(PublishingDelivery).where(PublishingDelivery.job_id==row.id,PublishingDelivery.status.in_(['pending','failed'])).values(status='cancelled'))
    row.version+=1;row.schedule_type=payload.get('schedule_type','one_time');row.local_time=payload.get('local_time','00:00')
    row.weekdays_json=json.dumps(payload.get('weekdays',[]));row.scheduled_at_utc=next_run if row.schedule_type=='one_time' else None
    row.next_run_at=next_run;row.status='scheduled';row.last_error=None
    row.delivery_format=2
    publishing._add_run_deliveries(db,row,run_key='run-'+secrets.token_hex(16))
    audit(db,tenant,actor,'job.rescheduled',str(row.id))
    return publishing.job_view(db,row)


def requests(db,tenant,actor):
    require(db,tenant,actor,'requests.view')
    return [{'id':r.id,'type':r.lead_type,'payload':json.loads(r.payload_json),'created_at':r.created_at.isoformat()}
        for r in db.scalars(select(Lead).where(Lead.bot_id==tenant.bot_id).order_by(Lead.id.desc()).limit(20))]


def request_note(db,tenant,actor,row_id,note):
    require(db,tenant,actor,'requests.manage')
    row=db.get(Lead,int(row_id))
    if not row or row.bot_id!=tenant.bot_id: raise AccessDenied('درخواست متعلق به این بات نیست')
    if not 1<=len(note.strip())<=1000: raise ValueError('یادداشت باید بین ۱ تا ۱۰۰۰ نویسه باشد')
    audit(db,tenant,actor,'request.note',json.dumps({'id':row.id,'note':note},ensure_ascii=False))


def settings(db,tenant,actor,values=None):
    require(db,tenant,actor,'settings.edit' if values is not None else 'settings.view')
    cfg=json.loads(tenant.config_json or '{}')
    if values is not None:
        if set(values)-{'advisor_name','advisor_phone'}: raise ValueError('فقط نام و تلفن مشاور قابل تغییر است')
        for key,value in values.items():
            value=str(value).strip()
            if not 1<=len(value)<=100: raise ValueError('نام یا تلفن معتبر نیست')
            if key=='advisor_phone' and not re.fullmatch(r'09[0-9]{9}',value): raise ValueError('تلفن همراه ۱۱ رقمی وارد کنید')
            cfg[key]=value
        tenant.config_json=json.dumps(cfg,ensure_ascii=False)
        audit(db,tenant,actor,'settings.changed',','.join(values))
    return {key:cfg.get(key,'') for key in ('advisor_name','advisor_phone')}
