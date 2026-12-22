const $=id=>document.getElementById(id);
const csrf=(document.cookie.split('; ').find(c=>c.startsWith('aiccrm_advisor_csrf='))||'').split('=')[1]||'';
const H={'Content-Type':'application/json','X-CSRF-Token':decodeURIComponent(csrf)};
const fa=n=>Number(n||0).toLocaleString('fa-IR');
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const empty=(t,s='')=>`<div class="empty"><iconify-icon icon="lucide:inbox"></iconify-icon><div>${esc(t)}</div><div style="font-size:12px">${esc(s)}</div></div>`;
const KIND_FA={note:'یادداشت',call_result:'نتیجه تماس',visit_result:'نتیجه بازدید',followup:'پیگیری'};
const visitStatusFa=s=>({'PENDING':'در انتظار بررسی','PENDING_ASSIGNMENT':'در انتظار تخصیص کارشناس','UNASSIGNED':'در انتظار تخصیص مشاور','ASSIGNED':'ارجاع‌شده به مشاور','SCHEDULED':'بازدید هماهنگ‌شده','COMPLETED':'انجام‌شده','CANCELLED':'لغوشده','NO_RESULT':'بدون نتیجه','NO_SHOW':'مشتری حاضر نشد'}[String(s||'').toUpperCase()]||String(s||'—'));
const outcomeFa=s=>({'liked':'مشتری ملک را پسندید','not_liked':'مشتری ملک را نپسندید','negotiating':'در حال مذاکره','needs_other':'نیازمند معرفی ملک دیگر','not_visited':'بازدید انجام نشد','no_answer':'مشتری پاسخگو نبود','cancelled':'مشتری منصرف شد'}[String(s||'').toLowerCase()]||String(s||'—'));
const dtFa=ts=>{if(!ts)return'—';try{return new Intl.DateTimeFormat('fa-IR',{dateStyle:'medium',timeStyle:'short'}).format(new Date(ts*1000))}catch(e){return'—'}};
const PAGES=[
 ['dashboard','داشبورد','lucide:layout-grid','اصلی',true,'داشبورد'],
 ['notifications','اعلان‌ها','lucide:bell','اصلی',false],
 ['customers','مشتریان من','lucide:users','اصلی',true,'مشتریان'],
 ['conversations','مکالمات AI','lucide:messages-square','اصلی',false],
 ['demands','تقاضاها','lucide:clipboard-list','عملیات',false],
 ['sales','فایل‌های فروش','lucide:house','عملیات',true,'فروش'],['visits','بازدیدها','lucide:calendar-range','عملیات',true,'بازدیدها'],
 ['tasks','وظایف و پیگیری','lucide:check-square','عملیات',true,'وظایف'],
 ['ads','آگهی‌ها','lucide:building-2','ابزار',false],
 ['report','گزارش من','lucide:pie-chart','ابزار',false],
 ['profile','پروفایل','lucide:circle-user-round','ابزار',true,'پروفایل'],
];
(function renderNav(){
 let html='',last='';
 for(const[k,l,i,g]of PAGES){if(g!==last){if(last)html+='</div>';html+=`<div class="nav-group"><div class="nav-group-title">${g}</div>`;last=g;}
  html+=`<button data-page="${k}"><iconify-icon icon="${i}"></iconify-icon>${l}</button>`;}
 html+='</div>';$('nav').innerHTML=html;
 $('morePages').replaceChildren(...PAGES.map(([key,label])=>new Option(label,key)));
 $('morePages').onchange=e=>go(e.target.value);
 $('bottomNav').innerHTML=PAGES.filter(p=>p[4]).map(p=>`<button data-page="${p[0]}"><iconify-icon icon="${p[2]}"></iconify-icon>${p[5]||p[1]}</button>`).join('');
})();
const LOADERS={};
function go(k,load=true){
 if(!PAGES.some(row=>row[0]===k))k=PAGES[0][0];
 if($('morePages'))$('morePages').value=k;

 document.querySelectorAll('[data-page]').forEach(b=>b.classList.toggle('active',b.dataset.page===k));
 document.querySelectorAll('.page').forEach(p=>p.classList.toggle('active',p.id==='page-'+k));
 const pg=PAGES.find(p=>p[0]===k); if($('crumbCur'))$('crumbCur').textContent=pg?pg[1]:'';
 location.hash=k; $('content').scrollTop=0;
 if(load)openPanelPage(k);
}
window.go=go;
document.addEventListener('click',e=>{const b=e.target.closest('[data-page]');if(b)go(b.dataset.page)});
try{$('todayLabel').textContent=new Intl.DateTimeFormat('fa-IR',{weekday:'long',day:'numeric',month:'long',year:'numeric'}).format(new Date());}catch(e){}
/* ---------- dashboard ---------- */
function noteRow(n){return `<div class="note-row"><div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><span class="badge b-s">${esc(KIND_FA[n.kind]||n.kind)}</span><span style="font-size:12px;color:#71717A">${dtFa(n.created_at)}</span>${n.customer_ref?`<span class="badge" dir="ltr">${esc(n.customer_ref)}</span>`:''}</div><div style="margin-top:6px;white-space:pre-wrap">${esc(n.body||'—')}</div>${n.next_followup_at?`<div style="font-size:12px;color:#FB923C;margin-top:4px">پیگیری بعدی: ${dtFa(n.next_followup_at)}</div>`:''}</div>`}
async function loadDashboard(){
 const [{d},{d:vd}]=await Promise.all([api('/api/advisor/overview'),api('/api/advisor/sections/visits')]);
 if(!d||d.failed)return;
 if(!d.ok){$('ovStats').innerHTML=empty('دادهٔ داشبورد در دسترس نیست.');return}
 $('ovStats').innerHTML=[['مشتریان اختصاص‌یافته',d.assigned_customers,'lucide:users','ic-green'],['مکالمات باز مشتریان من',d.open_conversations,'lucide:messages-square','ic-blue'],['کل درخواست‌های بازدید',d.visits_total,'lucide:calendar-range','ic-blue'],['بازدید جدید',d.visits_new,'lucide:calendar-plus','ic-orange'],['در انتظار هماهنگی',d.visits_pending,'lucide:calendar-clock','ic-orange'],['بازدید زمان‌بندی‌شده',d.visits_scheduled,'lucide:calendar-check','ic-blue'],['بازدید انجام‌شده',d.visits_completed,'lucide:calendar-check-2','ic-green'],['لغوشده',d.visits_cancelled,'lucide:calendar-x','ic-orange'],['بدون نتیجه',d.visits_no_result,'lucide:calendar-question','ic-orange'],['نتیجهٔ ثبت‌شده',d.visit_results_recorded,'lucide:clipboard-check','ic-green'],['نرخ تبدیل بازدید',(d.visit_conversion_rate||0)+'٪','lucide:trending-up','ic-green'],['پیگیری‌های سررسیدشده',d.due_followups,'lucide:alarm-clock','ic-orange'],['تقاضاهای فعال مشتریان من',d.active_demands,'lucide:clipboard-list','ic-green'],['یادداشت‌های ثبت‌شده توسط من',d.my_notes,'lucide:sticky-note','ic-blue']]
  .map(([l,v,ic,cls])=>`<div class="stat"><div class="stat-ic ${cls}"><iconify-icon icon="${ic}"></iconify-icon></div><div class="stat-label">${l}</div><div class="stat-val">${typeof v==='string'?esc(v):fa(v)}</div></div>`).join('');
 $('ovFollowups').innerHTML=(d.upcoming||[]).length?d.upcoming.map(noteRow).join(''):empty('پیگیری پیش رویی ندارم.','با ثبت زمان پیگیری بعدی برای هر یادداشت یا نتیجه تماس، اینجا دیده می‌شود.');
 $('ovNotes').innerHTML=(d.recent_notes||[]).length?d.recent_notes.map(noteRow).join(''):empty('هنوز یادداشتی ثبت نشده است.','از بخش «وظایف و پیگیری» اولین یادداشت یا نتیجه تماس را ثبت کنید.');
 if(!vd||vd.failed)return;
 const vitems=(vd&&vd.items)||[];
 $('ovVisits').innerHTML=vitems.length?vitems.slice(0,8).map(v=>`<div class="note-row">${assignedContact(v)}<span class="badge b-p">${esc(visitStatusFa(v.request_status||v.status))}</span> <span style="color:#A1A1AA">${dtFa(v.created_at)}</span><div style="margin-top:6px" dir="ltr">${esc(v.property_code||'')}</div><div>مهلت خرید مشتری: ${esc(v.purchase_timing||'ثبت نشده')}</div><div style="font-size:12px;color:#A1A1AA;margin-top:4px">زمان هماهنگ‌شده: ${dtFa(v.scheduled_at)}${v.manager_note? ' · توضیحات مدیر: '+esc(v.manager_note):''}</div><div class="row" style="margin-top:6px"><button class="btn small" onclick="go('visits')">مشاهده جزئیات</button></div></div>`).join(''):empty('درخواست بازدیدی ثبت نشده است.','درخواست‌های ارجاع‌شده به شما اینجا دیده می‌شوند.');
}
LOADERS.dashboard=loadDashboard;
/* ---------- phase 9: my notifications center (own rows only) ---------- */
async function loadMyNotifs(){const el=$('list-notifications'); const {d}=await api('/api/advisor/notifications'); if(!d||d.failed)return; const items=d.items||[]; const u=$('notifUnread'); if(u)u.textContent=d.unread?fa(d.unread)+' خوانده‌نشده':'';
 el.innerHTML=items.length?items.map(n=>`<div class="note-row" style="${n.read_at?'opacity:.65':''}"><span class="badge ${n.read_at?'':'b-s'}">${esc(notificationLabel(n.kind))}</span> <b>${esc(n.title)}</b> <span style="color:#71717A">${dtFa(n.created_at)}</span><div style="margin-top:6px;font-size:13px">${esc(n.body)}</div><div class="row" style="margin-top:6px">${n.link_path?`<button class="btn small" onclick="go('${esc(n.link_path)}')">مشاهده در بخش مربوطه</button>`:''}${n.read_at?'':`<button class="btn small ghost" onclick="notifRead(${n.id})">علامت خوانده‌شدن</button>`}</div></div>`).join(''):empty('اعلان ثبت‌شده‌ای ندارید.', 'تخصیص مشتری و بازدید و پیگیری‌های عقب‌افتادهٔ شما اینجا دیده می‌شوند.');}
