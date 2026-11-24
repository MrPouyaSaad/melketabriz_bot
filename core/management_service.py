"""Transport-neutral manager API. Panel and bot call the exact same operations."""
from __future__ import annotations
import asyncio
import json
from sqlalchemy import select
from . import management as ops, management_access as access, destinations, publishing
from .db import session_scope
from .models import (BotAdministrator, PublishingDestination, PublishingJob, Tenant)


def tenant_for(db, bot_id):
    row=db.scalar(select(Tenant).where(Tenant.bot_id==bot_id))
    if not row: raise access.AccessDenied('بات پیدا نشد')
    return row


def snapshot(bot_id,actor,module=None):
    with session_scope() as db:
        tenant=tenant_for(db,bot_id)
        grants=access.permissions(db,tenant,actor)
        if not grants: raise access.AccessDenied('دسترسی مدیریت این بات را ندارید')
        result={'bot_id':bot_id,'permissions':sorted(grants),'permission_choices':sorted(access.PERMISSIONS-{'admins.manage'}),'guide':destinations.GUIDE}
        if (module is None or module=='admins') and 'admins.view' in grants:
            result['admins']=[{'id':r.id,'bale_user_id':r.bale_user_id,'status':r.status,'version':r.version,'permissions':json.loads(r.permissions_json),'panel_bound':r.panel_owner_id is not None}
                for r in db.scalars(select(BotAdministrator).where(BotAdministrator.tenant_id==tenant.id).order_by(BotAdministrator.id).limit(100))]
        if (module is None or module=='destinations') and 'destinations.view' in grants:
            result['destinations']=[destinations.view(db,r) for r in db.scalars(select(PublishingDestination).where(PublishingDestination.tenant_id==tenant.id).limit(100))]
        # The Bale wizard uses ``publishing_jobs`` for the entity list. Keep
        # it on the same tenant-scoped query as the publishing module so
        # ``job.list`` cannot render an empty snapshot for real saved jobs.
        if (module is None or module in {'publishing','publishing_jobs'}) and 'publishing.view' in grants:
            result['jobs']=[publishing.job_view(db,r) for r in db.scalars(select(PublishingJob).where(PublishingJob.tenant_id==tenant.id).order_by(PublishingJob.id.desc()).limit(50))]
        if (module is None or module=='links') and 'links.view' in grants: result['links']=ops.links(db,tenant,actor)
        if (module is None or module=='analytics') and 'analytics.view' in grants: result['analytics']=ops.analytics(db,tenant,actor)
        if (module is None or module=='requests') and 'requests.view' in grants: result['requests']=ops.requests(db,tenant,actor)
        if (module is None or module=='settings') and 'settings.view' in grants: result['settings']=ops.settings(db,tenant,actor)
        return result


async def execute(bot_id,actor,operation,data):
    """Never derive Actor, tenant, permissions or provider chat IDs from form payloads."""
    if operation=='destination.resolve':
        return await destinations.resolve(bot_id,actor,data.get('identifier',''))
    if operation=='destination.recheck':
        return await destinations.recheck(bot_id,actor,int(data.get('id',0)))
    if operation=='job.select':
        with session_scope() as db:
            tenant=tenant_for(db,bot_id);access.require(db,tenant,actor,'publishing.create')
            if reason:=publishing.access_reason(db,tenant): raise access.AccessDenied(reason)
        return await asyncio.to_thread(publishing.select_for_publishing,bot_id,data)
    if operation=='job.preview':
        with session_scope() as db:
            tenant=tenant_for(db,bot_id);access.require(db,tenant,actor,'publishing.create')
            if reason:=publishing.access_reason(db,tenant): raise access.AccessDenied(reason)
        codes=ops.parse_codes(data.get('selection_codes') or data.get('codes',''))
        # Existing publisher snapshots at most 100 properties. Reject, never silently omit.
        if len(codes)>publishing.MAX_PROPERTIES: raise ValueError('هر برنامه حداکثر ۱۰۰ آگهی دارد؛ مجموعه را به چند برنامه تقسیم کنید')
        selection=await asyncio.to_thread(publishing.select_for_publishing,bot_id,{'mode':'codes','codes':codes})
        if data.get('selection_codes'):
            selection['source_mode']=data.get('selection_mode','codes')
            selection['source_request']=data.get('selection_request',{})
        publishing.calculate_next_run(data)
        intro,conclusion=publishing.validate_copy(data.get('intro_text',''),data.get('conclusion_text',''))
        with session_scope() as db:
            tenant=tenant_for(db,bot_id);access.require(db,tenant,actor,'publishing.create')
            request={key:data[key] for key in ('codes','destination_ids','schedule_type','scheduled_at','local_time','weekdays','intro_text','conclusion_text','interval_seconds') if key in data}
            token=access.challenge(db,tenant,'job_confirm',actor.key,{'selection':selection,'request':request})
        return {'confirmation':token,'selection':selection,'sequence':publishing.preview_sequence(selection,intro,conclusion),'timezone':publishing.TIMEZONE_NAME}
    with session_scope() as db:
        tenant=tenant_for(db,bot_id)
        if operation=='admin.invite':
            token=access.invite(db,tenant,actor,data.get('bale_user_id',''),data.get('permissions',[]))
            return {'command':'/accept_admin '+token,'expires_minutes':10}
        if operation=='admin.change':
            access.change_admin(db,tenant,actor,int(data.get('id',0)),grants=data.get('permissions'),disable=data.get('disable') is True,version=data.get('version'))
            return {'ok':True}
        if operation=='destination.challenge':
            return {'command':'/connect '+destinations.connection_challenge(db,tenant,actor),'guide':destinations.GUIDE}
        if operation.startswith('destination.'):
            return destinations.action(db,tenant,actor,int(data.get('id',0)),operation.split('.')[1],str(data.get('label','')))
        if operation=='link.create':
            return ops.create_code_link(db,tenant,actor,data.get('codes',''),str(data.get('title','مجموعهٔ آگهی‌ها')))
        if operation=='link.disable':
            ops.disable_link(db,tenant,actor,str(data.get('short_id','')));return {'ok':True}
        if operation=='job.confirm':
            access.require(db,tenant,actor,'publishing.create')
            value=access.consume(db,tenant,'job_confirm',actor.key,data.get('confirmation',''))
            return ops.save_job(db,tenant,actor,value['request'],value['selection'])
        if operation=='job.reschedule':
            return ops.reschedule_job(db,tenant,actor,int(data.get('id',0)),data.get('version',0),data)
        if operation.startswith('job.'):
            return ops.job_action(db,tenant,actor,int(data.get('id',0)),operation.split('.')[1],data.get('version',0))
        if operation=='settings.save': return ops.settings(db,tenant,actor,data.get('values',{}))
        if operation=='request.note':
            ops.request_note(db,tenant,actor,data.get('id',0),str(data.get('note','')));return {'ok':True}
        raise ValueError('عملیات پشتیبانی نمی‌شود')
