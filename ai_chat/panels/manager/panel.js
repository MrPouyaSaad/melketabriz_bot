const $=id=>document.getElementById(id);
const csrf=(document.cookie.split('; ').find(c=>c.startsWith('aiccrm_manager_csrf='))||'').split('=')[1]||'';
const H={'Content-Type':'application/json','X-CSRF-Token':decodeURIComponent(csrf)};
const fa=n=>Number(n||0).toLocaleString('fa-IR');
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const empty=(t,s='')=>`<div class="empty"><iconify-icon icon="lucide:inbox"></iconify-icon><div>${esc(t)}</div><div style="font-size:12px">${esc(s)}</div></div>`;
const STATUS_FA={active:'فعال',sent:'ارسال‌شده',failed:'ناموفق',disabled:'غیرفعال',inactive:'غیرفعال',pending:'در انتظار',draft:'پیش‌نویس',completed:'انجام‌شده',cancelled:'لغوشده',pending_assignment:'در انتظار تخصیص مشاور',assigned:'ارجاع‌شده به مشاور',scheduled:'بازدید هماهنگ‌شده',no_result:'بدون نتیجه',buy:'خرید',rent:'اجاره',sell:'فروش',buy_sell:'خرید و فروش'};
const statusFa=s=>STATUS_FA[String(s||'').toLowerCase()]||statusFallback(s);
const statusFallback=s=>({'PENDING':'در انتظار بررسی','UNASSIGNED':'در انتظار تخصیص مشاور','ASSIGNED':'ارجاع‌شده به مشاور','SCHEDULED':'بازدید هماهنگ‌شده','COMPLETED':'انجام‌شده','CANCELLED':'لغوشده'}[String(s||'').toUpperCase()]||String(s||'—'));
const ACT_FA={contact_registered:'ثبت اطلاعات تماس',contact_matched:'بازیابی پرونده قبلی',contact_conflict:'بررسی تداخل اطلاعات',identity_verified:'تأیید هویت',customer_linked:'اتصال به پرونده مشتری',visit_readiness_confirmed:'ثبت درخواست بازدید',visit_selection_added:'انتخاب فایل برای بازدید',visit_selection_removed:'حذف فایل از بازدید',consent_granted:'ثبت اجازه پیگیری',consent_withdrawn:'لغو اجازه پیگیری',story_visit_attribution:'بازدید از استوری',manager_reply:'پاسخ مشاور',assign_customer:'تخصیص مشتری به مشاور',assign_visit:'تخصیص بازدید به مشاور'};
const badge=s=>{const k=String(s||'').toLowerCase();return `<span class="badge ${k==='sent'||k==='active'?'b-s':k==='failed'||k==='disabled'?'b-f':'b-p'}">${esc(statusFa(s))}</span>`};
const PAGES=[['overview','نمای کلی','lucide:layout-grid','اصلی'],['notifications','اعلان‌ها','lucide:bell','اصلی'],['conversations','مرکز مکالمات','lucide:messages-square','اصلی'],['customers','مشتریان و CRM','lucide:users','اصلی'],['demands','تقاضاهای ملکی','lucide:clipboard-list','عملیات'],['sales','فایل‌های فروش','lucide:house','عملیات'],['visits','درخواست‌های بازدید','lucide:calendar-range','عملیات'],['advisors','مدیریت مشاوران','lucide:user-check','عملیات'],['tasks','پیگیری‌ها و وظایف','lucide:check-square','عملیات'],['ads','آگهی‌ها و اشتراک‌گذاری','lucide:building-2','بازاریابی و ابزار'],['campaigns','کمپین‌ها و لینک‌ساز','lucide:megaphone','بازاریابی و ابزار'],['reports','تحلیل و گزارش‌ها','lucide:pie-chart','بازاریابی و ابزار'],['ai','مدیریت هوش مصنوعی','lucide:cpu','بازاریابی و ابزار'],['settings','تنظیمات','lucide:settings','بازاریابی و ابزار']];
(function renderNav(){let html='',last='';
 for(const[k,l,i,g]of PAGES){if(g!==last){if(last)html+='</div>';html+=`<div class="nav-group"><div class="nav-group-title">${g}</div>`;last=g;}
  html+=`<button data-page="${k}"><iconify-icon icon="${i}"></iconify-icon>${l}</button>`;}
 html+='</div>';$('nav').innerHTML=html;})();
function go(k,load=true){
 if(!PAGES.some(row=>row[0]===k))k=PAGES[0][0];
 if($('morePages'))$('morePages').value=k;
document.querySelectorAll('.nav button').forEach(b=>b.classList.toggle('active',b.dataset.page===k));
 document.querySelectorAll('.page').forEach(p=>p.classList.toggle('active',p.id==='page-'+k));
 $('sidebar').classList.remove('open'); const pg=PAGES.find(p=>p[0]===k); if($('crumbCur'))$('crumbCur').textContent=pg?pg[1]:''; const tEl=$('title'); if(tEl)tEl.textContent=pg?pg[1]:''; location.hash=k;
 $('content').scrollTop=0;
 if(load)openPanelPage(k);}