LOADERS.notifications=loadMyNotifs;
window.notifRead=async id=>{const {r}=await api('/api/advisor/notifications/'+id+'/read',{method:'POST'}); if(r.ok){toast('وضعیت اعلان به‌روز شد.');loadMyNotifs();}};
window.notifReadAll=async()=>{const {r}=await api('/api/advisor/notifications/read-all',{method:'POST'}); if(r.ok){toast('وضعیت اعلان به‌روز شد.');loadMyNotifs();}};
/* ---------- phase 8: assigned AI Chat data only ---------- */
const shortId=s=>{s=String(s||'');return s.length>18?s.slice(0,12)+'…':s};
const reqText=r=>{if(!r)return'—';const p=[];const m={buy:'خرید',rent:'اجاره',transaction:'نوع معامله',property_type:'نوع ملک',budget_max:'حداکثر بودجه',budget_min:'حداقل بودجه',area_min:'حداقل متراژ',area_max:'حداکثر متراژ',rooms_min:'حداقل اتاق',rooms_max:'حداکثر اتاق'};for(const[k,v]of Object.entries(r)){if(v===null||v===''||v===false||(Array.isArray(v)&&!v.length))continue;p.push((m[k]||k)+' = '+(Array.isArray(v)?fa(v.length):esc(v)))}return p.length?p.join(' · '):'دارای تقاضا است.'};
const outcomeForm=cid=>`<div class="note-row"><b>ثبت نتیجه</b><div class="row" style="margin-top:8px"><select id="ok-${cid}"><option value="call">نتیجه تماس</option><option value="visit">نتیجه بازدید</option><option value="negotiation">مذاکره</option><option value="deal">معامله</option></select><input id="ob-${cid}" placeholder="متن نتیجه…"><input type="datetime-local" id="on-${cid}" aria-label="پیگیری بعدی"><button class="btn small" onclick="recordOutcome('${cid}')">ثبت</button></div></div>`;
const visitResultForm=cid=>`<div class="note-row"><b>ثبت نتیجه بازدید</b><div class="row" style="margin-top:8px"><select id="vr-${cid}"><option value="liked">مشتری ملک را پسندید</option><option value="not_liked">مشتری ملک را نپسندید</option><option value="negotiating">در حال مذاکره</option><option value="needs_other">نیازمند معرفی ملک دیگر</option><option value="not_visited">بازدید انجام نشد</option><option value="no_answer">مشتری پاسخگو نبود</option><option value="cancelled">مشتری منصرف شد</option></select><input id="vrn-${cid}" placeholder="دلیل یا توضیحات"><input type="datetime-local" id="vrf-${cid}" aria-label="پیگیری بعدی"><button class="btn small" onclick="recordVisitResult('${cid}')">ثبت</button></div></div>`;
window.recordVisitResult=async cid=>{const res=($('vr-'+cid)||{}).value||'liked'; const note=($('vrn-'+cid)||{}).value||''; const ndt=($('vrf-'+cid)||{}).value; let nxt=0; if(ndt){const t=Date.parse(ndt); if(!isNaN(t))nxt=Math.floor(t/1000);} const labels={liked:'مشتری ملک را پسندید',not_liked:'مشتری ملک را نپسندید',negotiating:'در حال مذاکره',needs_other:'نیازمند معرفی ملک دیگر',not_visited:'بازدید انجام نشد',no_answer:'مشتری پاسخگو نبود',cancelled:'مشتری منصرف شد'}; const {r,d}=await api('/api/advisor/outcomes',{method:'POST',body:JSON.stringify({kind:'visit',customer_id:cid,body:labels[res]+(note?' — '+note:''),next_followup_at:nxt})}); toast(r.ok?'نتیجه ثبت شد.':'خطا: '+((d&&d.detail)||r.status)); if(r.ok&&location.hash==='#dashboard')loadDashboard();};
window.recordOutcome=async cid=>{const kind=($('ok-'+cid)||{}).value||'call'; const body=($('ob-'+cid)||{}).value||''; const ndt=($('on-'+cid)||{}).value; let nxt=0; if(ndt){const t=Date.parse(ndt); if(!isNaN(t))nxt=Math.floor(t/1000);} const {r,d}=await api('/api/advisor/outcomes',{method:'POST',body:JSON.stringify({kind,customer_id:cid,body,next_followup_at:nxt})}); toast(r.ok?'نتیجه ثبت شد.':'خطا: '+((d&&d.detail)||r.status)); if(r.ok&&location.hash==='#dashboard')loadDashboard();};
const shareForm=cid=>`<div class="note-row"><b>اشتراک آگهی با مشتری</b><div class="row" style="margin-top:8px"><input id="sc-${cid}" placeholder="کد ملک" dir="ltr"><input id="sn-${cid}" placeholder="یادداشت (اختیاری)"><button class="btn small" onclick="shareAd('${cid}')">اشتراک</button></div></div>`;
window.shareAd=async cid=>{const {r,d}=await api('/api/advisor/ads/share',{method:'POST',body:JSON.stringify({customer_id:cid,property_code:($('sc-'+cid)||{}).value||'',note:($('sn-'+cid)||{}).value||''})}); toast(r.ok?'آگهی اشتراک‌گذاری شد.':'خطا: '+((d&&d.detail)||r.status)); if(r.ok&&location.hash==='#ads')LOADERS.ads();};
function assignedContact(row){
 const info=row.contact;
 if(!info)return '';
 const digits=String(info.phone||'').replace(/[۰-۹]/g,d=>String('۰۱۲۳۴۵۶۷۸۹'.indexOf(d))).replace(/[^0-9]/g,'');
 const phone=/^09[0-9]{9}$/.test(digits)
   ? '<a class="btn small" href="tel:'+digits+'">تماس با <bdi dir="ltr">'+esc(info.phone)+'</bdi></a>'
   : '<small>'+(info.phone_status==='restricted'?'رضایت تماس ثبت نشده':'شماره در دسترس نیست')+'</small>';
 return '<div class="row" style="align-items:center;gap:10px;flex-wrap:wrap;margin:8px 0"><strong>'+esc(info.name||'مشتری')+'</strong>'+phone+'</div>';
}
async function openMyCustomer(cid){
 const {r,d}=await api('/api/advisor/customers/'+encodeURIComponent(cid));
 const el=$('list-customers'); if(!el||!r)return; if(r.ok)go('customers',false);
 if(!r.ok||!d.ok){el.innerHTML=empty('پروفایل مشتری اختصاص‌یافته در دسترس نیست.');return}
 const p=d.profile||{};
 const demands=(p.demand_requests||[]).map(x=>`<div class="note-row"><b>تقاضا</b> <span style="color:#71717A">${dtFa(x.created_at)}</span><div style="margin-top:6px;font-size:13px">${esc(reqText(x.requirements))}</div><div style="font-size:12px;color:#71717A;margin-top:4px">فایل مناسب: ${x.has_matching_files?fa((x.suggested_codes||[]).length)+' فایل':'— ندارد'}</div></div>`).join('')||empty('تقاضایی برای این مشتری ثبت نشده است.');
 const visits=(p.visits||[]).map(v=>`<div class="note-row"><b>درخواست بازدید</b> <span class="badge">${esc(visitStatusFa(v.request_status||v.status))}</span> <span style="color:#71717A">${dtFa(v.created_at)}</span><div style="margin-top:4px" dir="ltr">${esc(v.property_code||'')}</div><div>مهلت خرید مشتری: ${esc(v.purchase_timing||'ثبت نشده')}</div></div>`).join('')||empty('درخواست بازدیدی ثبت نشده است.');
 const ads=p.suggested_ads||{};
 const adsHtml=`<div class="note-row"><b>آگهی‌های معرفی‌شده</b><div dir="ltr" style="margin-top:4px">${(ads.suggested||[]).map(a=>esc(a.code)).join('، ')||'—'}</div></div><div class="note-row"><b>آگهی‌های مشاهده‌شده</b><div dir="ltr" style="margin-top:4px">${(ads.seen||[]).map(a=>esc(a.code)+' ('+dtFa(a.at)+')').join('، ')||'—'}</div></div><div class="note-row"><b>آگهی‌های پسندیده‌شده</b><div dir="ltr" style="margin-top:4px">${(ads.liked||[]).map(a=>esc(a.code)).join('، ')||'—'}</div></div>`;
 el.innerHTML=`<div class="note-row"><button class="btn small ghost" onclick="LOADERS.customers()">بازگشت به فهرست</button> <b>مشتری من</b>${assignedContact(p)} <span dir="ltr">${esc(p.customer_id)}</span> <span class="badge ${p.phone_verified?'b-s':'b-f'}">موبایل تأییدشده: ${p.phone_verified?'بله':'خیر'}</span></div>${demands}<h3>آگهی‌ها</h3>${adsHtml}<h3>درخواست‌های بازدید</h3>${visits}${outcomeForm(p.customer_id)}${shareForm(p.customer_id)}`;
}
window.openMyCustomer=openMyCustomer;
async function openMyConv(idv){
 const {r,d}=await api('/api/advisor/conversations/'+encodeURIComponent(idv));
 const el=$('list-conversations'); if(!el||!r)return; if(r.ok)go('conversations',false);
 if(!r.ok||!d.ok){el.innerHTML=empty('تاریخچهٔ مکالمه در دسترس نیست.');return}
 const c=d.detail||{}; const msgs=(c.messages||[]).map(m=>`<div class="note-row"><span class="badge ${m.role==='user'?'b-p':'b-s'}">${m.role==='user'?'مشتری':'دستیار'}</span><div style="white-space:pre-wrap;margin-top:6px">${esc(m.content||'')}</div></div>`).join('')||empty('پیام مکالمه در دسترس نیست.', c.expired_session?'نشست این مکالمه منقضی شده است.':'');
 el.innerHTML=`<div class="note-row"><button class="btn small ghost" onclick="LOADERS.conversations()">بازگشت به فهرست</button> <b>مکالمه</b> <span dir="ltr">${esc(c.conversation_id)}</span> <span style="color:#71717A">${dtFa(c.created_at)}</span></div><div class="note-row"><b>تقاضا</b><div style="margin-top:4px;font-size:13px">${esc(reqText(c.requirements))}</div></div>${msgs}`;
}
window.openMyConv=openMyConv;
async function loadMyCustomers(){const el=$('list-customers'); const q=($('custQ')||{}).value||''; const {d}=await api('/api/advisor/sections/customers?q='+encodeURIComponent(q)); if(!d||d.failed)return; const items=filterRows('customers',d.items||[]);
 el.innerHTML=items.length?items.map(c=>`<div class="note-row">${assignedContact(c)}<span dir="ltr">${esc(shortId(c.customer_id))}</span> <span class="badge ${c.phone_verified?'b-s':'b-f'}">${c.phone_verified?'موبایل تأییدشده':'بدون موبایل تأییدشده'}</span> <span style="color:#71717A">آخرین مکالمه: ${dtFa(c.last_conversation_at)}</span><div style="margin-top:6px;font-size:13px">${fa(c.conversations)} مکالمه · ${fa(c.demands)} تقاضا · ${fa(c.visits)} بازدید</div><div class="row" style="margin-top:6px"><button class="btn small" onclick="openMyCustomer('${esc(c.customer_id)}')">مشاهده پروفایل مشتری</button></div></div>`).join(''):empty(d.source==='unavailable'?'منبع داده در دسترس نیست.':'مشتری اختصاص‌یافته‌ای ندارم.', d.scope?'فقط مشتریان تخصیص‌یافته به شما نمایش داده می‌شوند.':'');}
