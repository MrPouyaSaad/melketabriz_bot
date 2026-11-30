"""Permission-aware private management UX. Drafts only; never a second scheduler."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import unicodedata
import re
from contextvars import ContextVar
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from core import management_access as access, management_service as service, destinations
from core.db import session_scope
from core.miniapp import is_bale_web_app_url, issue_launch
from core.settings import MINIAPP_BASE_URL
from core.models import Tenant
from core import platform_admin
from ..send import send_text, get_client
from ..keyboards import kb, main_reply

ENTRY='🛠 مدیریت و ابزارها'
MENU_TITLE='🛠 مدیریت و ابزارها'
CONTENT_RAW_PROMPT='مشخصات ملک رو برام بفرست. لازم نیست متن آماده داشته باشی؛ هر اطلاعاتی از ملک داری، حتی نامرتب و ناقص، ارسال کن. من کمکت می‌کنم مزیت‌هاشو پیدا کنیم و محتوای تبلیغاتی بسازیم.'
CONTENT_ADVANTAGES_TITLE='مزیت‌های این ملک را انتخاب کنید. می‌توانید چند گزینه را انتخاب کنید.'
CONTENT_OTHER_PROMPT='مزیت دیگه‌ای هم داره که توی فهرست نبود؟ اختیاریه.'
BACK_LABEL='⬅️ بازگشت'
_inputs={}
_content_sessions={}
_screen_messages={}
_selected_target = ContextVar('management_selected_target', default=None)
MODULES=[('admins','👥 ادمین‌ها','admins.view'),('destinations','📢 کانال‌ها و گروه‌ها','destinations.view'),
         ('publishing','📅 ارسال زمان‌دار','publishing.view'),('links','🔗 لینک‌ساز','links.view'),
         ('analytics','📊 آمار بات','analytics.view'),('requests','📋 درخواست‌ها','requests.view'),('settings','⚙️ تنظیمات بات','settings.view')]
MODULE_PERMISSIONS={
    'admins': {'admins.view','admins.manage'},
    'destinations': {'destinations.view','destinations.create','destinations.verify','destinations.manage'},
    'publishing': {'publishing.view','publishing.create','publishing.edit','publishing.cancel'},
    'links': {'links.view','links.create','links.manage'},
    'analytics': {'analytics.view'},
    'requests': {'requests.view','requests.manage'},
    'settings': {'settings.view','settings.edit'},
}
PERMISSION_LABELS={
    'analytics.view':'آمار', 'requests.view':'مشاهده درخواست‌ها', 'requests.manage':'مدیریت درخواست‌ها',
    'links.create':'ساخت لینک', 'links.view':'مشاهده لینک‌ها', 'links.manage':'مدیریت لینک‌ها',
    'publishing.view':'مشاهده انتشار', 'publishing.create':'ساخت برنامه',
    'publishing.edit':'ویرایش برنامه', 'publishing.cancel':'لغو برنامه',
    'destinations.view':'مشاهده مقصدها', 'destinations.create':'افزودن مقصد',
    'destinations.verify':'بررسی مقصد', 'destinations.manage':'مدیریت مقصدها',
    'settings.view':'مشاهده تنظیمات', 'settings.edit':'ویرایش تنظیمات', 'admins.view':'مشاهده ادمین‌ها',
}
STATUS_LABELS={'active':'فعال','invited':'دعوت‌شده','disabled':'غیرفعال','verified':'تأییدشده',
               'pending':'در انتظار','awaiting_proof':'نیازمند اثبات','scheduled':'زمان‌بندی‌شده',
               'running':'در حال اجرا','paused':'متوقف','partial_failure':'خطای جزئی',
               'completed':'تکمیل‌شده','cancelled':'لغوشده','draft':'پیش‌نویس'}
SCHEDULE_LABELS={'one_time':'یک‌بار','daily':'روزانه','weekly':'هفتگی'}
DESTINATION_TYPES={'channel':'کانال','group':'گروه','supergroup':'گروه'}


def _lifecycle_log(category, *, level='INFO', error_type=None, technical_detail=None):
    """Record bounded management lifecycle facts without message/user data."""
    try:
        from core.app_logging import record_log
        record_log(level=level, category=category, component='bot.management',
                   bot_id=source_bot_id(), error_type=error_type,
                   message='management lifecycle event',
                   technical_detail=technical_detail, queued=True)
    except Exception:
        # Observability must never change message routing or authorization.
        return


def is_management_entry(value: str) -> bool:
    normalized = unicodedata.normalize('NFKC', str(value or '')).replace('ي','ی').replace('ك','ک').replace('\u200c',' ')
    normalized = re.sub(r'\s+', ' ', normalized).strip()
    return normalized in {'🛠 مدیریت و ابزارها', 'مدیریت و ابزارها', '🛠 مدیریت بات', 'مدیریت بات'}


async def _management_error(chat: object, exc: Exception) -> None:
    if isinstance(exc, access.AccessDenied):
        from core.app_logging import record_log
        record_log(level="WARNING", category="management.access_denied", component="bot.management",
                   bot_id=source_bot_id(), error_type=type(exc).__name__, message="management request denied",
                   technical_detail="permission or target validation rejected", queued=True)
        await send_text(chat, 'دسترسی مدیریت تأیید نشد: '+str(exc))
        return
    logging.getLogger(__name__).exception('Management flow failed', exc_info=exc)
    message = ('بخش مدیریت به به‌روزرسانی پایگاه داده نیاز دارد؛ لطفاً به مدیر سامانه اطلاع دهید.'
               if isinstance(exc, SQLAlchemyError) else
               'عملیات مدیریت موقتاً انجام نشد؛ دوباره تلاش کنید یا به مدیر سامانه اطلاع دهید.')
    await send_text(chat, message)


_runtime_credential_fingerprint: bytes | None = None


def bind_runtime_credential(token: str) -> None:
    """Remember only the fingerprint of the token used by this poller."""
    import hashlib
    global _runtime_credential_fingerprint
    _runtime_credential_fingerprint = hashlib.sha256(token.encode("utf-8")).digest()


def _runtime_fingerprint() -> bytes:
    if _runtime_credential_fingerprint is None:
        raise access.AccessDenied("بات مبدأ برای راه‌اندازی مینی‌اپ آماده نیست")
    return _runtime_credential_fingerprint


def source_bot_id(): return os.getenv('BOT_RUNTIME_ID','tenant_001')


def bot_id():
    selected = _selected_target.get()
    return selected[2] if selected else source_bot_id()


def _select_target(actor, target):
    with session_scope() as db:
        platform_admin.select_target(db, actor, source_bot_id=source_bot_id(), bot_id=target)
    _selected_target.set((actor.key, source_bot_id(), target))


def _check_selected(actor):
    selected = _selected_target.get()
    if selected:
        if selected[:2] != (actor.key, source_bot_id()):
            raise access.AccessDenied('زمینهٔ انتخاب بات معتبر نیست')
        with session_scope() as db:
            platform_admin.require_platform_admin(db, actor)


def can_manage(user_id):
    with session_scope() as db:
        if platform_admin.is_platform_admin(db, access.Actor(bale_id=str(user_id))):
            return True
        tenant=db.scalar(select(Tenant).where(Tenant.bot_id==bot_id()))
        return bool(tenant and access.permissions(db,tenant,access.Actor(bale_id=str(user_id))))


def callback(actor,operation,data=None):
    _check_selected(actor)
    with session_scope() as db:
        tenant=service.tenant_for(db,source_bot_id())
        token=access.challenge(db,tenant,'callback',actor.key,{'operation':operation,'data':data or {},
            'source_bot_id':source_bot_id(),'bot_id':bot_id(), 'platform_context':_selected_target.get() is not None})
    return 'mg:'+token


def miniapp_button(actor, feature):
    """Build a safe Mini App action for the current base URL.

    A local HTTP URL is valid for the desktop-browser test flow, but it is not
    valid in Bale's ``web_app`` field.  In that case return a normal callback
    button instead of issuing a launch challenge that Bale will reject.
    """
    _check_selected(actor)
    if feature not in {'publishing','links','central'}:
        raise ValueError('مینی‌اپ نامعتبر است')
    with session_scope() as db:
        tenant = service.tenant_for(db,bot_id())
        if feature == 'central':
            platform_admin.require_platform_admin(db,actor)
        else:
            access.require(db,tenant,actor,{'publishing':'publishing.view','links':'links.view'}[feature])
    labels = {
        'publishing': '🚀 باز کردن ارسال زمان‌دار',
        'links': '🚀 باز کردن لینک‌ساز',
        'central': '🚀 مینی‌اپ مدیریت مرکزی',
    }
    if not is_bale_web_app_url():
        from core.app_logging import record_log
        record_log(level="INFO", category="miniapp.local_fallback", bot_id=bot_id(),
                   message="Public HTTPS Mini App URL unavailable; safe local callback used")
        local_labels = {
            'publishing': 'تست محلی ارسال زمان‌دار',
            'links': 'تست محلی لینک‌ساز',
            'central': 'تست محلی مدیریت مرکزی',
        }
        return {'text': local_labels[feature],
                'callback_data': callback(actor, 'miniapp.local', {'feature': feature})}
    with session_scope() as db:
        tenant = service.tenant_for(db, bot_id())
        url = issue_launch(db, tenant, actor, feature, source_bot_id=source_bot_id(),
                           source_runtime_fingerprint=_runtime_fingerprint())
    return {'text': labels[feature], 'web_app': {'url': url}}


def _button_rows(actor, buttons):
    """Pack ordinary actions into two columns and keep important actions wide."""
    rows=[]; pair=[]
    for item in buttons:
        if isinstance(item, dict):
            if pair: rows.append(pair); pair=[]
            rows.append([item])
            continue
        label,op,data,*rest=item
        full=bool(rest[0]) if rest else False
        # Long labels are deliberately full width; Bale controls the final pixel width.
        full = full or op in {'menu','exit','confirm','execute'}
        if len(str(label)) > 30:
            full=True
        value=(str(label),callback(actor,op,data))
        if full:
            if pair: rows.append(pair); pair=[]
            rows.append([value])
        else:
            pair.append(value)
            if len(pair)==2:
                rows.append(pair); pair=[]
    if pair: rows.append(pair)
    return rows


def _pair_rows(actor, buttons):
    """Pack actions into two columns while honoring explicitly wide actions."""
    values=[]
    rows=[]
    pair=[]
    for item in buttons:
        if isinstance(item, dict):
            if pair: rows.append(pair); pair=[]
            rows.append([item])
        else:
            label,op,data,*rest=item
            value=(str(label),callback(actor,op,data))
            if rest and rest[0]:
                if pair: rows.append(pair); pair=[]
                rows.append([value])
            else:
                pair.append(value)
                if len(pair)==2:
                    rows.append(pair); pair=[]
    if pair: rows.append(pair)
    return rows


async def screen(chat,actor,title,buttons,cancel=True,back=True,pair=False):
    _check_selected(actor)
    if _selected_target.get():
        with session_scope() as db:
            target = service.tenant_for(db,bot_id())
            title = f'مدیریت بات: {target.display_name}\nشناسه: {target.bot_id} · وضعیت: {target.status}\n' + title
        if not any(isinstance(item,(tuple,list)) and item[1]=='platform.list' for item in buttons):
            buttons = [*buttons, ('🔎 انتخاب بات دیگر','platform.list',{},True)]
    rows=_pair_rows(actor,buttons) if pair else _button_rows(actor,buttons)
    has_menu=any(isinstance(item, (list, tuple)) and len(item)>=2 and item[1]=='menu' for item in buttons)
    if back and not str(title).startswith('🛠 مدیریت') and not has_menu:
        rows.append([(BACK_LABEL,callback(actor,'menu'))])
    if cancel:
        rows.append([('لغو عملیات و بازگشت به مشتری',callback(actor,'exit'))])
    markup=kb(rows)
    key=(source_bot_id(),actor.bale_id,str(chat))
    message_id=_screen_messages.get(key)
    client=get_client()
    if message_id and client and hasattr(client,'edit_message_text'):
        try:
            await client.edit_message_text(chat_id=chat,message_id=message_id,text=title,reply_markup=markup)
            sess = _content_sessions.get(key)
            if sess is not None:
                sess['active_message_id'] = message_id
            _lifecycle_log('management.message.edited')
            return
        except Exception:
            _screen_messages.pop(key,None)
            sess = _content_sessions.get(key)
            if sess is not None:
                sess['active_message_id'] = None
    result=await send_text(chat,title,reply_markup=markup)
    new_id=getattr(result,'message_id',None) if result is not None else None
    if new_id is not None:
        _screen_messages[key]=new_id
        sess = _content_sessions.get(key)
        if sess is not None:
            sess['active_message_id'] = new_id
        _lifecycle_log('management.message.sent')
    else:
        sess = _content_sessions.get(key)
        if sess is not None:
            sess['active_message_id'] = None
        _lifecycle_log('management.send.failed', level='ERROR', error_type='MessageSendFailed')


def _page(items,page,size=10):
    page=max(1,int(page or 1)); total=max(1,(len(items)+size-1)//size)
    return items[(page-1)*size:page*size],page,total


def _add_pagination(buttons,op,page,total,data=None):
    if page>1: buttons.append(('صفحه قبل',op,{**(data or {}),'page':page-1}))
    if page<total: buttons.append(('صفحه بعد',op,{**(data or {}),'page':page+1}))


def _module_visible(grants,name):
    return bool(set(grants) & MODULE_PERMISSIONS.get(name,set()))


def _status_icon(row):
    status=row.get('status','')
    if status in {'verified','active','scheduled','running'}: return '✅'
    if status in {'pending','invited','awaiting_proof'}: return '⏳'
    return '⚠️'


def _analytics_text(values):
    if not values: return 'داده‌ای ثبت نشده است.'
    labels={'users':'کاربران','events':'تعاملات'}
    return '\n'.join(f'{labels.get(key,key)}: {value}' for key,value in values.items())


def _settings_text(values):
    labels={'advisor_name':'نام مشاور','advisor_phone':'شماره تماس'}
    return '\n'.join(f"{labels.get(key,key)}: {value or 'ثبت نشده'}" for key,value in values.items()) or 'تنظیمی ثبت نشده است.'


def input_step(chat,actor,step,data=None):
    # Only short-lived conversational drafts; actual jobs persist in publisher DB.
    now=time.monotonic()
    for key,value in list(_inputs.items()):
        if value[0]<now: _inputs.pop(key,None)
    if len(_inputs)>=500: raise ValueError('مدیریت موقتاً شلوغ است؛ دوباره تلاش کنید')
    _inputs[(source_bot_id(),actor.bale_id,str(chat))]=(now+600,step,{**(data or {}),
        '_target_bot_id':bot_id(), '_platform_context':_selected_target.get() is not None})


async def ask(chat,actor,title,step,data=None):
    input_step(chat,actor,step,data)
    await screen(chat,actor,title,[])


async def show(chat,actor,module='menu',page=1):
    _check_selected(actor)
    snapshot_module={'publishing_jobs':'publishing','link_list':'links','admin_pending':'admins'}.get(module,module)
    state=service.snapshot(bot_id(),actor,snapshot_module)
    grants=set(state['permissions']);buttons=[]
    if module=='menu':
        for name,label,_ in MODULES:
            if _module_visible(grants,name): buttons.append((label,name,{}))
        if can_manage(actor.bale_id): buttons.append(('✍️ محتواساز','content',{}))
        await screen(chat,actor,MENU_TITLE+'\nبخش موردنظرتان را انتخاب کنید.',buttons,pair=True);return
    permission_module={'admin_pending':'admins','link_list':'links','publishing_jobs':'publishing'}.get(module,module)
    if not _module_visible(grants, permission_module):
        raise access.AccessDenied('مجوز مشاهدهٔ این بخش را ندارید')
    if module=='admins':
        rows=[row for row in state.get('admins',[]) if row['status']=='active']
        visible,cur,total=_page(rows,page)
        title='👥 مدیریت ادمین‌ها\nیک ادمین را برای مشاهدهٔ جزئیات انتخاب کنید.'
        if not visible: title+='\nادمین فعالی ثبت نشده است.'
        for row in visible:
            buttons.append((f"👤 {row['bale_user_id']}",'admin.select',{'id':row['id'],'version':row['version']}))
        _add_pagination(buttons,'admins.list',cur,total)
        if 'admins.manage' in grants:
            buttons.append(('➕ افزودن ادمین','admin.start',{},True))
            if any(row['status']=='invited' for row in state.get('admins',[])):
                buttons.append(('📨 دعوت‌های در انتظار','admin.pending',{}))
        buttons.append((BACK_LABEL,'menu',{}))
    elif module=='admin_pending':
        rows=[row for row in state.get('admins',[]) if row['status']=='invited']
        visible,cur,total=_page(rows,page)
        title='📨 دعوت‌های در انتظار\nیک دعوت را برای مشاهدهٔ وضعیت انتخاب کنید.'
        for row in visible: buttons.append((f"👤 {row['bale_user_id']}",'admin.select',{'id':row['id'],'version':row['version']}))
        _add_pagination(buttons,'admin.pending',cur,total)
        buttons.append((BACK_LABEL,'admins',{}))
    elif module=='destinations':
        rows=state.get('destinations',[]);visible,cur,total=_page(rows,page)
        title='📢 مقصدهای انتشار\nیک کانال یا گروه را برای مشاهدهٔ جزئیات انتخاب کنید.'
        if not visible: title+='\nمقصدی ثبت نشده است.'
        for row in visible:
            label=f"{_status_icon(row)} {str(row.get('title') or 'مقصد')[:28]}"
            buttons.append((label,'destination.select',{'id':row['id']}))
        _add_pagination(buttons,'destinations.list',cur,total)
        if 'destinations.create' in grants: buttons.append(('➕ افزودن مقصد','destination.start',{},True))
        buttons.append(('📖 راهنمای اتصال','destination.help',{}))
        buttons.append((BACK_LABEL,'menu',{}))
    elif module=='links':
        title='🔗 لینک‌ساز\nیک گزینه را انتخاب کنید.'
        if 'links.create' in grants: buttons.append(miniapp_button(actor, 'links'))
        if 'links.view' in grants: buttons.append(('📋 لینک‌های من','link.list',{}))
        buttons.append((BACK_LABEL,'menu',{}))
    elif module=='link_list':
        rows=state.get('links',[]);visible,cur,total=_page(rows,page)
        title='📋 لینک‌های من\nیک لینک را برای مشاهدهٔ جزئیات انتخاب کنید.'
        if not visible: title+='\nلینکی ثبت نشده است.'
        for row in visible:
            label=f"{_status_icon({'status':'active' if row['active'] else 'disabled'})} {str(row['title'])[:25]} · {row['short_id'][:8]}"
            buttons.append((label,'link.select',{'short_id':row['short_id']}))
        _add_pagination(buttons,'link.list',cur,total)
        buttons.append((BACK_LABEL,'links',{}))
    elif module in {'publishing','publishing_jobs'}:
        if module=='publishing':
            title='📅 ارسال زمان‌دار\nروش انتخاب آگهی را انتخاب کنید.'
            if 'publishing.create' in grants:
                buttons.append(miniapp_button(actor, 'publishing'))
                buttons.append(('📋 برنامه‌های من','job.list',{},True))
            elif 'publishing.view' in grants: buttons.append(('📋 برنامه‌های من','job.list',{},True))
            buttons.append((BACK_LABEL,'menu',{}))
        else:
            rows=state.get('jobs',[]);visible,cur,total=_page(rows,page)
            title='📋 برنامه‌های من\nیک برنامه را برای مشاهدهٔ جزئیات انتخاب کنید.'
            if not visible: title+='\nبرنامهٔ زمان‌بندی‌شده‌ای ثبت نشده است.'
            for index,row in enumerate(visible,start=(cur-1)*10+1):
                buttons.append((f"برنامه {index} · {_status_icon({'status':row['status']})} {STATUS_LABELS.get(row['status'],row['status'])}",
                                'job.select',{'id':row['id']}))
            _add_pagination(buttons,'jobs.list',cur,total)
            buttons.append((BACK_LABEL,'publishing',{}))
    elif module=='analytics':
        title='📊 آمار بات\n'+_analytics_text(state.get('analytics',{}))
        buttons=[('🔄 به‌روزرسانی','analytics.refresh',{})]
    elif module=='requests':
        rows=state.get('requests',[]);visible,cur,total=_page(rows,page)
        title='📋 درخواست‌های مشتریان\nیک درخواست را برای مشاهدهٔ جزئیات انتخاب کنید.'
        if not visible: title+='\nدرخواستی ثبت نشده است.'
        for row in visible: buttons.append((f"درخواست {row['id']} · {str(row['type'])[:18]}",'request.select',{'id':row['id']}))
        _add_pagination(buttons,'requests.list',cur,total)
        buttons.append((BACK_LABEL,'menu',{}))
    elif module=='settings':
        title='⚙️ تنظیمات بات\n'+_settings_text(state.get('settings',{}))
        if 'settings.edit' in grants:
            buttons.extend([('✏️ ویرایش نام','settings.name.start',{}),('📞 تغییر شماره','settings.phone.start',{})])
    else: raise ValueError('بخش معتبر نیست')
    await screen(chat,actor,title,buttons)


async def grant_screen(chat,actor,data):
    with session_scope() as db:
        tenant=service.tenant_for(db,bot_id());access.require(db,tenant,actor,'admins.manage')
    selected=set(data.get('grants',[]));buttons=[]
    for permission in sorted(access.PERMISSIONS-{'admins.manage'}):
        toggled=sorted(selected ^ {permission})
        label=('✅ ' if permission in selected else '▫️ ')+PERMISSION_LABELS.get(permission,permission)
        buttons.append((label,'admin.grants',{**data,'grants':toggled}))
    buttons.append(('💾 ذخیرهٔ دسترسی‌ها','admin.save',data,True))
    buttons.append(('↩️ لغو تغییرات','admins',{}))
    target=data.get('bale_user_id') or data.get('id') or 'ادمین'
    await screen(chat,actor,f'🔐 دسترسی‌های {target}\nتغییرات فقط با انتخاب ذخیره ثبت می‌شوند.',buttons)


async def perform(chat,actor,operation,data):
    _check_selected(actor)
    if operation=='content' or operation.startswith('content.'):
        await _content_dispatch(chat,actor,operation,data);return
    if operation in {'platform.list','platform.search','platform.select'}:
        with session_scope() as db:
            platform_admin.require_platform_admin(db,actor)
        if operation == 'platform.select':
            _select_target(actor,str(data.get('bot_id','')))
            _inputs.pop((source_bot_id(),actor.bale_id,str(chat)),None)
            await show(chat,actor)
        else:
            _selected_target.set(None)
            if operation == 'platform.search':
                await ask(chat,actor,'نام، نام کاربری یا شناسهٔ بات را برای جست‌وجو بفرستید.','platform.search')
            else:
                await show_platform(chat,actor,search=data.get('search',''),page=data.get('page',1))
        return
    if operation == 'miniapp.local':
        feature = str(data.get('feature') or '')
        paths = {'links': '/miniapp/links', 'publishing': '/miniapp/publishing', 'central':'/miniapp/central'}
        if feature not in paths:
            raise ValueError('مینی‌اپ نامعتبر است')
        with session_scope() as db:
            tenant = service.tenant_for(db,bot_id())
            if feature == 'central': platform_admin.require_platform_admin(db,actor)
            else: access.require(db,tenant,actor,{'links':'links.view','publishing':'publishing.view'}[feature])
            # The local-browser fallback is still a real authenticated launch.
            # Issue the same one-time challenge as the HTTPS web_app path, but
            # deliver it as a private browser link because Bale rejects HTTP in
            # WebAppInfo.url.  Never send the naked route: it has no launch
            # context and deterministically produces "missing login data".
            url = issue_launch(db, tenant, actor, feature, source_bot_id=source_bot_id(),
                               source_runtime_fingerprint=_runtime_fingerprint())
        await send_text(
            chat,
            'در تست محلی، URL با HTTP فقط در مرورگر همین لپ‌تاپ قابل استفاده است و نمی‌تواند در فیلد web_app بله ارسال شود.\n'
            f'این پیوند یک‌بارمصرف است و فقط در {MINIAPP_BASE_URL}{paths[feature]} برای تست محلی باز می‌شود؛ احراز هویت سروری و RBAC همچنان فعال است.\n{url}',
        )
        return
    if operation in {'menu',*[m[0] for m in MODULES]}:
        _inputs.pop((source_bot_id(),actor.bale_id,str(chat)),None)
        await show(chat,actor,operation);return
    if operation in {'admins.list','destinations.list','link.list','jobs.list','requests.list'}:
        target={'admins.list':'admins','destinations.list':'destinations','link.list':'link_list',
                'jobs.list':'publishing_jobs','requests.list':'requests'}[operation]
        await show(chat,actor,target,page=data.get('page',1));return
    if operation=='admin.pending': await show(chat,actor,'admin_pending',page=data.get('page',1));return
    if operation=='admin.select':
        state=service.snapshot(bot_id(),actor,'admins')
        row=next((item for item in state.get('admins',[]) if item['id']==int(data.get('id',0))),None)
        if not row: raise access.AccessDenied('این ادمین دیگر در محدودهٔ بات نیست')
        grants=set(state['permissions'])
        title=(f"👤 ادمین {row['bale_user_id']}\nوضعیت: {STATUS_LABELS.get(row['status'],row['status'])}\n"
               f"تعداد مجوزها: {len(row['permissions'])}\n"
               f"مجوزها: {', '.join(PERMISSION_LABELS.get(item,item) for item in row['permissions']) or 'بدون مجوز'}")
        buttons=[]
        if 'admins.manage' in grants:
            buttons.extend([('🔐 دسترسی‌ها','admin.grants',{'id':row['id'],'version':row['version'],'grants':row['permissions'],'bale_user_id':row['bale_user_id']}),
                            ('👁 مشاهدهٔ مجوزها','admin.grants',{'id':row['id'],'version':row['version'],'grants':row['permissions'],'bale_user_id':row['bale_user_id']})])
            if row['status']!='disabled':
                buttons.append(('🚫 لغو دسترسی','confirm',{'operation':'admin.change','id':row['id'],'version':row['version'],'disable':True},True))
        buttons.append((BACK_LABEL,'admins',{}))
        await screen(chat,actor,title,buttons);return
    if operation=='destination.select':
        state=service.snapshot(bot_id(),actor,'destinations')
        row=next((item for item in state.get('destinations',[]) if item['id']==int(data.get('id',0))),None)
        if not row: raise access.AccessDenied('این مقصد دیگر در محدودهٔ بات نیست')
        title=(f"📢 {row.get('title') or 'مقصد'}\nنوع: {DESTINATION_TYPES.get(row.get('type'),row.get('type') or 'نامشخص')}\n"
               f"وضعیت بررسی: {row.get('status_label','نیازمند بررسی')}\n"
               f"مجوز بات: {row.get('permission_summary','نامشخص')}\n"
               f"امکان انتشار: {'✅ فعال' if row.get('eligible') else '⛔ غیرفعال'}")
        grants=set(state['permissions']);buttons=[]
        if 'destinations.verify' in grants: buttons.append(('🔄 بررسی دسترسی','destination.recheck',{'id':row['id']}))
        if 'destinations.manage' in grants:
            if row.get('status')=='verified' and row.get('can_post') and not row.get('enabled'):
                buttons.append(('✅ تأیید اتصال','destination.confirm',{'id':row['id']}))
            buttons.append(('✏️ ویرایش عنوان','destination.rename.start',{'id':row['id']}))
            buttons.append(('🗑 حذف اتصال','confirm',{'operation':'destination.remove','id':row['id']},True))
        buttons.append((BACK_LABEL,'destinations',{}))
        await screen(chat,actor,title,buttons);return
    if operation=='link.select':
        state=service.snapshot(bot_id(),actor,'links')
        row=next((item for item in state.get('links',[]) if item['short_id']==str(data.get('short_id',''))),None)
        if not row: raise access.AccessDenied('این لینک دیگر در محدودهٔ بات نیست')
        title=f"🔗 {row['title']}\nوضعیت: {'فعال' if row['active'] else 'غیرفعال'}\n{row['url']}"
        buttons=[('🔗 مشاهدهٔ لینک','link.view',{'short_id':row['short_id']})]
        if row['active'] and 'links.manage' in state['permissions']:
            buttons.append(('🗑 غیرفعال‌سازی','confirm',{'operation':'link.disable','short_id':row['short_id']},True))
        buttons.append((BACK_LABEL,'link.list',{}))
        await screen(chat,actor,title,buttons);return
    if operation=='link.view':
        state=service.snapshot(bot_id(),actor,'links')
        row=next((item for item in state.get('links',[]) if item['short_id']==str(data.get('short_id',''))),None)
        if not row: raise access.AccessDenied('این لینک دیگر در محدودهٔ بات نیست')
        await screen(chat,actor,row['url'],[(BACK_LABEL,'link.list',{})]);return
    if operation=='job.select':
        state=service.snapshot(bot_id(),actor,'publishing_jobs')
        row=next((item for item in state.get('jobs',[]) if item['id']==int(data.get('id',0))),None)
        if not row: raise access.AccessDenied('این برنامه دیگر در محدودهٔ بات نیست')
        title=(f"📋 برنامه {row['id']}\nوضعیت: {STATUS_LABELS.get(row['status'],row['status'])}\nنوع تکرار: {SCHEDULE_LABELS.get(row['schedule_type'],row['schedule_type'])}\n"
               f"زمان بعدی: {row.get('next_run_at') or 'ثبت نشده'}\nتعداد آگهی: {row.get('property_count',0)}\n"
               f"تعداد مقصد: {row.get('destination_count',0)}")
        buttons=[('👁 جزئیات','job.detail',{'id':row['id']})]
        if 'publishing.edit' in state['permissions'] and row['status'] in {'draft','scheduled','paused'}:
            buttons.append(('🕒 تغییر زمان','job.reschedule.start',{'id':row['id'],'version':row['version']}))
        if 'publishing.edit' in state['permissions']:
            if row['status'] in {'running','scheduled'}: buttons.append(('⏸ توقف','confirm',{'operation':'job.pause','id':row['id'],'version':row['version']}))
            if row['status'] in {'draft','paused','partial_failure'}: buttons.append(('▶️ ادامه','confirm',{'operation':'job.resume','id':row['id'],'version':row['version']}))
            if row['status'] in {'paused','partial_failure'}: buttons.append(('🔄 تکرار خطاهای قطعی','confirm',{'operation':'job.retry_failed','id':row['id'],'version':row['version']}))
        if 'publishing.cancel' in state['permissions'] and row['status'] not in {'completed','cancelled'}:
            buttons.append(('🗑 لغو برنامه','confirm',{'operation':'job.cancel','id':row['id'],'version':row['version']},True))
        buttons.append((BACK_LABEL,'job.list',{}))
        await screen(chat,actor,title,buttons);return
    if operation=='request.select':
        state=service.snapshot(bot_id(),actor,'requests')
        row=next((item for item in state.get('requests',[]) if item['id']==int(data.get('id',0))),None)
        if not row: raise access.AccessDenied('این درخواست دیگر در محدودهٔ بات نیست')
        title=f"📋 درخواست {row['id']}\nنوع: {row['type']}\nزمان ثبت: {row['created_at']}\nجزئیات:\n{json.dumps(row['payload'],ensure_ascii=False)}"
        buttons=[]
        if 'requests.manage' in state['permissions']: buttons.append(('✏️ ثبت اقدام داخلی','request.note.start',{'id':row['id']}))
        buttons.append((BACK_LABEL,'requests',{}))
        await screen(chat,actor,title,buttons);return
    # Every callback rechecks current authorization; payloads grant nothing.
    state=service.snapshot(bot_id(),actor,'destinations' if operation in {'job.start','job.selection.confirm'} else 'menu')
    if operation=='exit':
        _inputs.pop((source_bot_id(),actor.bale_id,str(chat)),None)
        _screen_messages.pop((source_bot_id(),actor.bale_id,str(chat)),None)
        await send_text(chat,'مدیریت بسته شد؛ گفتگوی مشتری قبلی حفظ شده است.',reply_markup=main_reply());return
    if operation=='confirm':
        await screen(chat,actor,'این تغییر را تأیید می‌کنید؟ سابقهٔ ارسال حذف نمی‌شود.',[('تأیید عملیات','execute',data)]);return
    if operation=='execute':
        operation=data['operation'];data={k:v for k,v in data.items() if k!='operation'}
    if operation=='admin.start':
        with session_scope() as db: access.require(db,service.tenant_for(db,bot_id()),actor,'admins.manage')
        await ask(chat,actor,'شناسهٔ معتبر کاربر بلهٔ ادمین را وارد کنید (نه شناسهٔ چت).','admin.id');return
    if operation=='admin.grants': await grant_screen(chat,actor,data);return
    if operation=='admin.save':
        if data.get('id'): result=await service.execute(bot_id(),actor,'admin.change',{'id':data['id'],'version':data['version'],'permissions':data['grants']})
        else: result=await service.execute(bot_id(),actor,'admin.invite',{'bale_user_id':data['bale_user_id'],'permissions':data['grants']})
        await screen(chat,actor,'دعوت/مجوز ثبت شد.\n'+result.get('command',''),[]);return
    if operation=='destination.help': await screen(chat,actor,destinations.GUIDE,[]);return
    if operation=='destination.start':
        with session_scope() as db: access.require(db,service.tenant_for(db,bot_id()),actor,'destinations.create')
        await ask(chat,actor,destinations.GUIDE+'\nحالا آیدی عمومی یا لینک مقصد را بفرستید.','destination.identifier');return
    if operation=='destination.challenge':
        result=await service.execute(bot_id(),actor,'destination.challenge',{})
        await screen(chat,actor,destinations.GUIDE+'\n\nبرای گروه خصوصی، این فرمان یک‌بارمصرف را در همان گروه بفرستید:\n'+result['command'],[]);return
    if operation=='destination.rename.start': await ask(chat,actor,'عنوان داخلی جدید را بفرستید.','destination.rename',data);return
    if operation=='link.start': await ask(chat,actor,'کدها را با فاصله، ویرگول یا خط جدید بفرستید. سقف موجود ۵۰۰۰ کد یکتا است.','link.codes');return
    if operation=='settings.name.start': await ask(chat,actor,'نام نمایشی مشاور را بفرستید.','settings.name');return
    if operation=='settings.phone.start': await ask(chat,actor,'شمارهٔ تماس را با ۰۹ و ۱۱ رقم بفرستید.','settings.phone');return
    if operation=='settings.start': await ask(chat,actor,'نام مشاور و تلفن همراه را در دو خط بفرستید.','settings.values');return
    if operation=='request.note.start': await ask(chat,actor,'یادداشت اقدام داخلی را بفرستید؛ هیچ پیامی برای مشتری ارسال نمی‌شود.','request.note',data);return
    if operation=='job.start':
        if 'publishing.create' not in state['permissions']: raise access.AccessDenied('مجوز ساخت برنامه ندارید')
        await show(chat,actor,'publishing');return
    if operation=='job.list': await show(chat,actor,'publishing_jobs');return
    if operation=='analytics.refresh': await show(chat,actor,'analytics');return
    if operation in {'job.mode.codes','job.mode.filters','job.mode.link'}:
        if 'publishing.create' not in state['permissions']: raise access.AccessDenied('مجوز ساخت برنامه ندارید')
        if operation.endswith('codes'):
            await ask(chat,actor,'کدهای آگهی را با فاصله، ویرگول، نقطه‌ویرگول یا خط جدید بفرستید؛ حداکثر ۱۰۰ کد.','job.codes');return
        if operation.endswith('link'):
            await ask(chat,actor,'لینک بلهٔ ساخته‌شده برای همین بات را بفرستید؛ مانند https://ble.ir/bot?start=short_id','job.link');return
        await perform(chat,actor,'job.filter.menu',{'filters':{}});return
    if operation=='job.filter.menu':
        if 'publishing.create' not in state['permissions']: raise access.AccessDenied('مجوز ساخت برنامه ندارید')
        _inputs.pop((source_bot_id(),actor.bale_id,str(chat)),None)
        filters=data.get('filters') or {}
        fields=[('نوع معامله','trade'),('نوع ملک','ptype'),('شناسه مناطق','area_ids'),('حداقل قیمت','price_min'),('حداکثر قیمت','price_max'),
                ('حداقل متراژ','space_min'),('حداکثر متراژ','space_max'),('حداقل اتاق','rooms_min'),('حداکثر اتاق','rooms_max'),
                ('حداقل طبقه','floor_min'),('حداکثر طبقه','floor_max'),('حداقل کل طبقات','total_floors_min'),('حداکثر کل طبقات','total_floors_max'),
                ('حداقل واحد','units_min'),('حداکثر واحد','units_max'),('نوع ساخت','construct_types'),('نوع سند','deed_types'),
                ('آسانسور','elevator'),('پارکینگ','parking'),('انباری','warehouse'),('تأسیسات','installation'),
                ('لوکس','luxury'),('اکازیون','ocasion'),('فوری','urgent'),('تعداد آگهی ۱ تا ۱۰۰','limit')]
        labels={key:label for label,key in fields}
        summary='، '.join(f"{labels.get(key,key)}: {('بله' if value is True else ', '.join(map(str,value)) if isinstance(value,list) else value)}" for key,value in filters.items()) or 'بدون فیلتر'
        title='فیلترهای جستجوی موجود · ترتیب منبع: قیمت نزولی\n'+summary+'\n«نامشخص» به معنی «ندارد» نیست. سن بنا در منبع فعلی فیلتر نمی‌شود.'
        buttons=[(label,'job.filter.field',{**data,'field':field}) for label,field in fields]
        buttons.extend([('پاک‌کردن فیلترها','job.filter.menu',{'filters':{}}),('بررسی نتایج','job.selection',{'mode':'filters',**data}),('بازگشت به روش‌ها','job.start',{})])
        await screen(chat,actor,title,buttons);return
    if operation=='job.filter.field':
        field=data['field']
        hints={'trade':'خرید یا رهن و اجاره','ptype':'آپارتمان، خانه یا مغازه','construct_types':'complex، personal یا tower؛ چند مقدار با ویرگول',
               'deed_types':'sixdong (شش‌دانگ) یا «همه»','area_ids':'نام دقیق یا شناسه مناطق، جداشده با ویرگول',
               'elevator':'بله یا همه؛ حالت «ندارد» در منبع فعلی پشتیبانی نمی‌شود','parking':'بله یا همه؛ حالت «ندارد» پشتیبانی نمی‌شود'}
        input_step(chat,actor,'job.filter.value',data)
        await screen(chat,actor,'مقدار «'+field+'» را بفرستید. '+hints.get(field,'برای پاک‌کردن «همه» را بفرستید.'),
                     [('بازگشت به فیلترها','job.filter.menu',data)]);return
    if operation=='job.selection':
        if 'publishing.create' not in state['permissions']: raise access.AccessDenied('مجوز ساخت برنامه ندارید')
        request={key:data[key] for key in ('mode','codes','filters','saved_link','limit') if key in data}
        await send_text(chat,'در حال بررسی آگهی‌ها در منبع مجاز…')
        selection=await service.execute(bot_id(),actor,'job.select',request)
        codes=selection['ordered_property_codes']
        summary=f"روش انتخاب: {request['mode']} · {len(codes)} آگهی\nترتیب: {', '.join(codes[:20])}"
        if selection.get('more_matches'): summary+='\nنتایج بیشتری وجود دارد؛ تنها تعداد انتخاب‌شده به‌صورت ثابت ذخیره می‌شود.'
        if selection.get('missing_codes') or selection.get('invalid_codes'):
            summary+='\nناموجود: '+str(selection['missing_codes'])+' · نامعتبر: '+str(selection['invalid_codes'])
        await screen(chat,actor,summary,[('تأیید انتخاب و تعیین مقصد','job.selection.confirm',{'selection_codes':codes,'selection_mode':request['mode'],'selection_request':request}),
                                       ('اصلاح انتخاب','job.mode.'+('link' if request['mode']=='saved' else request['mode']),{})]);return
    if operation=='job.selection.confirm':
        if 'publishing.create' not in state['permissions']: raise access.AccessDenied('مجوز ساخت برنامه ندارید')
        buttons=[(r['title'],'job.destination',{**data,'destination_ids':[r['id']]}) for r in state.get('destinations',[]) if r['eligible']]
        await screen(chat,actor,'یک مقصد تأییدشده انتخاب کنید. اگر فهرست خالی است، ابتدا مقصد را متصل کنید.',buttons);return
    if operation=='job.destination':
        if not data.get('selection_codes'): raise ValueError('ابتدا یکی از سه روش انتخاب آگهی را تکمیل کنید')
        await perform(chat,actor,'job.spacing',data);return
    if operation=='job.reschedule.start': await ask(chat,actor,'تاریخ و ساعت جدید تهران مانند 2027-01-15T18:30 را وارد کنید. این تغییر برنامه را یک‌بار تنظیم می‌کند و فقط پیش از هر ارسال مجاز است.','job.reschedule',data);return
    if operation=='job.review':
        buttons=[('یک‌بار','job.time',{**data,'schedule_type':'one_time'}),('روزانه','job.time',{**data,'schedule_type':'daily'}),('هفتگی','job.time',{**data,'schedule_type':'weekly'})]
        await screen(chat,actor,'کدهای انتخاب‌شده: '+', '.join(data['selection_codes'])+'\nنوع تکرار را انتخاب کنید.',buttons);return
    if operation=='job.spacing':
        buttons=[('پشت‌سرهم با فاصله امن (حداقل ۲ ثانیه)','job.review',{**data,'interval_seconds':0}),
                 ('هر ۲ دقیقه','job.review',{**data,'interval_seconds':120}),
                 ('هر ۵ دقیقه','job.review',{**data,'interval_seconds':300}),
                 ('هر ۱۰ دقیقه','job.review',{**data,'interval_seconds':600})]
        await screen(chat,actor,'فاصلهٔ هر آگهی انتخاب شود. این فاصله حداقل برنامه‌ریزی‌شده است و زمان واقعی ممکن است به دلیل محدودیت بله دیرتر باشد.',buttons);return
    if operation=='job.time':
        guidance={'one_time':'تاریخ میلادی و ساعت تهران مانند 2027-01-15T18:30','daily':'ساعت تهران مانند 18:30','weekly':'ساعت و روزها مانند 18:30 0,2,4 (۰ دوشنبه تا ۶ یکشنبه)'}
        await ask(chat,actor,guidance[data['schedule_type']],'job.time',data);return
    if operation=='job.detail':
        with session_scope() as db:
            tenant=service.tenant_for(db,bot_id());access.require(db,tenant,actor,'publishing.view')
            from core.models import PublishingJob
            row=db.get(PublishingJob,int(data['id']))
            if not row or row.tenant_id!=tenant.id: raise access.AccessDenied('برنامه متعلق به این بات نیست')
            job_id=row.id
        result=service.publishing.job_sequence(job_id)
        detail=json.dumps(result['job'],ensure_ascii=False)[:2500]
        if result.get('deliveries'):
            detail+='\nوضعیت تحویل‌ها:\n'+json.dumps(result['deliveries'][-20:],ensure_ascii=False)[:1200]
        await screen(chat,actor,'جزئیات برنامه\n'+detail,[('بازگشت به برنامه','job.select',{'id':job_id})])
        return
    await send_text(chat,'در حال بررسی و ثبت عملیات…')
    result=await service.execute(bot_id(),actor,operation,data)
    title=result.get('command') or result.get('url') or result.get('status_label') or f"عملیات ثبت شد؛ برنامه {result.get('id','')}"
    if operation in {'destination.recheck','destination.confirm','destination.remove','destination.rename'}:
        if operation=='destination.remove': await show(chat,actor,'destinations');return
        await perform(chat,actor,'destination.select',{'id':result.get('id',data.get('id'))});return
    if operation in {'link.disable'}: await show(chat,actor,'link_list');return
    if operation in {'admin.change'}: await show(chat,actor,'admins');return
    if operation in {'settings.save'}: await show(chat,actor,'settings');return
    if operation.startswith('job.') and operation not in {'job.confirm'}:
        await perform(chat,actor,'job.select',{'id':result.get('id',data.get('id'))});return
    await screen(chat,actor,title,[])


async def show_platform(chat, actor, search='', page=1):
    with session_scope() as db:
        # Five bounded summaries fit comfortably in one Bale text message.
        result = platform_admin.list_tenants(db,actor,search=search,page=page,page_size=5)
    buttons=[]
    lines=['مدیریت مرکزی مشاور ۲۴', f"صفحه {result['page']} از {result['pages']} · {result['total']} بات"]
    for row in result['items']:
        username = '@'+row['username'].lstrip('@')[:64] if row['username'] else 'بدون نام کاربری'
        enabled = sum(bool(value) for value in row['features'].values())
        publishing_status = 'فعال' if row['features'].get('scheduled_channel_publishing') else 'غیرفعال'
        lines.append(f"\n{row['name'][:70]} · {username}\n{row['bot_id']} · {row['status']} · اجرا: {row['operational_status']}\nاشتراک: {row['subscription']} · پایان: {row['subscription_ends_at'] or 'ثبت نشده'}\nامکانات فعال: {enabled} · انتشار: {publishing_status}")
        buttons.append((f"{row['name'][:24]} · {row['bot_id']}",'platform.select',{'bot_id':row['bot_id']},True))
    _add_pagination(buttons,'platform.list',result['page'],result['pages'],{'search':result['search']})
    buttons.append(('🔎 جست‌وجوی بات','platform.search',{},True))
    buttons.append(miniapp_button(actor,'central'))
    if search: buttons.append(('نمایش همهٔ بات‌ها','platform.list',{},True))
    await screen(chat,actor,'\n'.join(lines),buttons)


def _content_key(chat,actor):
    return (source_bot_id(),actor.bale_id,str(chat))


def _content_new_session():
    return {'step':'raw','raw':'','selected':{},'other':'','result':None,
            'busy':False,'active_message_id':None}


async def _render_raw(chat,actor):
    await screen(chat,actor,CONTENT_RAW_PROMPT,
                 [('↩️ بازگشت به مدیریت و ابزارها','content.back.menu',{})],cancel=False,back=False)


async def _render_advantages(chat,actor,sess):
    from core.content_creator import ADVANTAGES
    selected=sess.get('selected') or {}
    selected_ids=set(selected.keys()) if isinstance(selected,dict) else set(selected)
    buttons=[]
    for advantage_id,label in ADVANTAGES:
        mark='☑️' if advantage_id in selected_ids else '◻️'
        buttons.append((f'{mark} {label}','content.advantage',{'id':advantage_id}))
    # The explicit wide marker keeps confirmation on its own bottom row even
    # if the number of advantages changes to an odd number in the future.
    buttons.append(('✅ تأیید انتخاب‌ها','content.confirm',{},True))
    buttons.append(('↩️ بازگشت به اطلاعات ملک','content.back.raw',{}))
    await screen(chat,actor,CONTENT_ADVANTAGES_TITLE,buttons,cancel=False,back=False,pair=True)


async def _render_options(chat,actor,sess,gid):
    """Compatibility renderer for callbacks issued by an older screen.

    New sessions never expose this route; keeping it prevents a stale callback
    from crashing an in-flight session during a rolling restart.
    """
    from core.content_creator import ARCHITECTURE_GROUPS
    title,items=ARCHITECTURE_GROUPS[gid-1]
    chosen=sess['selected'].get(gid,set())
    buttons=[]
    for idx,label in enumerate(items):
        mark='☑️' if idx in chosen else '◻️'
        buttons.append((f'{mark} {label}','content.opt',{'gid':gid,'idx':idx}))
    buttons.append(('✅ تأیید انتخاب‌ها','content.confirm',{}))
    buttons.append(('↩️ بازگشت به گروه‌ها','content.back.groups',{}))
    await screen(chat,actor,title,buttons,cancel=False,back=False,pair=True)


async def _render_other(chat,actor,sess):
    buttons=[('✍️ ثبت مزیت اختصاصی','content.other.write',{}),
             ('↩️ رد کردن','content.other.skip',{}),
             ('↩️ بازگشت به انتخاب مزیت‌ها','content.back.advantages',{})]
    await screen(chat,actor,CONTENT_OTHER_PROMPT,buttons,cancel=False,back=False,pair=True)


async def _render_review(chat,actor,sess):
    from core.content_creator import advantages_text
    body=advantages_text(sess['selected'],sess.get('other','')) or 'هیچ مزیتی انتخاب نشده است.'
    buttons=[('✨ تولید محتوای نهایی','content.generate',{}),
             ('✏️ ویرایش اطلاعات','content.edit',{}),
             ('↩️ بازگشت به مدیریت و ابزارها','content.back.menu',{})]
    await screen(chat,actor,'اطلاعات برای تولید محتوا آماده است\n\n'+body,buttons,cancel=False,back=False,pair=True)


async def _content_dispatch(chat,actor,operation,data):
    if not can_manage(actor.bale_id): raise access.AccessDenied('دسترسی محتواساز تأیید نشد')
    key=_content_key(chat,actor)
    sess=_content_sessions.setdefault(key,_content_new_session())
    if operation=='content':
        sess.update(step='raw',result=None,busy=False)
        _inputs.pop(key,None); input_step(chat,actor,'content.raw',{})
        await _render_raw(chat,actor); return
    if operation=='content.back.menu':
        _content_sessions.pop(key,None); _inputs.pop(key,None)
        await show(chat,actor,'menu'); return
    # Stale callbacks from the pre-flat UI are accepted only as a compatibility
    # path.  No current screen renders group buttons.
    if operation=='content.group':
        gid=int(data.get('gid',0))
        if gid not in {1,2,3,4}: raise ValueError('گروه نامعتبر است')
        sess['current_group']=gid; sess['step']='options'
        await _render_options(chat,actor,sess,gid); return
    if operation=='content.opt':
        gid=int(data.get('gid',0)); idx=int(data.get('idx',-1))
        from core.content_creator import ARCHITECTURE_GROUPS
        if gid not in {1,2,3,4}: raise ValueError('گروه نامعتبر است')
        items=ARCHITECTURE_GROUPS[gid-1][1]
        if not 0<=idx<len(items): raise ValueError('گزینه نامعتبر است')
        chosen=sess['selected'].setdefault(gid,set())
        if idx in chosen: chosen.remove(idx)
        else: chosen.add(idx)
        sess['current_group']=gid; sess['step']='options'
        await _render_options(chat,actor,sess,gid); return
    if operation=='content.back.groups':
        sess['step']='advantages'; _inputs.pop(key,None)
        await _render_advantages(chat,actor,sess); return
    if operation=='content.advantage':
        from core.content_creator import ADVANTAGE_LABELS
        advantage_id=str(data.get('id',''))
        if advantage_id not in ADVANTAGE_LABELS:
            raise ValueError('مزیت نامعتبر است')
        selected=sess.setdefault('selected',{})
        if not isinstance(selected,dict):
            selected={item:True for item in selected}; sess['selected']=selected
        if advantage_id in selected: selected.pop(advantage_id,None)
        else: selected[advantage_id]=True
        sess['step']='advantages'
        await _render_advantages(chat,actor,sess); return
    if operation=='content.back.raw':
        sess['step']='raw'; _inputs.pop(key,None); input_step(chat,actor,'content.raw',{})
        await _render_raw(chat,actor); return
    if operation=='content.back.advantages':
        sess['step']='advantages'; _inputs.pop(key,None)
        await _render_advantages(chat,actor,sess); return
    if operation=='content.confirm':
        sess['step']='other'; _inputs.pop(key,None); input_step(chat,actor,'content.other',{})
        await _render_other(chat,actor,sess); return
    if operation=='content.other.write':
        sess['step']='other'; _inputs.pop(key,None); input_step(chat,actor,'content.other',{})
        await screen(chat,actor,'مزیت اختصاصی را بنویسید؛ برای بازگشت، دکمه زیر را بزنید.',
                     [('↩️ بازگشت به انتخاب مزیت‌ها','content.back.advantages',{})],
                     cancel=False,back=False)
        return
    if operation=='content.other.skip':
        sess['other']=''; sess['step']='review'; _inputs.pop(key,None)
        await _render_review(chat,actor,sess); return
    if operation=='content.edit':
        sess.update(step='raw',current_group=None,result=None)
        _inputs.pop(key,None); input_step(chat,actor,'content.raw',{})
        await _render_raw(chat,actor); return
    if operation in {'content.generate','content.regenerate'}:
        await _content_generate(chat,actor,sess); return
    if operation=='content.done':
        _content_sessions.pop(key,None); _inputs.pop(key,None)
        await send_text(chat,'✅ تأیید و پایان؛ محتوای شما آماده است.')
        await show(chat,actor,'menu'); return
    raise ValueError('عملیات محتواساز نامعتبر است')


async def _content_generate(chat,actor,sess):
    if sess.get('busy'):
        _lifecycle_log('management.content.duplicate_generation', level='WARNING')
        return
    if not can_manage(actor.bale_id): raise access.AccessDenied('دسترسی محتواساز تأیید نشد')
    from core import content_creator
    sess['busy']=True
    try:
        # This is the active management message, so loading, error and success
        # all replace one message whenever Bale permits editing it.
        await screen(chat,actor,'در حال تحلیل ویژگی‌های ملک و تولید محتوای شما هستم...',
                     [],cancel=False,back=False)
        advantages=content_creator.advantages_text(sess.get('selected',{}),sess.get('other',''))
        result=await content_creator.generate(sess.get('raw',''),advantages=advantages)
    except Exception:
        logging.getLogger(__name__).exception('content flow generation failed')
        result={'ok':False,'error_code':'unexpected'}
    finally:
        sess['busy']=False
    if not result.get('ok'):
        _lifecycle_log('management.content.failed', level='WARNING',
                       error_type=str(result.get('error_code') or 'unexpected'),
                       technical_detail='latency_ms=' + str(result.get('latency_ms','unknown')))
        await screen(chat,actor,'متأسفانه در تولید محتوا مشکلی پیش آمد. اطلاعات شما محفوظ است. لطفاً دوباره تلاش کنید.',
                     [('🔄 تلاش مجدد','content.generate',{}),('✏️ ویرایش اطلاعات','content.edit',{}),
                      ('↩️ بازگشت به مدیریت و ابزارها','content.back.menu',{})],cancel=False,back=False,pair=True)
        return
    sess['result']=str(result.get('text') or '').strip(); sess['step']='result'
    _lifecycle_log('management.content.succeeded',
                   technical_detail='latency_ms=' + str(result.get('latency_ms','unknown')))
    buttons=[('🔄 ساخت نسخه دیگر','content.regenerate',{}),('✏️ ویرایش اطلاعات','content.edit',{}),
             ('✅ تأیید و پایان','content.done',{}),('↩️ بازگشت به مدیریت و ابزارها','content.back.menu',{})]
    final_text=sess['result'] + '\n\n✅ محتوای نهایی آماده شد.'
    if len(final_text) <= 3500:
        await screen(chat,actor,final_text,buttons,cancel=False,back=False,pair=True)
        return
    # Bale cannot fit an arbitrarily long model response into one message. The
    # active loading message becomes the first chunk, and controls are kept in
    # one final editable management message.
    chunks=content_creator.split_message(sess['result'],limit=3200)
    if chunks:
        await screen(chat,actor,chunks[0],[],cancel=False,back=False)
        for chunk in chunks[1:]: await send_text(chat,chunk)
    await screen(chat,actor,'✅ محتوای نهایی آماده شد.',buttons,cancel=False,back=False,pair=True)


async def handle(update):
    # Context belongs to this authenticated update and never leaks to another task.
    token = _selected_target.set(None)
    try:
        return await _handle(update)
    finally:
        _selected_target.reset(token)


async def _handle(update):
    """Called only on updates obtained by the existing authenticated polling loop."""
    msg=getattr(update,'message',None);call=getattr(update,'callback_query',None)
    if call and str(call.data or '').startswith('mg:'):
        if getattr(call.from_user,'is_bot',False): return True
        actor=access.Actor(bale_id=str(call.from_user.id))
        from ..owner_features import set_current_user
        set_current_user(actor.bale_id)
        if (not call.message or getattr(call.message.chat,'type','')!='private'
                or str(call.message.chat.id)!=actor.bale_id): return True
        chat=call.message.chat.id
        # Recover the active bot message id from the callback itself.  This is
        # important after a process restart, when the in-memory screen index is
        # empty but Bale still gives us the message that owns the button.
        callback_message_id=getattr(call.message,'message_id',None)
        if callback_message_id is not None:
            screen_key=(source_bot_id(),actor.bale_id,str(chat))
            _screen_messages[screen_key]=callback_message_id
            sess=_content_sessions.get(_content_key(chat,actor))
            if sess is not None:
                sess['active_message_id']=callback_message_id
        try:
            client=get_client()
            if client: await client.answer_callback_query(call.id)
            with session_scope() as db:
                tenant=service.tenant_for(db,source_bot_id())
                value=access.consume(db,tenant,'callback',actor.key,call.data[3:])
            if value.get('source_bot_id',source_bot_id()) != source_bot_id():
                raise access.AccessDenied('بات مبدأ معتبر نیست')
            target = value.get('bot_id',source_bot_id())
            if target != source_bot_id() or value.get('platform_context'):
                _select_target(actor,target)
            await perform(chat,actor,value['operation'],value['data'])
        except (ValueError,KeyError,TypeError) as exc:
            await send_text(chat,'عملیات انجام نشد: '+str(exc)+'\nبرای شروع دوباره /manage را بفرستید.')
        except Exception as exc:
            await _management_error(chat, exc)
        return True
    if not msg or not getattr(msg,'from_user',None): return False
    if getattr(msg.from_user,'is_bot',False): return False
    text=str(msg.text or '').strip();actor=access.Actor(bale_id=str(msg.from_user.id));chat=msg.chat.id
    from ..owner_features import set_current_user
    set_current_user(actor.bale_id)
    command=text.split(' ',1)[0].split('@')[0]
    private=getattr(msg.chat,'type','')=='private'
    if command=='/connect':
        if private or getattr(msg.chat,'type','') not in {'group','supergroup'}:
            await send_text(chat,'فرمان اتصال خصوصی باید در خود گروه ارسال شود. کانال بدون اثبات API تأیید نمی‌شود.');return True
        try:
            token=text.split(' ',1)[1].strip()
            result=await destinations.resolve(bot_id(),actor,verified_chat=chat,challenge_token=token)
            await send_text(chat,result.get('status_label') or result.get('message') or 'بررسی انجام شد؛ نتیجه را در مدیریت بات ببینید.')
        except (ValueError,IndexError,access.AccessDenied) as exc: await send_text(chat,'اتصال تأیید نشد: '+str(exc))
        return True
    if not private: return False
    if str(chat) != actor.bale_id: return False
    if command=='/platform_enroll':
        try:
            token=text.split(' ',1)[1].strip()
            with session_scope() as db:
                receipt=platform_admin.prove_enrollment(db,source_bot_id=source_bot_id(),
                    bale_user_id=actor.bale_id,chat_id=chat,chat_type='private',token=token)
            await send_text(chat,'اثبات هویت ثبت شد؛ دسترسی هنوز فعال نیست. تأیید جداگانهٔ اپراتور لازم است.\nرسید: '+receipt)
        except (ValueError,IndexError) as exc: await send_text(chat,'اثبات هویت انجام نشد: '+str(exc))
        return True
    # Backward-compatible text entry points from the old owner keyboard. They
    # never bypass RBAC: authorized senders land in the corresponding module,
    # while everyone else receives the same fail-closed response.
    if text in {'📊 آمار بات','آمار بات'}:
        try: await show(chat,actor,'analytics')
        except Exception as exc: await _management_error(chat,exc)
        return True
    if text in {'⚙️ تنظیمات من','تنظیمات من'}:
        try: await show(chat,actor,'settings')
        except Exception as exc: await _management_error(chat,exc)
        return True
    if command in {'/accept_admin','/bind_panel'}:
        try:
            token=text.split(' ',1)[1].strip()
            with session_scope() as db:
                tenant=service.tenant_for(db,bot_id())
                (access.accept_invitation if command=='/accept_admin' else access.bind_panel)(db,tenant,actor.bale_id,token)
            await send_text(chat,'اتصال هویت ثبت شد. برای ورود به مدیریت /manage را بفرستید.')
        except (ValueError,IndexError) as exc: await send_text(chat,'اتصال انجام نشد: '+str(exc))
        return True
    key=(source_bot_id(),actor.bale_id,str(chat))
    if command=='/manage' or is_management_entry(text):
        try:
            _lifecycle_log('management.entry.received')
            _inputs.pop(key,None)
            # A ReplyKeyboard entry is a new navigation root.  Do not edit a
            # message belonging to a previous management screen; inline
            # callbacks continue to use that screen's edit-in-place behavior.
            _screen_messages.pop(key,None)
            with session_scope() as db:
                central=platform_admin.is_platform_admin(db,actor)
            _lifecycle_log('management.permission.checked',
                           technical_detail='allowed=deferred_to_snapshot;central=' + str(bool(central)).lower())
            if central: await show_platform(chat,actor)
            else: await show(chat,actor)
        except ValueError as exc: await send_text(chat,str(exc))
        except Exception as exc: await _management_error(chat,exc)
        return True
    draft=_inputs.get(key)
    if not draft: return False
    if text in {'/cancel','لغو عملیات','بازگشت','🏠 منوی اصلی','/start'}:
        _inputs.pop(key,None)
        await send_text(chat,'عملیات مدیریتی لغو شد.',reply_markup=main_reply());return True
    _inputs.pop(key,None)
    try:
        if draft[0]<time.monotonic(): raise ValueError('مهلت فرم تمام شده است؛ /manage را بفرستید')
        step,data=draft[1:]
        data=dict(data)
        target=data.pop('_target_bot_id',source_bot_id())
        platform_context=data.pop('_platform_context',False)
        if target!=source_bot_id() or platform_context:
            _select_target(actor,target)
        if step=='platform.search':
            with session_scope() as db: platform_admin.require_platform_admin(db,actor)
            await show_platform(chat,actor,search=text)
            return True
        service.snapshot(bot_id(),actor) # revoke takes effect even during text input
        if step=='content.raw':
            if not can_manage(actor.bale_id): raise access.AccessDenied('دسترسی محتواساز تأیید نشد')
            sess=_content_sessions.setdefault(_content_key(chat,actor),_content_new_session())
            sess['raw']=text; sess['step']='advantages'
            await _render_advantages(chat,actor,sess)
        elif step=='content.other':
            if not can_manage(actor.bale_id): raise access.AccessDenied('دسترسی محتواساز تأیید نشد')
            sess=_content_sessions.setdefault(_content_key(chat,actor),_content_new_session())
            sess['other']=text; sess['step']='review'
            await _render_review(chat,actor,sess)
        elif step=='admin.id': await grant_screen(chat,actor,{'bale_user_id':text,'grants':[]})
        elif step=='destination.identifier':
            await send_text(chat,'در حال بررسی اطلاعات مقصد…')
            result=await service.execute(bot_id(),actor,'destination.resolve',{'identifier':text})
            title=result.get('title') or 'مقصد'
            status=result.get('status_label') or result.get('message') or 'نیازمند بررسی مجدد'
            detail='\n'+result['error'] if result.get('error') else ''
            buttons=[('مشاهده مقصدها و بررسی مجدد','destinations',{})]
            await screen(chat,actor,title+' · '+status+detail+'\nتا تأیید مالکیت و مجوز ارسال، انتشار از این مقصد غیرفعال است.',buttons)
        elif step=='destination.rename': await perform(chat,actor,'destination.rename',{**data,'label':text})
        elif step=='link.codes':
            # Use exactly the existing cache preparation service; bound total time.
            result=await service.execute(bot_id(),actor,'link.create',{'codes':text})
            await send_text(chat,'در حال بررسی کدها در کش موجود…')
            from core.search_link_cache import prepare_link_cache
            task=asyncio.create_task(asyncio.to_thread(prepare_link_cache,bot_id(),result['short_id'],{'mode':'codes','codes':result['codes']}))
            done,_=await asyncio.wait({task},timeout=20)
            if done:
                status=task.result()
                note=f"وضعیت کش: {status.get('status')} · ناموجود: {status.get('missing_codes',[])}"
            else:
                task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)
                note='آماده‌سازی ادامه دارد؛ تکمیل اطلاعات هنوز تأیید نشده است.'
            # Check permission again before exposing the generated link.
            with session_scope() as db: access.require(db,service.tenant_for(db,bot_id()),actor,'links.create')
            await screen(chat,actor,result['url']+'\n'+note,[('ساخت لینک جدید','link.start',{}),('لینک‌های من','links',{})])
        elif step=='job.codes':
            from core.management import parse_codes
            codes=parse_codes(text)
            if len(codes)>100: raise ValueError('هر برنامه حداکثر ۱۰۰ آگهی دارد')
            await perform(chat,actor,'job.selection',{'mode':'codes','codes':codes})
        elif step=='job.link':
            if not text.strip().startswith('https://ble.ir/'):
                raise ValueError('لینک کامل بلهٔ همین بات را وارد کنید؛ مانند https://ble.ir/bot?start=short_id')
            await perform(chat,actor,'job.selection',{'mode':'saved','saved_link':text})
        elif step=='job.filter.value':
            field=data['field'];filters=dict(data.get('filters') or {});value=text.strip()
            if field=='limit':
                data['limit']=int(value)
                if not 1<=data['limit']<=100: raise ValueError('تعداد باید بین ۱ و ۱۰۰ باشد')
            elif value in {'همه','پاک','-'}: filters.pop(field,None)
            elif field=='area_ids':
                from core.area_source import area_options_for_bot
                source=await asyncio.to_thread(area_options_for_bot,bot_id())
                choices={str(item['id']):str(item['id']) for item in source.get('areas',[])}
                choices.update({str(item['name']).strip():str(item['id']) for item in source.get('areas',[])})
                requested=[v.strip() for v in re.split(r'[,،;؛\n]+',value) if v.strip()]
                if not requested or any(item not in choices for item in requested):
                    raise ValueError('نام یا شناسهٔ یکی از مناطق در منبع فعلی پیدا نشد')
                filters[field]=list(dict.fromkeys(choices[item] for item in requested))
            elif field in {'construct_types','deed_types'}:
                filters[field]=[v.strip() for v in re.split(r'[,،;؛\s]+',value) if v.strip()]
            elif field in {'elevator','parking','warehouse','installation','luxury','ocasion','urgent'}:
                if value not in {'بله','دارد','true'}: raise ValueError('فقط «بله» یا «همه» پشتیبانی می‌شود')
                filters[field]=True
            elif field in {'trade','ptype'}: filters[field]=value
            else:
                filters[field]=int(value.translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹','0123456789')))
            await perform(chat,actor,'job.filter.menu',{**data,'filters':filters})
        elif step=='job.time':
            if data['schedule_type']=='one_time': data['scheduled_at']=text
            else:
                parts=text.split();data['local_time']=parts[0]
                if data['schedule_type']=='weekly': data['weekdays']=[int(v) for v in parts[1].split(',')]
            await send_text(chat,'در حال آماده‌سازی پیش‌نمایش واقعی…')
            result=await service.execute(bot_id(),actor,'job.preview',data)
            for item in result['sequence']: await send_text(chat,item['text'])
            await screen(chat,actor,'این محتوا هنوز زمان‌بندی نشده است.\n'+json.dumps({k:v for k,v in data.items() if k!='codes'},ensure_ascii=False)+'\nکدهای ناموجود: '+str(result['selection']['missing_codes']),[('تأیید نهایی زمان‌بندی','job.confirm',{'confirmation':result['confirmation']})])
        elif step=='settings.name':
            if not 1<=len(text)<=100: raise ValueError('نام باید بین ۱ تا ۱۰۰ نویسه باشد')
            await perform(chat,actor,'settings.save',{'values':{'advisor_name':text}})
        elif step=='settings.phone':
            await perform(chat,actor,'settings.save',{'values':{'advisor_phone':text.translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹','0123456789'))}})
        elif step=='settings.values':
            name,phone=text.splitlines()
            await perform(chat,actor,'settings.save',{'values':{'advisor_name':name,'advisor_phone':phone}})
        elif step=='request.note': await perform(chat,actor,'request.note',{**data,'note':text})
        elif step=='job.reschedule':
            await screen(chat,actor,'زمان جدید تهران: '+text,[('تأیید تغییر زمان','job.reschedule',{**data,'schedule_type':'one_time','scheduled_at':text})])
    except (ValueError,IndexError,KeyError,TypeError) as exc:
        await screen(chat,actor,'عملیات انجام نشد: '+str(exc),[])
    except Exception as exc:
        await _management_error(chat,exc)
    return True