$('nav').addEventListener('click',e=>{const b=e.target.closest('[data-page]');if(b)go(b.dataset.page)});
$('menuBtn').onclick=()=>$('sidebar').classList.toggle('open');
const LOADERS={};
/* ---------- overview ---------- */
const visitStatusFa=s=>statusFa(s);
const outcomeFa=s=>({liked:'مشتری ملک را پسندید',not_liked:'مشتری ملک را نپسندید',negotiating:'در حال مذاکره',needs_other:'نیازمند معرفی ملک دیگر',not_visited:'بازدید انجام نشد',no_answer:'مشتری پاسخگو نبود',cancelled:'مشتری منصرف شد',buying:'در حال خرید',selling:'در حال فروش',renting:'در حال اجاره'}[String(s||'').toLowerCase()]||statusFa(s));
async function loadOverview(){
 const [{d},{d:vd}]=await Promise.all([api('/api/manager/overview'),api('/api/manager/sections/visits')]);
 if(!d||d.failed)return;
 if(!d.ok){$('ovStats').innerHTML=empty('دادهٔ نمای کلی در دسترس نیست.');return}
 $('ovStats').innerHTML=[['کل مشتریان',d.customers,'lucide:users-2','ic-blue','customers'],['تقاضای فعال',d.demands,'lucide:clipboard-list','ic-emerald','demands'],['مکالمات باز',d.open_conversations,'lucide:messages-square','ic-orange','conversations'],['کل درخواست‌های بازدید',d.visits_total,'lucide:calendar-range','ic-blue','visits'],['بازدید امروز',d.visits_today,'lucide:calendar-clock','ic-blue','visits'],['بازدید جدید',d.visits_new,'lucide:calendar-plus','ic-orange','visits'],['در انتظار هماهنگی',d.visits_pending,'lucide:calendar-clock','ic-orange','visits'],['بازدید زمان‌بندی‌شده',d.visits_scheduled,'lucide:calendar-check','ic-blue','visits'],['بازدید انجام‌شده',d.visits_completed,'lucide:calendar-check-2','ic-emerald','visits'],['لغوشده',d.visits_cancelled,'lucide:calendar-x','ic-orange','visits'],['بدون نتیجه',d.visits_no_result,'lucide:calendar-question','ic-orange','visits'],['نتیجهٔ ثبت‌شده',d.visit_results_recorded,'lucide:clipboard-check','ic-emerald','visits'],['نرخ تبدیل بازدید',(d.visit_conversion_rate||0)+'٪','lucide:trending-up','ic-emerald','visits'],['وظیفهٔ سررسید',d.due_tasks,'lucide:check-square','ic-orange','tasks'],['مشاور فعال',d.active_advisors,'lucide:user-check','ic-emerald','advisors']]
  .map(([l,v,ic,cls,target])=>`<div class="stat" onclick="go('${target}')"><div class="stat-top"><span class="stat-ic ${cls}"><iconify-icon icon="${ic}"></iconify-icon></span></div><div class="stat-label">${l}</div><div class="stat-val">${typeof v==='string'?esc(v):fa(v)}</div></div>`).join('');
 const attn=[];
 if(d.open_conversations>0)attn.push(['مکالمهٔ باز','lucide:message-circle','ic-orange',d.open_conversations]);
 if(d.due_tasks>0)attn.push(['وظیفهٔ سررسید گذشته','lucide:alarm-clock','ic-orange',d.due_tasks]);
 if(d.visits_today>0)attn.push(['بازدید امروز','lucide:calendar-clock','ic-blue',d.visits_today]);
 $('ovAttention').innerHTML=attn.length?attn.map(([l,ic,cls,n])=>`<div class="attn-row"><span style="display:flex;gap:10px;align-items:center"><span class="act-ic ${cls}"><iconify-icon icon="${ic}"></iconify-icon></span>${l}</span><span class="badge b-p">${fa(n)} مورد</span></div>`).join(''):empty('موردی نیاز به توجه نیست.','با ثبت اولین فعالیت‌ها، موارد مهم اینجا دیده می‌شوند.');
 try{$('todayLabel').textContent=new Intl.DateTimeFormat('fa-IR',{weekday:'long',day:'numeric',month:'long',year:'numeric'}).format(new Date());}catch(e){}
 $('ovRecent').innerHTML=(d.recent_advisors||[]).length?`<table><thead><tr><th>مشاور</th><th>نام کاربری</th><th>وضعیت</th></tr></thead><tbody>${d.recent_advisors.map(a=>`<tr><td>${esc(a.first_name)} ${esc(a.last_name)}</td><td dir="ltr">${esc(a.username)}</td><td>${badge(a.status)}</td></tr>`).join('')}</tbody></table>`:empty('هنوز مشاوری ثبت نشده است.','پس از ایجاد اولین مشاور، خلاصهٔ فعالیت او اینجا دیده می‌شود.');
 if(!vd||vd.failed)return;
 const vitems=(vd&&vd.items)||[];
 $('ovVisits').innerHTML=vitems.length?vitems.slice(0,8).map(v=>`<div class="note-row"><span class="badge b-p">${esc(visitStatusFa(v.request_status||v.status))}</span> <span style="color:#A1A1AA">${dtFa(v.created_at)}</span><div style="margin-top:6px" dir="ltr">${esc(v.property_code||'')}</div><div>مهلت خرید مشتری: ${esc(v.purchase_timing||'ثبت نشده')}</div><div style="font-size:12px;color:#A1A1AA;margin-top:4px">مشتری: ${esc('مشتری ثبت‌شده')} · مشاور: ${esc(v.assigned_advisor_username||'—')}</div><div class="row" style="margin-top:6px"><button class="btn small" onclick="openAssignVisit('${esc(v.visit_id)}')">تخصیص مشاور</button></div></div>`).join(''):empty('درخواست بازدیدی ثبت نشده است.','درخواست‌های جدید بازدید اینجا دیده می‌شوند.');
}
LOADERS.overview=loadOverview;
const dtFa=ts=>{if(!ts)return'—';try{return new Intl.DateTimeFormat('fa-IR',{dateStyle:'medium',timeStyle:'short'}).format(new Date(ts*1000))}catch(e){return'—'}};
/* ---------- phase 8: real AI Chat data ---------- */
const shortId=s=>{s=String(s||'');return s.length>18?s.slice(0,12)+'…':s};
const reqText=r=>{if(!r)return'—';const p=[];const m={buy:'خرید',rent:'اجاره',transaction:'نوع معامله',property_type:'نوع ملک',budget_max:'حداکثر بودجه',budget_min:'حداقل بودجه',area_min:'حداقل متراژ',area_max:'حداکثر متراژ',rooms_min:'حداقل اتاق',rooms_max:'حداکثر اتاق'};for(const[k,v]of Object.entries(r)){if(v===null||v===''||v===false||(Array.isArray(v)&&!v.length))continue;p.push((m[k]||k)+' = '+(Array.isArray(v)?fa(v.length):esc(v)))}return p.length?p.join(' · '):'دارای تقاضا است.'};
const adsSummary=ads=>{if(!ads)return'—';return `معرفی‌شده ${fa((ads.suggested||[]).length)} · مشاهده‌شده ${fa((ads.seen||[]).length)} · پسندیده‌شده ${fa((ads.liked||[]).length)}`};
async function openCustomer(cid){
 const {r,d}=await api('/api/manager/customers/'+encodeURIComponent(cid));
 const el=$('list-customers'); if(!el||!r)return; if(r.ok)go('customers',false);
 if(!r.ok||!d.ok){el.innerHTML=empty('پروفایل مشتری در دسترس نیست.');return}
 const p=d.profile||{};
 const demands=(p.demand_requests||[]).map(x=>`<div class="note-row"><b>تقاضا</b> <span style="color:#A1A1AA">${dtFa(x.created_at)}</span><div style="margin-top:6px;font-size:13px">${esc(reqText(x.requirements))}</div><div style="font-size:12px;color:#A1A1AA;margin-top:4px">فایل مناسب: ${x.has_matching_files?fa((x.suggested_codes||[]).length)+' فایل':'— ندارد'}</div>${x.suggested_codes&&x.suggested_codes.length?`<div dir="ltr" style="margin-top:4px">${x.suggested_codes.map(esc).join('، ')}</div>`:''}</div>`).join('')||empty('تقاضایی برای این مشتری ثبت نشده است.');
 const visits=(p.visits||[]).map(v=>`<div class="note-row"><b>درخواست بازدید</b> <span class="badge b-p">${esc(visitStatusFa(v.request_status||v.status))}</span> <span style="color:#A1A1AA">${dtFa(v.created_at)}</span><div style="margin-top:4px" dir="ltr">${esc(v.property_code||'')}</div><div>مهلت خرید مشتری: ${esc(v.purchase_timing||'ثبت نشده')}</div>${v.result?(v.result.outcome?`<div style="font-size:12px;color:#A1A1AA;margin-top:4px">نتیجه: ${esc(outcomeFa(v.result.outcome))}</div>`:''):''}</div>`).join('')||empty('درخواست بازدیدی ثبت نشده است.');
 const ads=p.suggested_ads||{};
 const adsHtml=`<div class="note-row"><b>آگهی‌های معرفی‌شده</b><div dir="ltr" style="margin-top:4px">${(ads.suggested||[]).map(a=>esc(a.code)).join('، ')||'—'}</div></div><div class="note-row"><b>آگهی‌های مشاهده‌شده</b><div dir="ltr" style="margin-top:4px">${(ads.seen||[]).map(a=>esc(a.code)+' ('+dtFa(a.at)+')').join('، ')||'—'}</div></div><div class="note-row"><b>آگهی‌های پسندیده‌شده</b><div dir="ltr" style="margin-top:4px">${(ads.liked||[]).map(a=>esc(a.code)).join('، ')||'—'}</div></div>`;
 const acts=(p.activities||[]).map(a=>`<div class="note-row"><span class="badge">${esc(ACT_FA[a.action]||'فعالیت')}</span> <span style="color:#A1A1AA">${dtFa(a.created_at)}</span>${a.actor?`<div style="margin-top:4px;font-size:12px;color:#A1A1AA">انجام‌دهنده: ${esc(a.actor)}</div>`:''}</div>`).join('')||empty('فعالیتی ثبت نشده است.', 'فعالیت‌های مرکز مشتری در اینجا دیده می‌شود.');
 el.innerHTML=`<div class="note-row"><button class="btn small ghost" onclick="LOADERS.customers()">بازگشت به فهرست</button> <b>مشتری</b> <span dir="ltr">${esc(p.customer_id)}</span> <span class="badge ${p.phone_verified?'b-s':'b-f'}">موبایل تأییدشده: ${p.phone_verified?'بله':'خیر'}</span>${p.assignment?`<span class="badge b-p">مشاور: ${esc(p.assignment.advisor_username||'')}</span>`:''}<div class="row" style="margin-top:8px"><button class="btn small" onclick="openAssignCustomer('${esc(p.customer_id)}')">تخصیص مشاور</button></div></div>${demands}<h3>آگهی‌ها</h3>${adsHtml}<h3>درخواست‌های بازدید</h3>${visits}<h3>آخرین فعالیت‌ها</h3>${acts}`;
}
window.openCustomer=openCustomer;
function openModal(title, html){ let m=$('mgrModal'); if(!m){ m=document.createElement('div'); m.id='mgrModal'; m.style.cssText='position:fixed;inset:0;background:rgba(0,0,0,.55);display:flex;align-items:center;justify-content:center;z-index:9999;padding:16px'; m.innerHTML='<div style="background:#18181B;border:1px solid #27272A;border-radius:14px;max-width:460px;width:100%;padding:18px;color:#E4E4E7;font-family:inherit"><div id="mgrModalTitle" style="font-weight:700;margin-bottom:10px"></div><div id="mgrModalBody"></div></div>'; document.body.appendChild(m); m.addEventListener('click',e=>{if(e.target===m)closeModal();}); } $('mgrModalTitle').textContent=title; $('mgrModalBody').innerHTML=html; m.style.display='flex'; }
function closeModal(){ const m=$('mgrModal'); if(m) m.style.display='none'; }
window.closeModal=closeModal;
async function advisorPickerHtml(selected){
 const {d}=await api('/api/manager/advisors?q='); if(!d||d.failed)return empty('فهرست مشاوران در دسترس نیست.'); const items=(d.items||[]).filter(a=>a.status!=='disabled');
 return `<input id="advSearch" placeholder="جست‌وجو براساس نام یا نام خانوادگی" style="width:100%;margin-bottom:8px" oninput="filterAdvisorPicker()"><div id="advPickerList" style="max-height:260px;overflow:auto;border:1px solid #27272A;border-radius:10px">${items.map(a=>`<div class="adv-pick" data-name="${esc((a.first_name||'')+' '+(a.last_name||'')+' '+a.username)}" onclick="selectAdvisor('${esc(a.username)}')" style="padding:8px 10px;cursor:pointer;border-bottom:1px solid #27272A;display:flex;justify-content:space-between"><span>${esc(a.first_name)} ${esc(a.last_name)}</span><span style="color:#71717A;font-size:12px">${esc(a.username)}</span></div>`).join('')||'<div style="padding:10px;color:#71717A">مشاور فعالی یافت نشد.</div>'}</div><input type="hidden" id="selectedAdvisor" value="${esc(selected||'')}"><div class="row" style="margin-top:10px"><button class="btn small" onclick="confirmAdvisorPick()">تأیید تخصیص</button><button class="btn small ghost" onclick="closeModal()">انصراف</button></div>`;
}
window.filterAdvisorPicker=()=>{ const q=($('advSearch')||{}).value||''; const ql=q.toLowerCase(); document.querySelectorAll('.adv-pick').forEach(el=>{ el.style.display=(el.dataset.name||'').toLowerCase().includes(ql)?'':'none'; }); };
window.selectAdvisor=u=>{ const h=$('selectedAdvisor'); if(h) h.value=u; document.querySelectorAll('.adv-pick').forEach(el=>el.style.background=''); const target=[...document.querySelectorAll('.adv-pick')].find(el=>el.getAttribute('onclick')===`selectAdvisor('${u}')`); if(target) target.style.background='rgba(59,130,246,.25)'; };
window._pendingAssign=null;
window.openAssignCustomer=cid=>{ window._pendingAssign={kind:'customer',id:cid}; openModal('تخصیص مشتری به مشاور','<div id="advPickerWrap">در حال بارگذاری...</div>'); advisorPickerHtml('').then(h=>{ const w=$('advPickerWrap'); if(w) w.innerHTML=h; }); };
window.openAssignSale=vid=>{ window._pendingAssign={kind:'sale',id:vid}; openModal('تخصیص فایل فروش به مشاور','<div id="advPickerWrap">در حال بارگذاری...</div>'); advisorPickerHtml('').then(h=>{ const w=$('advPickerWrap'); if(w) w.innerHTML=h; }); };
window.openAssignVisit=vid=>{ window._pendingAssign={kind:'visit',id:vid}; openModal('تخصیص بازدید به مشاور','<div id="advPickerWrap">در حال بارگذاری...</div>'); advisorPickerHtml('').then(h=>{ const w=$('advPickerWrap'); if(w) w.innerHTML=h; }); };
window.confirmAdvisorPick=async()=>{ const u=($('selectedAdvisor')||{}).value||''; if(!u){ toast('مشاور را انتخاب کنید.'); return;} const p=window._pendingAssign; if(!p) return; if(p.kind==='customer'){ const {r,d}=await api('/api/manager/customers/'+encodeURIComponent(p.id)+'/assign',{method:'POST',body:JSON.stringify({advisor_username:u.trim()})}); toast(r.ok?'مشتری تخصیص داده شد.':('خطا: '+((d&&d.detail)||r.status))); if(r.ok){ closeModal(); openCustomer(p.id);} } else { const {r,d}=await api((p.kind==='sale'?'/api/manager/sales/':'/api/manager/visits/')+encodeURIComponent(p.id)+'/assign',{method:'POST',body:JSON.stringify({advisor_username:u.trim()})}); toast(r.ok?'تخصیص انجام شد.':('خطا: '+((d&&d.detail)||r.status))); if(r.ok){ closeModal(); p.kind==="sale"?LOADERS.sales():loadVisits();} } };
async function openConv(idv){
 const {r,d}=await api('/api/manager/conversations/'+encodeURIComponent(idv));
 const el=$('list-conversations'); if(!el||!r)return; if(r.ok)go('conversations',false);
 if(!r.ok||!d.ok){el.innerHTML=empty('تاریخچهٔ مکالمه در دسترس نیست.');return}
 const c=d.detail||{}; const msgs=(c.messages||[]).map(m=>`<div class="note-row"><span class="badge ${m.role==='user'?'b-p':'b-s'}">${m.role==='user'?'مشتری':'دستیار'}</span><div style="white-space:pre-wrap;margin-top:6px">${esc(m.content||'')}</div></div>`).join('')||empty('پیام مکالمه در دسترس نیست.', c.expired_session?'نشست این مکالمه منقضی شده است.':'پیامی برای این مکالمه ثبت نشده است.');
 el.innerHTML=`<div class="note-row"><button class="btn small ghost" onclick="LOADERS.conversations()">بازگشت به فهرست</button> <b>مکالمه</b> <span dir="ltr">${esc(c.conversation_id)}</span> <span style="color:#A1A1AA">${dtFa(c.created_at)}</span> ${c.outcome?`<span class="badge">${esc(outcomeFa(c.outcome))}</span>`:''}</div><div class="note-row"><b>تقاضا</b><div style="margin-top:4px;font-size:13px">${esc(reqText(c.requirements))}</div></div>${msgs}<div class="note-row"><b>آگهی‌ها</b><div style="margin-top:4px;font-size:13px">${esc(adsSummary(c.suggested_ads))}</div></div>`;
}
window.openConv=openConv;
async function loadCustomers(){const el=$('list-customers'); const {d}=await api('/api/manager/sections/customers'); if(!d||d.failed)return; const items=filterRows('customers',d.items||[]);
 el.innerHTML=items.length?items.map(c=>`<div class="note-row"><span dir="ltr">${esc(shortId(c.customer_id))}</span> <span class="badge ${c.phone_verified?'b-s':'b-f'}">${c.phone_verified?'موبایل تأییدشده':'بدون موبایل تأییدشده'}</span> <span style="color:#A1A1AA">آخرین مکالمه: ${dtFa(c.last_conversation_at)}</span><div style="margin-top:6px;font-size:13px">${fa(c.conversations)} مکالمه · ${fa(c.demands)} تقاضا · ${fa(c.visits)} بازدید</div>${c.assignment?`<div style="font-size:12px;margin-top:4px">مشاور: <span dir="ltr">${esc(c.assignment.advisor_username||'')}</span></div>`:''}<div class="row" style="margin-top:6px"><button class="btn small" onclick="openCustomer('${esc(c.customer_id)}')">مشاهده پروفایل</button><button class="btn small ghost" onclick="openAssignCustomer('${esc(c.customer_id)}')">تخصیص مشاور</button></div></div>`).join(''):empty(d.source==='unavailable'?'منبع دادهٔ مشتری در دسترس نیست.':'مشتری ثبت‌شده‌ای نیست.', d.source==='unavailable'?'اتصال دیتابیس AI Chat روی سرور تنظیم نشده است.':'');}