LOADERS.customers=loadMyCustomers;
async function loadMyDemands(){const el=$('list-demands'); const {d}=await api('/api/advisor/sections/demands'); if(!d||d.failed)return; const items=filterRows('demands',d.items||[]);
 const row=x=>`<div class="note-row"><span dir="ltr">${esc(shortId(x.customer_id))}</span> <span class="badge ${x.has_matching_files?'b-s':'b-p'}">${x.has_matching_files?'دارای فایل مناسب':'بدون فایل مناسب'}</span><div style="margin-top:6px;font-size:13px">${esc(reqText(x.requirements))}</div><div style="font-size:12px;color:#71717A;margin-top:4px">به‌روزرسانی: ${dtFa(x.updated_at)}</div></div>`;
 el.innerHTML=items.length?items.map(row).join(''):empty(d.source==='unavailable'?'منبع تقاضاها در دسترس نیست.':'تقاضای فعالی برای مشتریان من ثبت نشده است.');}
LOADERS.demands=loadMyDemands;
async function loadMyVisits(){const el=$('list-visits'); const {d}=await api('/api/advisor/sections/visits'); if(!d||d.failed)return; const items=filterRows('visits',d.items||[]);
 el.innerHTML=items.length?items.map(v=>`<div class="note-row">${assignedContact(v)}<span class="badge">${esc(visitStatusFa(v.request_status||v.status))}</span> <span style="color:#71717A">${dtFa(v.created_at)}</span><div style="margin-top:6px" dir="ltr">${esc(v.property_code||'')}</div><div>مهلت خرید مشتری: ${esc(v.purchase_timing||'ثبت نشده')}</div><div style="font-size:12px;color:#71717A;margin-top:4px">زمان هماهنگ‌شده: ${dtFa(v.scheduled_at)}</div>${visitResultForm(v.customer_id||'')}</div>`).join(''):empty(d.source==='unavailable'?'منبع بازدیدها در دسترس نیست.':'درخواست بازدیدی برای مشتریان من ثبت نشده است.');}
