"""Authenticated, CSRF protected adapters; no numeric destination registration API."""
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from core import management_access as access, management_service as service
from core.db import session_scope
from core.app_logging import record_log
from core.models import Tenant
from core.security import issue_csrf, verify_csrf
from core.settings import APP_BASE_URL, CSRF_COOKIE


def register_management_routes(app,web):
    role=web.require_owner_or_superadmin

    def denied(bot_id, exc):
        record_log(level="WARNING", category="management.access_denied", component="web.management",
                   bot_id=bot_id, error_type=type(exc).__name__, message="management request denied",
                   technical_detail="management authorization or target validation rejected", queued=True)
        raise HTTPException(403, str(exc)) from None

    @app.get('/panel/management')
    async def page(request:Request,session=Depends(role)):
        actor=access.panel_actor(session)
        with session_scope() as db:
            bots=[{'bot_id':t.bot_id,'display_name':t.display_name} for t in db.scalars(select(Tenant).where(Tenant.bot_type=='advisor')) if access.permissions(db,t,actor)]
        csrf=request.cookies.get(CSRF_COOKIE)
        if not verify_csrf(csrf): csrf=issue_csrf()
        response=web._user_template(request,session,'مدیریت بات و ادمین‌ها',template='management.html',bots=bots,csrf_token=csrf)
        response.set_cookie(CSRF_COOKIE,csrf,secure=APP_BASE_URL.startswith('https://'),samesite='lax')
        return response

    async def body(request):
        raw=bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw)>256_000: raise HTTPException(413,'درخواست بیش از حد بزرگ است')
        import json
        try: data=json.loads(raw)
        except ValueError: raise HTTPException(422,'داده معتبر نیست') from None
        if not isinstance(data,dict): raise HTTPException(422,'داده معتبر نیست')
        if not web._csrf_ok(str(data.get('csrf_token','')),request.cookies.get(CSRF_COOKIE)):
            raise HTTPException(403,'اعتبار فرم منقضی شده است')
        return data

    @app.get('/api/management/{bot_id}')
    async def snapshot(bot_id:str,session=Depends(role)):
        try: return service.snapshot(bot_id,access.panel_actor(session))
        except access.AccessDenied as exc: denied(bot_id, exc)

    @app.post('/api/management/{bot_id}/panel-bind')
    async def bind(bot_id:str,request:Request,session=Depends(role)):
        await body(request)
        try:
            with session_scope() as db:
                tenant=service.tenant_for(db,bot_id)
                token=access.challenge(db,tenant,'panel_bind','account',{'account_id':int(session['owner_id'])})
        except access.AccessDenied as exc: denied(bot_id, exc)
        return {'command':'/bind_panel '+token,'expires_minutes':10}

    @app.post('/api/management/{bot_id}/action')
    async def action(bot_id:str,request:Request,session=Depends(role)):
        data=await body(request)
        try: return await service.execute(bot_id,access.panel_actor(session),str(data.get('operation','')),data)
        except access.AccessDenied as exc: denied(bot_id, exc)
        except (ValueError,TypeError,KeyError): raise HTTPException(422,'اطلاعات یا نسخهٔ عملیات معتبر نیست؛ ورودی و دسترسی را بررسی کنید') from None
        except IntegrityError: raise HTTPException(409,'این مقصد یا عضویت قبلاً ثبت شده است؛ دوباره دریافت کنید') from None