window.assignFromList=async cid=>{const u=($('ac-'+cid)||{}).value||''; const {r,d}=await api('/api/manager/customers/'+encodeURIComponent(cid)+'/assign',{method:'POST',body:JSON.stringify({advisor_username:u.trim()})}); toast(r.ok?'مشتری تخصیص داده شد.':'خطا: '+((d&&d.detail)||r.status)); if(r.ok)loadCustomers();};
LOADERS.customers=loadCustomers;
async function loadDemands(){const el=$('list-demands'); const {d}=await api('/api/manager/sections/demands'); if(!d||d.failed)return; const items=filterRows('demands',d.items||[]);
 const row=x=>`<div class="note-row"><span dir="ltr">${esc(shortId(x.customer_id))}</span> <span class="badge ${x.has_matching_files?'b-s':'b-p'}">${x.has_matching_files?'دارای فایل مناسب':'بدون فایل مناسب'}</span><div style="margin-top:6px;font-size:13px">${esc(reqText(x.requirements))}</div><div style="font-size:12px;color:#A1A1AA;margin-top:4px">به‌روزرسانی: ${dtFa(x.updated_at)}${x.suggested_codes&&x.suggested_codes.length?' · فایل‌ها: <span dir="ltr">'+x.suggested_codes.map(esc).join('، ')+'</span>':''}</div><div class="row" style="margin-top:6px"><button class="btn small" onclick="openCustomer('${esc(x.customer_id)}')">مشاهده مشتری</button></div></div>`;
 el.innerHTML=items.length?items.map(row).join('') :empty(d.source==='unavailable'?'منبع تقاضاها در دسترس نیست.':'تقاضای ثبت‌شده‌ای نیست.');}