LOADERS.sales=()=>loadSales('advisor');
LOADERS.visits=loadMyVisits;
async function loadMyConvs(){const el=$('list-conversations'); const {d}=await api('/api/advisor/sections/conversations'); if(!d||d.failed)return; const items=filterRows('conversations',d.items||[]);
 el.innerHTML=items.length?items.map(c=>`<div class="note-row"><span dir="ltr">${esc(shortId(c.conversation_id))}</span> <span style="color:#71717A">${dtFa(c.created_at)}</span><div style="font-size:12px;color:#71717A;margin-top:4px">مشتری: <span dir="ltr">${esc(shortId(c.customer_id))}</span></div><div class="row" style="margin-top:6px"><button class="btn small" onclick="openMyConv('${esc(c.conversation_id)}')">تاریخچه مکالمه</button></div></div>`).join(''):empty(d.source==='unavailable'?'منبع مکالمات در دسترس نیست.':'مکالمه‌ای برای مشتریان من ثبت نشده است.');}
LOADERS.conversations=loadMyConvs;
async function loadMyAds(){const el=$('list-ads'); const {d}=await api('/api/advisor/sections/ads'); if(!d||d.failed)return; const items=filterRows('ads',d.items||[]);
 el.innerHTML=items.length?items.map(a=>`<div class="note-row"><span dir="ltr">${esc(a.property_code||'')}</span> <span style="color:#71717A">${dtFa(a.created_at)}</span><div style="font-size:12px;color:#71717A;margin-top:4px">مشتری: <span dir="ltr">${esc(shortId(a.customer_id||''))}</span>${a.note?' · '+esc(a.note):''}</div></div>`).join(''):empty('اشتراک‌گذاری آگهی ثبت‌شده‌ای ندارم.', 'آگهی‌های معرفی‌شده، مشاهده‌شده و پسندیده‌شده در پروفایل هر مشتری نمایش داده می‌شوند.');}
