"""Optional internal interface: requests enqueue only; NO source fetching here."""
from __future__ import annotations

from datetime import datetime
from functools import lru_cache
import json
import os

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from core.db import session_scope
from core.feature_flags import feature_states
from core.models import Tenant
from core.property_sources import read_source_config, source_config_path
from core.settings import CSRF_COOKIE, DATABASE_URL


@lru_cache(maxsize=1)
def analytics_store():
    from intelligence.store import Store
    return Store(os.getenv("ANALYTICS_DATABASE_URL",DATABASE_URL))


def register_analytics_routes(app,web):
    def context(bot_id,actor):
        with session_scope() as db:
            tenant=web._tenant_for(db,bot_id,actor)
            if tenant.bot_type!="advisor": raise HTTPException(403,"این بات مشاور نیست")
            if actor["role"]!="superadmin" and not feature_states(db,tenant)["golden_property_scoring"]:
                raise HTTPException(403,"دسترسی هوشمند برای این بات غیرفعال است")
            tenant_id=tenant.id
        from intelligence.source import source_config
        from intelligence.store import digest
        config=source_config(read_source_config(source_config_path(bot_id)))
        return tenant_id,config,digest(config)

    async def execute(function,*args,**kwargs):
        from intelligence.queue import QueueError
        try: return await run_in_threadpool(function,*args,**kwargs)
        except QueueError as exc: raise HTTPException(exc.status,str(exc)) from None
        except (ValueError,TypeError): raise HTTPException(422,"درخواست تحلیل نامعتبر است") from None
        except SQLAlchemyError: raise HTTPException(503,"زیرساخت تحلیل در دسترس نیست؛ عملکرد عادی بات مستقل است") from None

    @app.post("/api/tenants/{bot_id}/analytics/tasks",status_code=202)
    async def submit(bot_id:str,request:Request,session:dict=Depends(web.require_owner_or_superadmin)):
        tenant_id,config,_=context(bot_id,session)
        chunks=[]; size=0
        async for chunk in request.stream():
            size+=len(chunk)
            if size>12000: raise HTTPException(413,"حداکثر اندازه درخواست ۱۲ کیلوبایت است")
            chunks.append(chunk)
        try: data=json.loads(b"".join(chunks))
        except (ValueError,UnicodeDecodeError): raise HTTPException(422,"ساختار درخواست نامعتبر است") from None
        if not isinstance(data,dict): raise HTTPException(422,"ساختار درخواست نامعتبر است")
        if not web._csrf_ok(str(data.get("csrf_token","")),request.cookies.get(CSRF_COOKIE)):
            raise HTTPException(403,"اعتبار فرم نامعتبر است")
        from intelligence.queue import enqueue
        return {"tasks":await execute(enqueue,analytics_store(),tenant_id,bot_id,config,data.get("codes"),data.get("submission_key")),
                "notice":"در صف ثبت شد؛ پردازش فقط توسط worker مستقل انجام می‌شود"}

    @app.get("/api/tenants/{bot_id}/analytics/tasks/{task_id}")
    async def task(bot_id:str,task_id:str,session:dict=Depends(web.require_owner_or_superadmin)):
        tenant_id,_,fingerprint=context(bot_id,session)
        def read():
            from intelligence.models import Task,Scope
            from intelligence.queue import task_view,QueueError
            with analytics_store().session() as db:
                row=db.scalar(select(Task).join(Scope).where(Task.id==task_id,Scope.tenant_id==tenant_id,Scope.fingerprint==fingerprint))
                if row is None: raise QueueError("کار یافت نشد",404)
                return task_view(row)
        return await execute(read)

    @app.get("/api/tenants/{bot_id}/analytics/properties/{code}")
    async def history(bot_id:str,code:str,as_of:datetime|None=None,page:int=1,session:dict=Depends(web.require_owner_or_superadmin)):
        tenant_id,_,fingerprint=context(bot_id,session)
        from intelligence.ingestion import snapshots
        from intelligence.source import codes_from
        try: normalized=codes_from([code],1)[0]
        except ValueError: raise HTTPException(422,"کد نامعتبر است") from None
        if as_of and as_of.tzinfo is None: raise HTTPException(422,"زمان باید دارای منطقه زمانی باشد")
        return {"items":await execute(snapshots,analytics_store(),tenant_id,normalized,as_of=as_of,page=page,scope_fingerprint=fingerprint)}

    @app.get("/api/admin/analytics/health")
    async def health(session:dict=Depends(web.require_superadmin)):
        from intelligence.diagnostics import health
        return await execute(health,analytics_store())