LOADERS.demands=loadDemands;
async function loadVisits(){const el=$('list-visits'); const {d}=await api('/api/manager/sections/visits'); if(!d||d.failed)return; const items=filterRows('visits',d.items||[]);
 el.innerHTML=items.length?items.map(v=>`<div class="note-row"><span class="badge b-p">${esc(visitStatusFa(v.request_status||v.status))}</span> <span style="color:#A1A1AA">${dtFa(v.created_at)}</span><div style="margin-top:6px" dir="ltr">${esc(v.property_code||'')}</div><div>مهلت خرید مشتری: ${esc(v.purchase_timing||'ثبت نشده')}</div><div style="font-size:12px;color:#A1A1AA;margin-top:4px">مشاور: ${esc(v.assigned_advisor_username||'—')}</div><div class="row" style="margin-top:6px"><button class="btn small" onclick="openAssignVisit('${esc(v.visit_id)}')">تخصیص به مشاور</button></div></div>`).join(''):empty(d.source==='unavailable'?'منبع بازدیدها در دسترس نیست.':'درخواست بازدیدی ثبت نشده است.');}
window.assignVisit=async vid=>{};
LOADERS.sales=()=>loadSales('manager');
LOADERS.visits=loadVisits;
async function loadConversations(){const el=$('list-conversations'); const {d}=await api('/api/manager/sections/conversations'); if(!d||d.failed)return; const items=filterRows('conversations',d.items||[]);
 el.innerHTML=items.length?items.map(c=>`<div class="note-row"><span dir="ltr">${esc(shortId(c.conversation_id))}</span> <span style="color:#A1A1AA">${dtFa(c.created_at)}</span> ${c.outcome?`<span class="badge">${esc(outcomeFa(c.outcome))}</span>`:''}<div style="font-size:12px;color:#A1A1AA;margin-top:4px">مشتری: <span dir="ltr">${esc(shortId(c.customer_id)||'—')}</span></div><div class="row" style="margin-top:6px"><button class="btn small" onclick="openConv('${esc(c.conversation_id)}')">تاریخچه مکالمه</button></div></div>`).join(''):empty(d.source==='unavailable'?'منبع مکالمات در دسترس نیست.':'مکالمه‌ای ثبت نشده است.');}