LOADERS.ads=loadMyAds;
async function loadMyReport(){const el=$('list-report'); const {d}=await api('/api/advisor/sections/report'); if(!d||d.failed)return;
 el.innerHTML=d.ok?`<div class="note-row"><b>گزارش عملکرد من (فقط مشتریان اختصاص‌یافته)</b><div style="margin-top:8px;font-size:13px;line-height:2">مشتری: ${fa(d.customers)} · تقاضا: ${fa(d.demands)} · مکالمه: ${fa(d.open_conversations)} · بازدید: ${fa(d.visits_total)} · تقاضای بدون فایل: ${fa(d.without_files)}</div><div style="font-size:12px;color:#71717A">وضعیت بازدیدها: ${esc(Object.entries(d.visit_status_counts||{}).map(([k,v])=>visitStatusFa(k)+' = '+fa(v)).join('، ')||'—')}</div></div>`:empty('گزارش در دسترس نیست.');}
LOADERS.report=loadMyReport;/* ---------- tasks & notes (own rows only) ---------- */
async function loadTasks(){
 const {d}=await api('/api/advisor/notes'); if(!d||d.failed)return;
 const items=d.items||[];
 $('taskList').innerHTML=items.length?items.map(noteRow).join(''):empty('هنوز یادداشت یا وظیفه‌ای ثبت نشده است.','با فرم بالا اولین یادداشت، نتیجه تماس یا زمان پیگیری بعدی را ثبت کنید.');
}
LOADERS.tasks=loadTasks;
async function submitNote(form,kindOverride){
 const fd=new FormData(form);
 let nxt=0; const ndt=fd.get('next_dt');
 if(ndt){const t=Date.parse(ndt); if(!isNaN(t))nxt=Math.floor(t/1000);}
 if(!fd.get('body')?.trim() && (kindOverride||fd.get('kind'))!=='followup')return toast('متن را وارد کنید.',true);
 if(fd.get('kind')==='followup'&&!nxt)return toast('زمان پیگیری را مشخص کنید.',true);
 const payload={kind:kindOverride||fd.get('kind')||'note',customer_ref:String(fd.get('customer_ref')||'').trim(),body:String(fd.get('body')||'').trim(),next_followup_at:nxt};
 const {r,d}=await api('/api/advisor/notes',{method:'POST',body:JSON.stringify(payload)});
 if(r.ok){toast('ثبت شد.');form.reset();go(location.hash.slice(1));}
 else toast('خطا: '+(d.detail||r.status));
}
$('noteForm').onsubmit=e=>{e.preventDefault();submitNote(e.target);};
$('visitForm').onsubmit=e=>{e.preventDefault();submitNote(e.target,'visit_result');};

