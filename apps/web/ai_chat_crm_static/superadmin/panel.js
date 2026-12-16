/* Super-admin command center panel. */
const $=id=>document.getElementById(id);
const esc=s=>String(s??'').replace(/[&<>\"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',"'":'&#39;'}[c]));
const fa=n=>{ try{ return Number(n).toLocaleString('fa-IR'); }catch(e){ return String(n??''); } };
const faNum=s=>String(s??'').replace(/[0-9]/g,d=>'۰۱۲۳۴۵۶۷۸۹'[d]);
function dtFa(ts){ if(!ts) return '—'; try{ const n=Number(ts); return new Date((n>1e12?n:n*1000)).toLocaleString('fa-IR'); }catch(e){ return '—'; } }
function csrf(){ const m=document.cookie.match(/(?:^|;\\s*)aiccrm_superadmin_csrf=([^;]+)/); return m?decodeURIComponent(m[1]):''; }
async function api(path,opts={}){ const o={headers:{'Content-Type':'application/json'},...opts}; if((opts.method||'GET')!=='GET') o.headers['X-CSRF-Token']=csrf(); const r=await fetch(path,o); let d={}; try{ d=await r.json(); }catch(e){} if(r.status===401){ location.href='/login'; throw new Error('نشست منقضی شده است.'); } return {r,d}; }
function empty(title,hint){ return `<div class="empty"><iconify-icon icon="lucide:inbox"></iconify-icon><div style="font-weight:700;color:#fff;margin-bottom:4px">${esc(title)}</div>${hint?`<div>${esc(hint)}</div>`:''}</div>`; }
function boolBadge(v,yes='فعال',no='غیرفعال'){ return `<span class="badge ${v?'b-s':'b-f'}">${v?yes:no}</span>`; }
function toast(msg){ const t=$('toast'); if(!t) return; t.textContent=msg; t.classList.add('show'); clearTimeout(t._t); t._t=setTimeout(()=>t.classList.remove('show'),3200); }
function bars(items, maxW=100){ if(!items||!items.length) return empty('داده‌ای موجود نیست',''); const mx=Math.max(...items.map(x=>x[1]||0),1); return items.map(([k,v])=>`<div class="attn-row"><span>${esc(k)}</span><div style="display:flex;align-items:center;gap:8px"><div style="width:${Math.round((v/mx)*140)}px;height:8px;background:#3B82F6;border-radius:4px"></div><b>${fa(v)}</b></div></div>`).join(''); }
function kpiCard(icon, label, value, cls='ic-blue', click=''){ return `<div class="stat" ${click?`onclick="${click}"`:''}><div class="stat-top"><div class="stat-ic ${cls}"><iconify-icon icon="${icon}"></iconify-icon></div></div><div class="stat-label">${esc(label)}</div><div class="stat-val">${fa(value)}</div></div>`; }

const PAGES=[
 ['dashboard','داشبورد','lucide:layout-grid','مرکز فرماندهی'],
 ['alerts','مرکز هشدارها','lucide:bell','مرکز فرماندهی'],
 ['market','هوش بازار','lucide:brain','هوش تجاری'],
 ['opportunities','فرصت‌های بازار','lucide:target','هوش تجاری'],
 ['funnel','قیف فروش','lucide:filter','هوش تجاری'],
 ['analytics','آمار و تحلیل','lucide:bar-chart-3','هوش تجاری'],
 ['customers','مشتریان','lucide:users','عملیات'],
 ['conversations','مکالمات','lucide:messages-square','عملیات'],
 ['demands','تقاضاها','lucide:clipboard-list','عملیات'],
 ['visits','بازدیدها','lucide:calendar-range','عملیات'],
 ['properties','فایل‌های ملکی','lucide:building-2','عملیات'],
 ['tasks','پیگیری‌ها و معاملات','lucide:check-square','عملیات'],
 ['managers','مدیران','lucide:user-cog','مدیریت سازمان'],
 ['advisors','مشاوران','lucide:users','مدیریت سازمان'],
 ['roles','نقش‌ها و دسترسی‌ها','lucide:key-round','مدیریت سازمان'],
 ['campaigns','کمپین‌ها','lucide:megaphone','رشد و بازاریابی'],
 ['sources','منابع جذب مشتری','lucide:link-2','رشد و بازاریابی'],
 ['channels','عملکرد کانال‌ها','lucide:radio','رشد و بازاریابی'],
 ['ai-performance','عملکرد دستیار','lucide:cpu','هوش مصنوعی'],
 ['ai-quality','کیفیت مکالمات','lucide:sparkles','هوش مصنوعی'],
 ['ai-settings','تنظیمات هوش مصنوعی','lucide:sliders','هوش مصنوعی'],
 ['reporter','بات گزارشگر','lucide:bell-ring','ارتباطات'],
 ['notifications','اعلان‌ها و گزارش‌ها','lucide:bell','ارتباطات'],
 ['modules','مدیریت امکانات','lucide:blocks','کنترل سیستم'],
 ['settings','تنظیمات','lucide:settings-2','کنترل سیستم'],
 ['sessions','امنیت و نشست‌ها','lucide:monitor-smartphone','کنترل سیستم'],
 ['services','سلامت سرویس‌ها','lucide:activity','کنترل سیستم'],
 ['audit','تاریخچه فعالیت‌ها','lucide:scroll-text','کنترل سیستم'],
 ['errors','لاگ‌های فنی','lucide:alert-triangle','کنترل سیستم'],
 ['stats','آمار کلی سیستم','lucide:bar-chart-3','کنترل سیستم'],
];
function buildNav(){
  const nav=$('nav'); let h='',last='';
  for(const [id,label,icon,group] of PAGES){
    if(group!==last){ if(last)h+='</div>'; h+=`<div class="nav-group"><div class="nav-group-title">${esc(group)}</div>`; last=group; }
    h+=`<button data-page="${id}" onclick="go('${id}')"><iconify-icon icon="${icon}"></iconify-icon>${esc(label)}</button>`;
  }
  h+='</div>'; nav.innerHTML=h;
}
function go(id){
  document.querySelectorAll('.page').forEach(p=>p.classList.toggle('active',p.id==='page-'+id));
  document.querySelectorAll('#nav button').forEach(b=>b.classList.toggle('active',b.dataset.page===id));
  const item=PAGES.find(p=>p[0]===id); if($('crumbCur')) $('crumbCur').textContent=item?item[1]:id;
  $('sidebar').classList.remove('open');
  const l=LOADERS[id]; if(l) l();
}
const LOADERS={};

// ---------- Dashboard ----------
async function loadDashboard(){
  const {r,d}=await api('/api/superadmin/overview');
  const c=d||{};
  $('dashStats').innerHTML=
    kpiCard('lucide:users','مشتریان یکتا',c.customers||0,'ic-blue','go(\'customers\')')+
    kpiCard('lucide:messages-square','مکالمات جدید',c.open_conversations||0,'ic-blue','go(\'conversations\')')+
    kpiCard('lucide:clipboard-list','تقاضاهای ثبت‌شده',c.demands||0,'ic-emerald','go(\'demands\')')+
    kpiCard('lucide:calendar','درخواست‌های بازدید',c.visits_total||0,'ic-emerald','go(\'visits\')')+
    kpiCard('lucide:target','تقاضاهای بدون فایل',c.without_files||0,'ic-orange','go(\'opportunities\')')+
    kpiCard('lucide:user-cog','مدیران فعال','—','ic-blue','go(\'managers\')');
  // fetch manager/advisor counts
  try{
    const {d:md}=await api('/api/superadmin/manager-accounts');
    const {d:ad}=await api('/api/superadmin/advisor-accounts');
    const mgrs=(md.items||[]).filter(x=>x.enabled!==false).length;
    const advs=(ad.items||[]).filter(x=>x.status!=='disabled').length;
    // replace two cards by re-rendering with counts
    $('dashStats').innerHTML=
      kpiCard('lucide:users','مشتریان یکتا',c.customers||0,'ic-blue','go(\'customers\')')+
      kpiCard('lucide:messages-square','مکالمات جدید',c.open_conversations||0,'ic-blue','go(\'conversations\')')+
      kpiCard('lucide:clipboard-list','تقاضاهای ثبت‌شده',c.demands||0,'ic-emerald','go(\'demands\')')+
      kpiCard('lucide:calendar','درخواست‌های بازدید',c.visits_total||0,'ic-emerald','go(\'visits\')')+
      kpiCard('lucide:target','تقاضاهای بدون فایل',c.without_files||0,'ic-orange','go(\'opportunities\')')+
      kpiCard('lucide:user-cog','مدیران فعال',mgrs,'ic-blue','go(\'managers\')')+
      kpiCard('lucide:users','مشاوران فعال',advs,'ic-emerald','go(\'advisors\')')+
      kpiCard('lucide:user-x','مشتریان بدون پیگیری','—','ic-orange','')+
      kpiCard('lucide:calendar-check','بازدیدهای انجام‌شده', (c.visit_status_counts||{}).done||0,'ic-emerald','')+
      kpiCard('lucide:percent','نرخ تبدیل به بازدید','—','ic-blue','')+
      kpiCard('lucide:percent','نرخ تبدیل به معامله','—','ic-blue','')+
      kpiCard('lucide:activity','بازدیدهای امروز',c.visits_today||0,'ic-emerald','');
  }catch(e){}
  // funnel
  loadFunnelInto('dashFunnel');
  // market bars
  const {d:mi}=await api('/api/superadmin/market-intelligence');
  if(mi && mi.by_area_id){
    $('dashRegions').innerHTML = bars((mi.by_area_id||[]).slice(0,8).map(([k,v])=>[k,v]));
  } else { $('dashRegions').innerHTML=empty('دادهٔ کافی موجود نیست',''); }
  $('dashBudgets').innerHTML = bars((mi.by_budget||[]).slice(0,6));
  $('dashAreas').innerHTML = bars((mi.by_area_range||[]).slice(0,6));
  // opportunities
  const {d:dem}=await api('/api/superadmin/sections/demands');
  const opps=(dem.items||[]).filter(x=>!x.has_matching_files).slice(0,8);
  $('dashOpportunities').innerHTML = opps.length? opps.map(o=>`<div class="attn-row"><span>${esc(o.customer_id)}</span><span class="badge">${esc((o.requirements||{}).property_type||'')}</span><span style="color:#71717A">${fa(((o.requirements||{}).area_min)||'—')}–${fa(((o.requirements||{}).area_max)||'—')} متر</span></div>`).join('') : empty('تقاضای بدون فایلی نیست.','');
  // alerts
  const alerts=[];
  if((c.without_files||0)>0) alerts.push({t:'تقاضای بدون فایل',d:`${fa(c.without_files)} تقاضا فایل مناسب ندارند`,a:'go(\'opportunities\')'});
  if((c.visits_total||0)>0) alerts.push({t:'بازدیدهای بلاتکلیف',d:`${fa(c.visits_total)} درخواست بازدید`,a:'go(\'visits\')'});
  $('dashAlerts').innerHTML = alerts.length? alerts.map(a=>`<div class="attn-row"><div><b>${esc(a.t)}</b><div style="color:#71717A;font-size:12px">${esc(a.d)}</div></div><button class="btn small ghost" onclick="${a.a}">بررسی</button></div>`).join('') : empty('هشداری نیست.','');
  // health
  const {d:svc}=await api('/api/superadmin/services');
  const checks=svc.checks||{};
  $('dashHealth').innerHTML = Object.entries(checks).map(([k,v])=>`<div class="note-row">${esc(k)} — ${boolBadge(v,'فعال','قطع')}</div>`).join('');
  $('dashUpdated').textContent = dtFa(c.generated_at||Date.now()/1000);
  $('dashTrend').innerHTML = '<div style="color:#71717A;font-size:13px">نمودار روند بر اساس دادهٔ واقعی در نسخه‌های بعدی تکمیل می‌شود.</div>';
}
LOADERS.dashboard=loadDashboard;

async function loadFunnelInto(targetId){
  const {d}=await api('/api/superadmin/funnel');
  const stages=d.stages||[];
  if(!stages.length){ $(targetId).innerHTML=empty('دادهٔ کافی موجود نیست',''); return; }
  const mx=Math.max(...stages.map(s=>s.count||0),1);
  $(targetId).innerHTML = stages.map(s=>`<div class="attn-row"><span>${esc(s.label)}</span><div style="display:flex;align-items:center;gap:8px"><div style="width:${Math.round(((s.count||0)/mx)*120)}px;height:8px;background:#8B5CF6;border-radius:4px"></div><b>${fa(s.count||0)}</b></div></div>`).join('');
}

// ---------- Alerts ----------
async function loadAlerts(){
  const {d}=await api('/api/superadmin/overview');
  const items=[];
  if((d.without_files||0)>0) items.push({t:'تقاضای بدون فایل',d:`${fa(d.without_files)} تقاضا فایل مناسب ندارند`,l:'opportunities'});
  if((d.visits_total||0)>0) items.push({t:'بازدیدهای بلاتکلیف',d:`${fa(d.visits_total)} درخواست بازدید ثبت شده`,l:'visits'});
  $('alertsList').innerHTML = items.length? items.map(a=>`<div class="attn-row"><div><b>${esc(a.t)}</b><div style="color:#71717A;font-size:12px">${esc(a.d)}</div></div><button class="btn small ghost" onclick="go('${a.l}')">بررسی</button></div>`).join('') : empty('هشداری ثبت نشده است.','');
}
LOADERS.alerts=loadAlerts;

// ---------- Market intelligence ----------
async function loadMarket(){
  const {d}=await api('/api/superadmin/market-intelligence');
  $('marketStats').innerHTML = kpiCard('lucide:clipboard-list','کل تقاضاها',d.total_demands||0,'ic-emerald')+kpiCard('lucide:target','بدون فایل',d.without_files||0,'ic-orange');
  let h='';
  h+=`<h3 style="color:#fff;margin:12px 0 6px">نوع ملک</h3>`+bars(d.by_property_type||[]);
  h+=`<h3 style="color:#fff;margin:12px 0 6px">نوع معامله</h3>`+bars(d.by_transaction||[]);
  h+=`<h3 style="color:#fff;margin:12px 0 6px">بودجه</h3>`+bars(d.by_budget||[]);
  h+=`<h3 style="color:#fff;margin:12px 0 6px">متراژ</h3>`+bars(d.by_area_range||[]);
  h+=`<h3 style="color:#fff;margin:12px 0 6px">تعداد اتاق</h3>`+bars(d.by_rooms||[]);
  h+=`<h3 style="color:#fff;margin:12px 0 6px">شناسه منطقه</h3>`+bars((d.by_area_id||[]).slice(0,15));
  $('marketBody').innerHTML=h;
}
LOADERS.market=loadMarket;

// ---------- Opportunities ----------
async function loadOpportunities(){
  const {d}=await api('/api/superadmin/sections/demands');
  const opps=(d.items||[]).filter(x=>!x.has_matching_files);
  if(!opps.length){ $('oppBody').innerHTML=empty('تقاضای بدون فایلی نیست.',''); return; }
  $('oppBody').innerHTML = `<table><thead><tr><th>مشتری</th><th>نوع ملک</th><th>معامله</th><th>متراژ</th><th>بودجه</th><th>فایل منطبق</th></tr></thead><tbody>`+
    opps.map(o=>{const r=o.requirements||{};return `<tr><td>${esc(o.customer_id)}</td><td>${esc(r.property_type||'—')}</td><td>${esc(r.transaction||'—')}</td><td>${fa(r.area_min||'—')}–${fa(r.area_max||'—')}</td><td>${fa(r.budget_min||'—')}–${fa(r.budget_max||'—')}</td><td>${fa((o.suggested_codes||[]).length)}</td></tr>`;}).join('')+`</tbody></table>`;
}
LOADERS.opportunities=loadOpportunities;

// ---------- Funnel ----------
async function loadFunnel(){
  const {d}=await api('/api/superadmin/funnel');
  const stages=d.stages||[];
  if(!stages.length){ $('funnelBody').innerHTML=empty('دادهٔ کافی موجود نیست',''); return; }
  const mx=Math.max(...stages.map(s=>s.count||0),1);
  $('funnelBody').innerHTML = stages.map(s=>`<div class="attn-row"><span>${esc(s.label)}</span><div style="display:flex;align-items:center;gap:8px"><div style="width:${Math.round(((s.count||0)/mx)*200)}px;height:10px;background:#8B5CF6;border-radius:4px"></div><b>${fa(s.count||0)}</b></div></div>`).join('');
}
LOADERS.funnel=loadFunnel;

// ---------- Analytics ----------
async function loadAnalytics(){
  const {d}=await api('/api/superadmin/stats');
  let h='';
  if(d.report&&d.report.totals) h+=Object.entries(d.report.totals).map(([k,v])=>`<div class="note-row">${esc(k)}: <b>${fa(v)}</b></div>`).join('');
  h+=Object.entries(d.sessions_by_panel||{}).map(([k,v])=>`<div class="note-row">نشست (${esc(k)}): <b>${fa(v)}</b></div>`).join('');
  h+=Object.entries(d.audit_by_event||{}).map(([k,v])=>`<div class="note-row">رویداد ${esc(k)}: <b>${fa(v)}</b></div>`).join('');
  $('analyticsBody').innerHTML = h || empty('داده‌ای موجود نیست','');
}
LOADERS.analytics=loadAnalytics;

// ---------- Customers ----------
let _custData=null;
async function loadCustomers(){
  const q=($('custQ')||{}).value||'';
  const {d}=await api('/api/superadmin/sections/customers?q='+encodeURIComponent(q));
  const items=d.items||[];
  if(!items.length){ $('custBody').innerHTML=empty('مشتری یافت نشد.',''); return; }
  $('custBody').innerHTML = `<table><thead><tr><th>شناسه مشتری</th><th>مکالمات</th><th>تقاضاها</th><th>بازدیدها</th><th>آخرین فعالیت</th><th></th></tr></thead><tbody>`+
    items.map(c=>`<tr><td>${esc(c.customer_id)}</td><td>${fa(c.conversations)}</td><td>${fa(c.demands)}</td><td>${fa(c.visits)}</td><td>${dtFa(c.last_conversation_at)}</td><td><button class="btn small ghost" onclick="openCustomer('${esc(c.customer_id)}')">جزئیات</button></td></tr>`).join('')+`</tbody></table>`;
}
window.openCustomer=id=>{ window._currentCustomer=id; go('customer-detail'); };
LOADERS.customers=loadCustomers;
if($('custQ')) $('custQ').addEventListener('input',()=>{ clearTimeout(window._ct); window._ct=setTimeout(loadCustomers,300); });

async function loadCustomerDetail(){
  const id=window._currentCustomer;
  if(!id){ $('cdBody').innerHTML=empty('مشتری انتخاب نشده.',''); return; }
  $('cdSub').textContent=id;
  const {r,d}=await api('/api/superadmin/customers/'+encodeURIComponent(id));
  if(!r.ok){ $('cdBody').innerHTML=empty('بارگذاری نشد',''); return; }
  const p=d.profile||{};
  let h=`<div class="note-row"><b>شناسه:</b> ${esc(p.customer_id)}</div>`;
  h+=`<div class="note-row"><b>مکالمات:</b> ${fa(p.conversations)} · <b>تقاضاها:</b> ${fa(p.demands)} · <b>بازدیدها:</b> ${fa(p.visits)}</div>`;
  if(p.demand_requests&&p.demand_requests.length){
    h+=`<h3 style="color:#fff;margin:12px 0 6px">تقاضاهای مستقل</h3>`;
    h+=p.demand_requests.map(dr=>`<div class="note-row">${esc(dr.conversation_id)} — ${esc((dr.requirements||{}).property_type||'')} ${esc((dr.requirements||{}).transaction||'')} · فایل: ${dr.has_matching_files?'بله':'خیر'}</div>`).join('');
  }
  if(p.conversations&&p.conversations.length){
    h+=`<h3 style="color:#fff;margin:12px 0 6px">مکالمات</h3>`;
    h+=p.conversations.map(c=>`<div class="note-row">${esc(c.id)} · ${dtFa(c.created_at)} <button class="btn small ghost" onclick="openConversation('${esc(c.id)}')">مشاهده</button></div>`).join('');
  }
  $('cdBody').innerHTML=h;
}
LOADERS['customer-detail']=loadCustomerDetail;

// ---------- Conversations ----------
async function loadConversations(){
  const q=($('convQ')||{}).value||'';
  const {d}=await api('/api/superadmin/sections/conversations?q='+encodeURIComponent(q));
  const items=d.items||[];
  if(!items.length){ $('convBody').innerHTML=empty('مکالمه‌ای یافت نشد.',''); return; }
  $('convBody').innerHTML = `<table><thead><tr><th>شناسه مکالمه</th><th>مشتری</th><th>تاریخ</th><th>نتیجه</th><th></th></tr></thead><tbody>`+
    items.map(c=>`<tr><td>${esc(c.conversation_id)}</td><td>${esc(c.customer_id)}</td><td>${dtFa(c.created_at)}</td><td>${esc(c.outcome||'—')}</td><td><button class="btn small ghost" onclick="openConversation('${esc(c.conversation_id)}')">مشاهده</button></td></tr>`).join('')+`</tbody></table>`;
}
window.openConversation=id=>{ window._currentConv=id; go('conversation-detail'); };
LOADERS.conversations=loadConversations;
if($('convQ')) $('convQ').addEventListener('input',()=>{ clearTimeout(window._cvt); window._cvt=setTimeout(loadConversations,300); });

async function loadConversationDetail(){
  const id=window._currentConv;
  if(!id){ $('cvdBody').innerHTML=empty('مکالمه انتخاب نشده.',''); return; }
  $('cvdSub').textContent=id;
  const {r,d}=await api('/api/superadmin/conversations/'+encodeURIComponent(id));
  if(!r.ok){ $('cvdBody').innerHTML=empty('بارگذاری نشد',''); return; }
  const det=d.detail||{};
  let h=`<div class="note-row"><b>مشتری:</b> ${esc(det.customer_id)} · <b>تاریخ:</b> ${dtFa(det.created_at)}</div>`;
  if(det.messages&&det.messages.length){
    h+=`<h3 style="color:#fff;margin:12px 0 6px">متن مکالمه</h3>`;
    h+=det.messages.map(m=>`<div class="note-row"><b>${esc(m.role||'')}</b>: ${esc(m.content||'')}</div>`).join('');
  } else { h+=empty('پیامی ثبت نشده است.',''); }
  if(det.requirements) h+=`<div class="note-row"><b>نیازها:</b> <span class="mono">${esc(JSON.stringify(det.requirements))}</span></div>`;
  $('cvdBody').innerHTML=h;
}
LOADERS['conversation-detail']=loadConversationDetail;

// ---------- Demands ----------
async function loadDemands(){
  const {d}=await api('/api/superadmin/sections/demands');
  const items=d.items||[];
  if(!items.length){ $('demBody').innerHTML=empty('تقاضایی یافت نشد.',''); return; }
  $('demBody').innerHTML = `<table><thead><tr><th>مشتری</th><th>مکالمه</th><th>نوع ملک</th><th>معامله</th><th>فایل</th><th>تاریخ</th></tr></thead><tbody>`+
    items.map(o=>{const r=o.requirements||{};return `<tr><td>${esc(o.customer_id)}</td><td>${esc(o.conversation_id)}</td><td>${esc(r.property_type||'—')}</td><td>${esc(r.transaction||'—')}</td><td>${o.has_matching_files?'<span class="badge b-s">دارد</span>':'<span class="badge b-f">ندارد</span>'}</td><td>${dtFa(o.updated_at)}</td></tr>`;}).join('')+`</tbody></table>`;
}
LOADERS.demands=loadDemands;

// ---------- Visits ----------
async function loadVisits(){
  const {d}=await api('/api/superadmin/sections/visits');
  const items=d.items||[];
  if(!items.length){ $('visBody').innerHTML=empty('بازدیدی یافت نشد.',''); return; }
  $('visBody').innerHTML = `<table><thead><tr><th>مشتری</th><th>شناسه بازدید</th><th>وضعیت</th><th>تاریخ</th></tr></thead><tbody>`+
    items.map(v=>`<tr><td>${esc(v.customer_id)}</td><td>${esc(v.visit_id)}</td><td>${esc(v.request_status||v.status||'—')}</td><td>${dtFa(v.created_at)}</td></tr>`).join('')+`</tbody></table>`;
}
LOADERS.visits=loadVisits;

// ---------- Properties ----------
async function loadProperties(){
  $('propBody').innerHTML = empty('تحلیل فایل‌های ملکی نیاز به دادهٔ فایل دارد.','دادهٔ ملک از منبع موجود خوانده می‌شود؛ در نسخهٔ بعدی تکمیل می‌شود.');
}
LOADERS.properties=loadProperties;

// ---------- Tasks ----------
async function loadTasks(){
  $('tasksBody').innerHTML = empty('پیگیری‌ها در یادداشت‌های مشاوران ثبت می‌شود.','فهرست کامل در پنل مشاور نمایش داده می‌شود.');
}
LOADERS.tasks=loadTasks;

// ---------- Managers (existing) ----------
async function loadManagers(){
  const {r,d}=await api('/api/superadmin/manager-accounts');
  if(!r.ok){ $('listManagers').innerHTML=empty('فهرست در دسترس نیست',''); return; }
  const items=d.items||[];
  $('listManagers').innerHTML=items.length?items.map(u=>`
    <div class="note-row"><b>${esc(u.username)}</b> ${esc(u.first_name)} ${esc(u.last_name)} ${boolBadge(u.enabled)}
     <span class="badge">${esc(((u.bale_link||{}).status)||'pending')}</span>
     <div class="row"><button class="btn small ghost" onclick="setAccountStatus('${esc(u.id)}',${!u.enabled})">${u.enabled?'غیرفعال‌کردن':'فعال‌کردن'}</button>
     <button class="btn small ghost" onclick="mgrBaleLink('${esc(u.id)}')">لینک اتصال بله</button>
     <button class="btn small ghost" onclick="mgrBaleRevoke('${esc(u.id)}')">لغو اتصال بله</button>
     <button class="btn small ghost" onclick="resetPwd('${esc(u.id)}')">بازنشانی رمز</button></div></div>`).join('')
    : empty('حساب مدیری یافت نشد.','');
}
LOADERS.managers=loadManagers;
window.mgrBaleLink=async id=>{const{r,d}=await api('/api/superadmin/manager-accounts/'+encodeURIComponent(id)+'/bale-link/regenerate',{method:'POST',body:'{}'});if(r.ok&&d.bale_invite_link){try{await navigator.clipboard.writeText(d.bale_invite_link);}catch(e){} prompt('لینک اتصال بله مدیر (کپی کنید):',d.bale_invite_link);}else toast('خطا در تولید لینک اتصال.'); loadManagers();};
window.mgrBaleRevoke=async id=>{if(!confirm('اتصال بلهٔ این مدیر لغو شود؟'))return; const{r}=await api('/api/superadmin/manager-accounts/'+encodeURIComponent(id)+'/bale-link/revoke',{method:'POST',body:'{}'}); toast(r.ok?'اتصال لغو شد.':'خطا'); loadManagers();};
window.createManager=async()=>{ const body={username:$('mgrUsername').value.trim(),first_name:$('mgrFirst').value.trim(),last_name:$('mgrLast').value.trim()}; const {r,d}=await api('/api/superadmin/manager-accounts',{method:'POST',body:JSON.stringify(body)}); if(r.ok&&d.initial_password){try{await navigator.clipboard.writeText(d.initial_username+' / '+d.initial_password);}catch(e){} prompt('نام کاربری و رمز اولیهٔ مدیر (کپی کنید):',d.initial_username+' / '+d.initial_password);} if(r.ok&&d.bale_invite_link){try{await navigator.clipboard.writeText(d.bale_invite_link);}catch(e){} prompt('لینک اتصال بله مدیر (کپی کنید):',d.bale_invite_link);} $('mgrMsg').textContent=r.ok?'حساب مدیر ساخته شد.':(d.detail||'خطا در ایجاد حساب'); if(r.ok){ $('mgrUsername').value=$('mgrFirst').value=$('mgrLast').value=''; loadManagers(); } };
window.setAccountStatus=async(id,enabled)=>{ const{r,d}=await api('/api/superadmin/accounts/'+encodeURIComponent(id)+'/status',{method:'POST',body:JSON.stringify({enabled})}); if(r.ok){ loadManagers(); loadAdvisors(); } else alert(d.detail||'خطا'); };
window.resetPwd=async id=>{ const{r,d}=await api('/api/superadmin/accounts/'+encodeURIComponent(id)+'/password-reset',{method:'POST',body:'{}'}); if(r.ok&&d.initial_password){ prompt('رمز جدید (یک‌بار نمایش):', d.initial_username+' / '+d.initial_password); } else alert(d.detail||'خطا'); };

// ---------- Advisors ----------
async function loadAdvisors(){
  const {r,d}=await api('/api/superadmin/advisor-accounts');
  if(!r.ok){ $('listAdvisors').innerHTML=empty('فهرست در دسترس نیست',''); return; }
  const items=d.items||[], kc=d.accounts||[];
  $('listAdvisors').innerHTML=items.length?items.map(a=>`<div class="note-row"><b>${esc(a.first_name)} ${esc(a.last_name)}</b> · ${esc(a.username||'')} <span class="badge">${esc(a.status||'')}</span> <span style="color:#71717A">${esc(a.mobile||'')}</span></div>`).join('') : empty('مشاور ثبت‌شده‌ای در CRM نیست.','');
  $('listAdvisorsKc').innerHTML=kc.length?kc.map(u=>`<div class="note-row"><b>${esc(u.username)}</b> ${boolBadge(u.enabled)} <span class="badge">${esc((u.roles||[]).join('، '))}</span></div>`).join('') : empty('کاربر مشاوری در سامانه نیست.','');
}
LOADERS.advisors=loadAdvisors;

// ---------- Roles ----------
async function loadRoles(){
  const {r,d}=await api('/api/superadmin/roles');
  if(!r.ok){ $('listRoles').innerHTML=empty('بارگذاری نشد',''); return; }
  $('listRoles').innerHTML=Object.entries(d.roles||{}).map(([k,v])=>`<div class="note-row"><b>${esc(v.label)}</b> <span class="mono" style="color:#71717A">${esc(k)}</span><div style="font-size:12px;color:#A1A1AA;margin-top:4px">${esc((v.permissions||[]).join('، '))}</div></div>`).join('');
}
LOADERS.roles=loadRoles;
window.assignRole=async()=>{ const {r,d}=await api('/api/superadmin/accounts/'+encodeURIComponent($('roleUserId').value.trim())+'/roles',{method:'POST',body:JSON.stringify({roles:[$('roleSelect').value]})}); $('roleMsg').textContent=r.ok?'نقش ثبت شد.':(d.detail||'خطا'); };

// ---------- Campaigns ----------
async function loadCampaigns(){
  const {d}=await api('/api/superadmin/sections/campaigns');
  const items=d.items||d.campaigns||[];
  if(!items.length){ $('campBody').innerHTML=empty('کمپینی ثبت نشده است.',''); return; }
  $('campBody').innerHTML = `<table><thead><tr><th>عنوان</th><th>اسلاگ</th><th>کد</th><th>تاریخ</th></tr></thead><tbody>`+
    items.map(c=>`<tr><td>${esc(c.title||c.slug)}</td><td>${esc(c.slug)}</td><td>${esc(c.code||'—')}</td><td>${dtFa(c.created_at)}</td></tr>`).join('')+`</tbody></table>`;
}
LOADERS.campaigns=loadCampaigns;

// ---------- Sources / Channels (honest empty) ----------
async function loadSources(){ $('sourcesBody').innerHTML=empty('دادهٔ منبع ورودی در CRM موجود نیست.','منبع ورودی بدون اطلاعات معتبر حدس زده نمی‌شود.'); }
LOADERS.sources=loadSources;
async function loadChannels(){ $('channelsBody').innerHTML=empty('دادهٔ کانال جذب در CRM موجود نیست.',''); }
LOADERS.channels=loadChannels;

// ---------- AI sections (honest empty) ----------
async function loadAiPerformance(){ $('aiPerfBody').innerHTML=empty('شاخص‌های عملکرد AI در این نسخه موجود نیست.',''); }
LOADERS['ai-performance']=loadAiPerformance;
async function loadAiQuality(){ $('aiQualBody').innerHTML=empty('بررسی کیفیت مکالمات از تاریخچهٔ کامل هر مکالمه انجام می‌شود.','در مرکز مکالمات قابل مشاهده است.'); }
LOADERS['ai-quality']=loadAiQuality;
async function loadAiSettings(){ $('aiSetBody').innerHTML=empty('تنظیمات AI در این نسخه از پنل مدیریت نمی‌شود.',''); }
LOADERS['ai-settings']=loadAiSettings;

// ---------- Reporter ----------
let repKinds={};
async function loadReporter(){
  const {r,d}=await api('/api/superadmin/reporter/settings');
  if(!r.ok){ $('reporterState').innerHTML=empty('بارگذاری نشد',''); return; }
  const s=d.reporter||{}; repKinds=s.kinds||{};
  const {d:rs}=await api('/api/superadmin/reporter/status');
  const rp=(rs&&rs.reporter)||{};
  const rc=(rs&&rs.confirmed_recipients)||{};
  $('reporterState').innerHTML=`<div class="note-row">توکن بات گزارشگر اختصاصی: ${boolBadge(s.token_configured,'تنظیم شده','تنظیم نشده')} <span class="badge">${esc(rp.username||'')}</span> ${rp.configured?`<span class="badge">${esc(rp.connection_status||'')}</span>`:''}</div>
    <div class="note-row">گیرندگان تأییدشده: مدیر ${fa(rc.manager||0)} · مشاور ${fa(rc.advisor||0)} · در صف ${fa((rs&&rs.pending)||0)} · ناموفق ${fa((rs&&rs.failed)||0)}</div>`;
  $('repDailyTime').value=s.daily_time||'08:00';
  $('repKinds').innerHTML=Object.entries(repKinds).map(([k,v])=>`<label style="display:block;margin:6px 0"><input type="checkbox" data-kind="${esc(k)}" ${v?'checked':''}> ${esc((s.kind_labels||{})[k]||k)}</label>`).join('');
}
LOADERS.reporter=loadReporter;
window.saveReporter=async()=>{ const kinds={}; document.querySelectorAll('[data-kind]').forEach(c=>kinds[c.dataset.kind]=c.checked); const {r,d}=await api('/api/superadmin/reporter/settings',{method:'POST',body:JSON.stringify({kinds,daily_time:$('repDailyTime').value})}); $('repMsg').textContent=r.ok?'تنظیمات گزارشگر ذخیره شد.':(d.detail||'خطا'); if(r.ok) loadReporter(); };
window.flushReporter=async()=>{ const {r,d}=await api('/api/superadmin/reporter/flush',{method:'POST',body:'{}'}); $('repMsg').textContent=r.ok?('ارسال شد: '+fa(d.sent||0)+' · ناموفق: '+fa(d.failed||0)):(d.detail||'خطا'); };

// ---------- Notifications ----------
async function loadNotifications(){ $('notifBody').innerHTML=empty('اعلان‌های مدیریتی در این نسخه موجود نیست.',''); }
LOADERS.notifications=loadNotifications;

// ---------- Modules ----------
async function loadModules(){
  const {r,d}=await api('/api/superadmin/modules');
  if(!r.ok){ $('listModules').innerHTML=empty('بارگذاری نشد',''); return; }
  $('listModules').innerHTML=Object.entries(d.modules||{}).map(([k,v])=>`<div class="note-row">${esc(v.label)} — ${boolBadge(v.enabled)} <button class="btn small ghost" onclick="toggleModule('${esc(k)}',${!v.enabled})" style="margin-right:8px">${v.enabled?'غیرفعال‌کردن':'فعال‌کردن'}</button></div>`).join('');
}
LOADERS.modules=loadModules;
window.toggleModule=async(m,enabled)=>{ const {r}=await api('/api/superadmin/modules/'+encodeURIComponent(m),{method:'POST',body:JSON.stringify({enabled})}); if(r.ok) loadModules(); else alert('خطا در تغییر ماژول'); };

// ---------- Settings ----------
async function loadSettings(){
  const {r,d}=await api('/api/superadmin/settings');
  if(!r.ok){ $('setHealth').innerHTML=empty('بارگذاری نشد',''); return; }
  const crm=d.crm||{};
  $('setSystemName').value=crm.system_name||''; $('setSupportNote').value=crm.support_note||''; $('setMaintenance').value=crm.maintenance_message||'';
  $('setHealth').innerHTML=Object.entries(d.health||{}).map(([k,v])=>`<div class="note-row">${esc(k)} — ${boolBadge(v,'تنظیم شده','تنظیم نشده')}</div>`).join('');
}
LOADERS.settings=loadSettings;
window.saveCrmSettings=async()=>{ const body={system_name:$('setSystemName').value,support_note:$('setSupportNote').value,maintenance_message:$('setMaintenance').value}; const {r,d}=await api('/api/superadmin/settings',{method:'POST',body:JSON.stringify(body)}); $('setMsg').textContent=r.ok?'ذخیره شد.':(d.detail||'خطا'); };

// ---------- Sessions ----------
async function loadSessions(){
  const {r,d}=await api('/api/superadmin/sessions');
  if(!r.ok){ $('listSessions').innerHTML=empty('بارگذاری نشد',''); return; }
  const items=d.items||[];
  $('listSessions').innerHTML=items.length?items.map(s=>`<div class="note-row">${esc(s.panel)} · <b>${esc(s.username||'—')}</b> <span class="badge">${esc(s.role)}</span> <span style="color:#71717A">ایجاد ${dtFa(s.created_at)} · آخرین فعالیت ${dtFa(s.last_seen_at)} · انقضا ${dtFa(s.expires_at)}</span> <button class="btn small ghost" onclick="revokeSession('${esc(s.session_hash)}')" style="margin-right:8px">لغو نشست</button></div>`).join('') : empty('نشست فعالی نیست.','');
}
LOADERS.sessions=loadSessions;
window.revokeSession=async h=>{ const {r}=await api('/api/superadmin/sessions/'+encodeURIComponent(h)+'/revoke',{method:'POST',body:'{}'}); if(r.ok) loadSessions(); else alert('خطا در لغو نشست'); };

// ---------- Services ----------
async function loadServices(){
  const {r,d}=await api('/api/superadmin/services');
  if(!r.ok){ $('listServices').innerHTML=empty('بررسی انجام نشد',''); return; }
  $('listServices').innerHTML=Object.entries(d.checks||{}).map(([k,v])=>`<div class="note-row">${esc(k)} — ${boolBadge(v,'متصل/تنظیم شده','قطع/تنظیم نشده')}</div>`).join('')+`<div class="note">آخرین بررسی: ${dtFa(d.generated_at)}</div>`;
}
LOADERS.services=loadServices;

// ---------- Audit ----------
async function loadAudit(){
  const {r,d}=await api('/api/superadmin/audit');
  if(!r.ok){ $('listAudit').innerHTML=empty('بارگذاری نشد',''); return; }
  const items=d.items||[];
  $('listAudit').innerHTML=items.length?items.map(e=>`<div class="note-row">${dtFa(e.occurred_at)} · <span class="badge">${esc(e.event)}</span> ${esc(e.panel||'')} · ${esc(e.username||'—')} <span style="color:#71717A">${esc(e.outcome||'')}</span></div>`).join('') : empty('رویدادی ثبت نشده است.','');
}
LOADERS.audit=loadAudit;

// ---------- Errors ----------
async function loadErrors(){
  const {r,d}=await api('/api/superadmin/errors');
  if(!r.ok){ $('listQueue').innerHTML=empty('بارگذاری نشد',''); return; }
  const q=d.queue||[];
  $('listQueue').innerHTML=q.length?q.map(n=>`<div class="note-row"><span class="badge">${esc(n.kind)}</span> ${esc(n.panel||'')} <span class="badge ${n.status==='failed'?'b-f':''}">${esc(n.status)}</span> تلاش: ${fa(n.attempts)} <span style="color:#71717A">${dtFa(n.created_at)}</span>${n.last_error?`<div style="font-size:12px;color:#F87171">${esc(n.last_error)}</div>`:''}</div>`).join('') : empty('صف معوق یا ناموفقی نیست.','');
  const a=d.audit||[];
  $('listErrors').innerHTML=a.length?a.slice(0,30).map(e=>`<div class="note-row">${dtFa(e.occurred_at)} · ${esc(e.username||'—')} · ${esc(e.outcome||'')}</div>`).join('') : empty('خطای ورودی ثبت نشده است.','');
}
LOADERS.errors=loadErrors;

// ---------- Stats ----------
async function loadStats(){
  const {r,d}=await api('/api/superadmin/stats');
  if(!r.ok){ $('listStats').innerHTML=empty('بارگذاری نشد',''); return; }
  const rep=d.report||{};
  let h=`<div class="note-row">منبع آمار: ${esc(rep.source||'—')}</div>`;
  if(rep.totals) h+=Object.entries(rep.totals).map(([k,v])=>`<div class="note-row">${esc(k)}: <b>${fa(v)}</b></div>`).join('');
  h+=Object.entries(d.sessions_by_panel||{}).map(([k,v])=>`<div class="note-row">نشست (${esc(k)}): <b>${fa(v)}</b></div>`).join('');
  h+=Object.entries(d.audit_by_event||{}).map(([k,v])=>`<div class="note-row">رویداد ${esc(k)}: <b>${fa(v)}</b></div>`).join('');
  $('listStats').innerHTML=h;
}
LOADERS.stats=loadStats;

buildNav();
go('dashboard');
$('menuBtn').onclick=()=>$('sidebar').classList.toggle('open');
$('logoutBtn').onclick=async()=>{ await api('/api/auth/logout',{method:'POST',body:'{}'}); location.href='/login'; };