LOADERS.conversations=loadConversations;
LOADERS.campaigns=function(){
 var el=$('list-campaigns');
 if(!el) return;
 if(!window.AIChatCampaigns){ el.innerHTML='<div class="empty">ماژول کمپین بارگذاری نشد.</div>'; return; }
 window.AIChatCampaigns.mount(el,{ apiPrefix:'/api/manager/campaigns', request:api, toast:toast, esc:esc, fa:fa, dt:dtFa, showCreators:false });
};
async function loadReports(){const el=$('list-reports'); const {d}=await api('/api/manager/sections/reports'); if(!d||d.failed)return;
 el.innerHTML=d.ok?`<div class="note-row"><b>آمار واقعی مجموعه</b><div style="margin-top:8px;font-size:13px;line-height:2">مشتری یکتا: ${fa(d.customers)} · تقاضا: ${fa(d.demands)} · مکالمه: ${fa(d.open_conversations)} · بازدید کل: ${fa(d.visits_total)} · بازدید امروز: ${fa(d.visits_today)} · در انتظار هماهنگی: ${fa(d.visits_pending)} · انجام‌شده: ${fa(d.visits_completed)} · لغوشده: ${fa(d.visits_cancelled)} · بدون نتیجه: ${fa(d.visits_no_result)} · نرخ تبدیل: ${fa(d.visit_conversion_rate||0)}٪ · تقاضای بدون فایل: ${fa(d.without_files)}</div><div style="font-size:12px;color:#A1A1AA">وضعیت بازدیدها: ${esc(Object.entries(d.visit_status_counts||{}).map(([k,v])=>visitStatusFa(k)+' = '+fa(v)).join('، ')||'—')}</div></div>`:empty('گزارش در دسترس نیست.');}