/* ---------- profile ---------- */
LOADERS.profile=async()=>{
 const {d}=await api('/api/advisor/profile'); if(!d||d.failed)return;
 if(!d.ok){$('profileBody').innerHTML=empty('پروفایل در دسترس نیست.');return}
 const p=d.profile||{};
 $('profileBody').innerHTML=`<table><tbody>
 ${[['نام کاربری',p.username,'ltr'],['نام',p.first_name],['نام خانوادگی',p.last_name],['موبایل',p.mobile,'ltr'],['وضعیت حساب',({active:'فعال',disabled:'غیرفعال',pending_activation:'در انتظار فعال‌سازی'})[p.status]||p.status]].map(([l,v,dir])=>`<tr><td style="color:#71717A;width:140px">${l}</td><td ${dir==='ltr'?'dir="ltr"':''}>${esc(v||'—')}</td></tr>`).join('')}
 </tbody></table><div style="color:#71717A;font-size:12px;margin-top:10px">تغییر اطلاعات حساب از پنل مشاور انجام نمی‌شود؛ در صورت نیاز با مدیر سامانه در تماس باشید.</div>`;
 if(p.first_name||p.last_name)$('sideName').textContent=((p.first_name||'')+' '+(p.last_name||'')).trim()||p.username||'مشاور';
};
async function logout(){const{r}=await api('/api/auth/logout',{method:'POST'});if(r.ok)location.replace('/login');}
$('logoutBtn').onclick=logout; const lb=$('logoutBtnSide'); if(lb)lb.onclick=logout;
bindPanelControls();
go(PAGES.some(p=>p[0]===location.hash.slice(1))?location.hash.slice(1):'dashboard');