LOADERS.reports=loadReports;
async function loadGenericMgr(k) {
 const el=$('list-'+k);
 const {d}=await api('/api/manager/sections/'+k);
 if(!d||d.failed)return;
 if(k==='ai'){el.innerHTML=empty(d.note);return;}
 const items=filterRows(k,d.items||[]);
 el.innerHTML=items.map(x=>k==='tasks'
   ? `<div class="note-row"><b>${esc(x.advisor)}</b> · ${dtFa(x.next_followup_at)}<div>${esc(x.customer_ref||'بدون شناسه مشتری')}</div></div>`
   : `<div class="note-row"><b>کد آگهی ${esc(x.property_code)}</b> · ${dtFa(x.created_at)}<div>مشتری ${esc(shortId(x.customer_id))}</div></div>`
 ).join('')||empty(k==='tasks'?'پیگیری زمان‌دار پیدا نشد.':'آگهی اشتراک‌گذاری‌شده‌ای پیدا نشد.');
}
for(const k of ['tasks','ads','ai'])LOADERS[k]=async()=>loadGenericMgr(k);
/* ---------- phase 9: notifications center + reporter settings ---------- */
async function loadNotifs(){const el=$('list-notifications'); const {d}=await api('/api/manager/notifications'); if(!d||d.failed)return; const items=d.items||[]; const u=$('notifUnread'); if(u)u.textContent=d.unread?fa(d.unread)+' خوانده‌نشده':'';
 el.innerHTML=items.length?items.map(n=>`<div class="note-row" style="${n.read_at?'opacity:.65':''}"><span class="badge ${n.read_at?'':'b-p'}">${esc(notificationLabel(n.kind))}</span> <b>${esc(n.title)}</b> <span style="color:#A1A1AA">${dtFa(n.created_at)}</span><div style="margin-top:6px;font-size:13px">${esc(n.body)}</div><div class="row" style="margin-top:6px">${n.link_path?`<button class="btn small" onclick="go('${esc(n.link_path)}')">مشاهده در بخش مربوطه</button>`:''}${n.read_at?'':`<button class="btn small ghost" onclick="notifRead(${n.id})">علامت خوانده‌شدن</button>`}</div></div>`).join(''):empty('اعلان ثبت‌شده‌ای ندارید.', 'رویدادهای تازهٔ AI Chat CRM اینجا دیده می‌شوند.');}
LOADERS.notifications=loadNotifs;
window.notifRead=async id=>{const {r}=await api('/api/manager/notifications/'+id+'/read',{method:'POST'}); if(r.ok){toast('وضعیت اعلان به‌روز شد.');loadNotifs();}};
window.notifReadAll=async()=>{const {r}=await api('/api/manager/notifications/read-all',{method:'POST'}); if(r.ok){toast('وضعیت اعلان به‌روز شد.');loadNotifs();}};
async function loadReporterSettings(){
 const {d}=await api('/api/manager/reporter/settings'); if(!d||!d.ok)return'';
 const kinds=Object.entries(d.kinds||{}).map(([k,v])=>`<label style="display:flex;gap:8px;align-items:center;margin:6px 0"><input type="checkbox" data-kind="${esc(k)}" ${v?'checked':''}> ${esc((d.kind_labels||{})[k]||k)}</label>`).join('');
 return `<div class="note-row" style="margin-top:14px"><b>گزارشگر اختصاصی AI Chat CRM</b><div style="font-size:12px;color:#A1A1AA;margin-top:4px">توکن بات: ${d.token_configured?'تنظیم شده':'تنظیم نشده'} · گیرندگان مدیر: ${d.manager_recipients_configured?'تنظیم شده':'تنظیم نشده'} (از تنظیمات سرور؛ توکن از پنل قابل مشاهده یا تغییر نیست)</div>${kinds}<label>ساعت گزارش روزانه</label><input id="repDaily" type="time" value="${esc(d.daily_time||'08:00')}"><div class="row" style="margin-top:8px"><button class="btn small" onclick="saveReporterSettings()">ذخیره تنظیمات اعلان</button><button class="btn small ghost" onclick="flushReporter()">ارسال اعلان‌های در صف</button></div></div>`;
}
window.saveReporterSettings=async()=>{const kinds={}; document.querySelectorAll('[data-kind]').forEach(c=>kinds[c.dataset.kind]=c.checked); const {r,d}=await api('/api/manager/reporter/settings',{method:'POST',body:JSON.stringify({kinds,daily_time:($('repDaily')||{}).value||''})}); toast(r.ok?'تنظیمات اعلان ذخیره شد.':'خطا: '+((d&&d.detail)||r.status)); if(r.ok)LOADERS.settings();};
window.flushReporter=async()=>{if(!confirm('اعلان‌های در انتظار ارسال شوند؟'))return;const {r,d}=await api('/api/manager/reporter/flush',{method:'POST'}); toast(r.ok?('ارسال: '+fa(d.sent||0)+' موفق، '+fa(d.failed||0)+' ناموفق'):'خطا: '+((d&&d.detail)||r.status),!r.ok||Number(d.failed)>0); };

LOADERS.settings=async()=>{const {d}=await api('/api/manager/settings'); if(!d||d.failed)return;
 $('setBody').innerHTML=d.ok?`<table><tbody>${Object.entries(d.settings).map(([k,v])=>`<tr><td>${esc(k)}</td><td>${esc(v)}</td></tr>`).join('')}</tbody></table>`+await loadReporterSettings()+`<div class="note" style="color:var(--muted);font-size:12px;margin-top:10px">توکن و گیرندگان بات گزارشگر از تنظیمات سرور خوانده می‌شوند؛ فعال/غیرفعال‌کردن هر نوع اعلان و ساعت گزارش روزانه از همین بخش انجام می‌شود.</div>`
 :empty('تنظیمات در دسترس نیست.');};
/* ---------- advisors (phase 5, unchanged endpoints) ---------- */
const AFIELDS=[['first_name','نام'],['last_name','نام خانوادگی'],['mobile','شماره موبایل (09…)'],['username','نام کاربری (خالی = تولید خودکار)']];
const baleState=a=>{const l=a.bale_link||{};return l.status==='confirmed'?'🟢 متصل':l.status==='expired'?'🔴 منقضی‌شده':l.status==='revoked'?'⚪ لغوشده':'🟡 در انتظار اتصال';};
window.copyBaleLink=async id=>{if(!confirm('لینک جدید جایگزین لینک قبلی شود؟'))return;const{r,d}=await api(`/api/manager/advisors/${id}/bale-link/regenerate`,{method:'POST',body:JSON.stringify({})});if(r.ok&&d.bale_invite_link){try{await navigator.clipboard.writeText(d.bale_invite_link);toast('لینک اتصال جدید کپی شد.');}catch(e){prompt('لینک اتصال به بله (کپی کنید):',d.bale_invite_link);}}else toast('خطا در تولید لینک اتصال.'); loadAdvisors();};
window.revokeBaleLink=async id=>{if(!confirm('اتصال بلهٔ این مشاور لغو شود؟'))return; const{r}=await api(`/api/manager/advisors/${id}/bale-link/revoke`,{method:'POST',body:JSON.stringify({})}); toast(r.ok?'اتصال لغو شد.':'خطا: '+(r.message||r.status)); loadAdvisors();};
$('advFields').innerHTML=AFIELDS.map(([k,l])=>`<label>${l}</label><input name="${k}" ${k==='username'?'dir="ltr"':''}>`).join('');
async function loadAdvisors(){const {d}=await api('/api/manager/advisors?q='+encodeURIComponent($('aq').value)); if(!d||d.failed)return;
 const items=d.items||[];
 $('advBody').innerHTML=items.length?`<table><thead><tr><th>مشاور</th><th>موبایل</th><th>نام کاربری</th><th>وضعیت حساب</th><th>وضعیت اتصال بله</th><th>عملیات</th></tr></thead><tbody>${items.map(a=>`<tr>
 <td>${esc(a.first_name)} ${esc(a.last_name)}</td><td dir="ltr">${esc(a.mobile)}</td><td dir="ltr">${esc(a.username)}</td><td>${badge(a.status)}</td><td>${baleState(a)}</td>
 <td><div class="row">
 <button class="btn small" onclick="advAct(${a.id},'status',{enabled:${a.status==='disabled'?'true':'false'}})">${a.status==='disabled'?'فعال‌سازی':'غیرفعال‌سازی'}</button>
 <button class="btn small" onclick="advAct(${a.id},'resend-invite',{})">ارسال مجدد دعوت‌نامه</button>
 <button class="btn small" onclick="advAct(${a.id},'password-reset',{})">بازیابی رمز عبور</button>
 <button class="btn small" onclick="advAct(${a.id},'revoke-sessions',{})">لغو نشست‌ها</button>
 <button class="btn small" onclick="advEdit(${a.id},'${esc(a.first_name)}','${esc(a.last_name)}','${esc(a.mobile)}')">ویرایش</button>
 <button class="btn small ghost" onclick="copyBaleLink(${a.id})">لینک اتصال بله</button>
 <button class="btn small ghost" onclick="revokeBaleLink(${a.id})">لغو اتصال بله</button>
 </div></td></tr>`).join('')}</tbody></table>`:empty('مشاوری ثبت نشده است.','با فرم بالا اولین مشاور را ایجاد کنید.');}
LOADERS.advisors=loadAdvisors;
window.advAct=async(id,path,body)=>{
 const action={'password-reset':'بازنشانی رمز عبور','revoke-sessions':'لغو نشست‌های فعال','resend-invite':'ارسال مجدد دعوت‌نامه',status:body.enabled?'فعال‌سازی حساب':'غیرفعال‌سازی حساب'}[path];
 if(action&&!confirm(action+' این مشاور انجام شود؟'))return;
 const{r,d}=await api(`/api/manager/advisors/${id}/${path}`,{method:'POST',body:JSON.stringify(body)});if(r.ok&&d.initial_password){try{await navigator.clipboard.writeText(d.initial_username+' / '+d.initial_password);}catch(e){} prompt('نام کاربری و رمز اولیهٔ جدید مشاور (کپی کنید):',d.initial_username+' / '+d.initial_password);}else toast(r.ok?'انجام شد.':'خطا: '+(r.message||r.status));loadAdvisors();};
window.advEdit=async(id,fn,ln,mob)=>{const f=prompt('نام',fn),l=prompt('نام خانوادگی',ln),m=prompt('موبایل',mob);if(!f||!l||!m)return;
 const{r}=await api(`/api/manager/advisors/${id}`,{method:'PUT',body:JSON.stringify({first_name:f,last_name:l,mobile:m})});toast(r.ok?'ویرایش ذخیره شد.':'خطا: '+(r.message||r.status));loadAdvisors();};
$('advCreate').onsubmit=async e=>{e.preventDefault();const data=Object.fromEntries(new FormData(e.target));
 const{r,d}=await api('/api/manager/advisors',{method:'POST',body:JSON.stringify(data)});
 if(r.ok&&d.initial_password){try{await navigator.clipboard.writeText(d.initial_username+' / '+d.initial_password);}catch(err){} prompt('نام کاربری و رمز اولیهٔ مشاور (کپی کنید):',d.initial_username+' / '+d.initial_password);}
 if(r.ok)e.target.reset();
 if(r.ok&&d.bale_invite_link&&d.bale_invite_link!=='https://ble.ir/?start=aicrm_'){try{await navigator.clipboard.writeText(d.bale_invite_link);}catch(err){prompt('لینک اتصال بله را کپی کنید',d.bale_invite_link);loadAdvisors();return;} toast('لینک اتصال بله کپی شد؛ آن را برای مشاور ارسال کنید.');}
 else toast(r.ok?'حساب ایجاد شد. لینک اتصال بله در دسترس نیست؛ ابتدا توکن گزارشگر اختصاصی را تنظیم کنید.':('خطا: '+(d.detail||r.status)));
 loadAdvisors();};
bindPanelSearch($('aq'),'advisors',loadAdvisors);
bindPanelSearch($('globalSearch'),null,()=>{
 $('aq').value=$('globalSearch').value.trim();
 go('advisors');
});
$('logoutBtn').onclick=async()=>{const{r}=await api('/api/auth/logout',{method:'POST'});if(r.ok)location.replace('/login');};
bindPanelControls();
go(location.hash.slice(1)||'overview');
