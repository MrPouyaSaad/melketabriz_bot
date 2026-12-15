/* Super-admin panel — Phase 10. Twelve sections on one page shell.
   Same visual language as Manager panel (panel.css). No secret is ever
   rendered: the API only returns configured/not-configured booleans. */
const $=id=>document.getElementById(id);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fa=n=>Number(n).toLocaleString('fa-IR');
const faNum=s=>String(s??'').replace(/[0-9]/g,d=>'۰۱۲۳۴۵۶۷۸۹'[d]);
function dtFa(ts){ if(!ts) return '—'; try{ return new Date(ts*1000).toLocaleString('fa-IR'); }catch(e){ return '—'; } }
function csrf(){ const m=document.cookie.match(/(?:^|;\s*)aiccrm_superadmin_csrf=([^;]+)/); return m?decodeURIComponent(m[1]):''; }
async function api(path,opts={}){
  const o={headers:{'Content-Type':'application/json'} ,...opts};
  if((opts.method||'GET')!=='GET') o.headers['X-CSRF-Token']=csrf();
  const r=await fetch(path,o);
  let d={}; try{ d=await r.json(); }catch(e){}
  if(r.status===401){ location.href='/login'; throw new Error('نشست منقضی شده است.'); }
  return {r,d};
}
function empty(title,hint){ return `<div class="empty"><div style="font-weight:700;color:#fff;margin-bottom:4px">${esc(title)}</div>${hint?`<div>${esc(hint)}</div>`:''}</div>`; }
function boolBadge(v,yes='فعال',no='غیرفعال'){ return `<span class="badge ${v?'on':'off'}">${v?yes:no}</span>`; }

const PAGES=[
 ['dashboard','داشبورد','lucide:layout-grid','اصلی'],
 ['managers','حساب مدیران','lucide:user-cog','حساب‌ها'],
 ['advisors','حساب مشاوران','lucide:users','حساب‌ها'],
 ['roles','نقش‌ها و دسترسی‌ها','lucide:key-round','حساب‌ها'],
 ['modules','ماژول‌ها','lucide:blocks','سامانه'],
 ['settings','تنظیمات سامانه','lucide:settings-2','سامانه'],
 ['reporter','بات گزارشگر','lucide:bell-ring','سامانه'],
 ['services','وضعیت سرویس‌ها','lucide:activity','پایش'],
 ['errors','خطاها و صف ناموفق','lucide:alert-triangle','پایش'],
 ['audit','تاریخچه فعالیت‌ها','lucide:scroll-text','پایش'],
 ['sessions','نشست‌های فعال','lucide:monitor-smartphone','امنیت'],
 ['stats','آمار کلی سیستم','lucide:bar-chart-3','امنیت'],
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

async function loadDashboard(){
  const {r,d}=await api('/api/superadmin/dashboard');
  if(!r.ok){ $('dashStats').innerHTML=empty('بارگذاری نشد','دوباره تلاش کنید.'); return; }
  const c=d.counts||{};
  const card=(v,t)=>`<div class="stat"><b>${fa(v)}</b><span>${esc(t)}</span></div>`;
  $('dashStats').innerHTML=
    card(c.active_sessions||0,'نشست فعال')+card(c.advisors_total||0,'مشاور ثبت‌شده')+
    card(c.failed_logins_total||0,'تلاش ورود ناموفق (کل)')+card(c.unauthorized_attempts_total||0,'دسترسی غیرمجاز (کل)')+
    card(c.reporter_pending||0,'اعلان معوق گزارشگر')+card(c.reporter_failed||0,'اعلان ناموفق گزارشگر');
  const h=d.health||{};
  $('dashHealth').innerHTML=Object.entries(h).map(([k,v])=>
    `<div class="note-row">${esc(k)} — ${boolBadge(v,'تنظیم شده','تنظیم نشده')}</div>`).join('');
  const m=d.modules||{};
  $('dashModules').innerHTML=Object.entries(m).map(([k,v])=>
    `<div class="note-row">${esc(k)} — ${boolBadge(v)}</div>`).join('');
}
LOADERS.dashboard=loadDashboard;

async function loadManagers(){
  const {r,d}=await api('/api/superadmin/manager-accounts');
  if(!r.ok){ $('listManagers').innerHTML=empty('فهرست در دسترس نیست','سرویس حساب پیکربندی نشده یا در دسترس نیست.'); return; }
  const items=d.items||[];
  $('listManagers').innerHTML=items.length?items.map(u=>
    `<div class="note-row"><b>${esc(u.username)}</b> ${esc(u.first_name)} ${esc(u.last_name)} ${boolBadge(u.enabled)} <span class="badge">${esc((u.roles||[]).join('، '))}</span>
     <span class="badge">${esc(((u.bale_link||{}).status)||'pending')}</span>
     <div class="row"><button class="btn small ghost" onclick="setAccountStatus('${esc(u.id)}',${!u.enabled})">${u.enabled?'غیرفعال‌کردن':'فعال‌کردن'}</button>
     <button class="btn small ghost" onclick="mgrBaleLink('${esc(u.id)}')">لینک اتصال بله</button>
     <button class="btn small ghost" onclick="mgrBaleRevoke('${esc(u.id)}')">لغو اتصال بله</button></div></div>`).join('')
    : empty('حساب مدیری یافت نشد.','');
}
LOADERS.managers=loadManagers;
window.mgrBaleLink=async id=>{const{r,d}=await api('/api/superadmin/manager-accounts/'+encodeURIComponent(id)+'/bale-link/regenerate',{method:'POST',body:'{}'});if(r.ok&&d.bale_invite_link){try{await navigator.clipboard.writeText(d.bale_invite_link);}catch(e){} prompt('لینک اتصال بله مدیر (کپی کنید):',d.bale_invite_link);}else toast('خطا در تولید لینک اتصال.'); loadManagers();};
window.mgrBaleRevoke=async id=>{if(!confirm('اتصال بلهٔ این مدیر لغو شود؟'))return; const{r}=await api('/api/superadmin/manager-accounts/'+encodeURIComponent(id)+'/bale-link/revoke',{method:'POST',body:'{}'}); toast(r.ok?'اتصال لغو شد.':'خطا'); loadManagers();};
window.createManager=async()=>{
  const body={username:$('mgrUsername').value.trim(),first_name:$('mgrFirst').value.trim(),last_name:$('mgrLast').value.trim()};
  const {r,d}=await api('/api/superadmin/manager-accounts',{method:'POST',body:JSON.stringify(body)});
  if(r.ok&&d.initial_password){try{await navigator.clipboard.writeText(d.initial_username+' / '+d.initial_password);}catch(e){} prompt('نام کاربری و رمز اولیهٔ مدیر (کپی کنید):',d.initial_username+' / '+d.initial_password);}
  if(r.ok&&d.bale_invite_link){try{await navigator.clipboard.writeText(d.bale_invite_link);}catch(e){} prompt('لینک اتصال بله مدیر (کپی کنید):',d.bale_invite_link);}
  $('mgrMsg').textContent=r.ok?'حساب مدیر ساخته شد؛ نام کاربری و رمز اولیه نمایش داده شد و لینک اتصال بله کپی شد. در اولین ورود، مدیر رمز را عوض می‌کند.':(d.detail||'خطا در ایجاد حساب');
  if(r.ok){ $('mgrUsername').value=$('mgrFirst').value=$('mgrLast').value=''; loadManagers(); }
};

async function loadAdvisors(){
  const {r,d}=await api('/api/superadmin/advisor-accounts');
  if(!r.ok){ $('listAdvisors').innerHTML=empty('فهرست در دسترس نیست',''); return; }
  const items=d.items||[], kc=d.accounts||d.keycloak||[];
  $('listAdvisors').innerHTML=items.length?items.map(a=>
    `<div class="note-row"><b>${esc(a.first_name)} ${esc(a.last_name)}</b> · ${esc(a.username||'')} <span class="badge">${esc(a.status||'')}</span> <span style="color:#71717A">${esc(a.mobile||'')}</span></div>`).join('')
    : empty('مشاور ثبت‌شده‌ای در CRM نیست.','');
  $('listAdvisorsKc').innerHTML=kc.length?kc.map(u=>
    `<div class="note-row"><b>${esc(u.username)}</b> ${boolBadge(u.enabled)} <span class="badge">${esc((u.roles||[]).join('، '))}</span></div>`).join('')
    : empty('کاربر مشاوری در سامانه نیست یا سرویس حساب در دسترس نیست.','');
}
LOADERS.advisors=loadAdvisors;

async function loadRoles(){
  const {r,d}=await api('/api/superadmin/roles');
  if(!r.ok){ $('listRoles').innerHTML=empty('بارگذاری نشد',''); return; }
  $('listRoles').innerHTML=Object.entries(d.roles||{}).map(([k,v])=>
    `<div class="note-row"><b>${esc(v.label)}</b> <span class="mono" style="color:#71717A">${esc(k)}</span>
     <div style="font-size:12px;color:#A1A1AA;margin-top:4px">${esc((v.permissions||[]).join('، '))}</div></div>`).join('');
}
LOADERS.roles=loadRoles;
window.assignRole=async()=>{
  const {r,d}=await api('/api/superadmin/accounts/'+encodeURIComponent($('roleUserId').value.trim())+'/roles',
    {method:'POST',body:JSON.stringify({roles:[$('roleSelect').value]})});
  $('roleMsg').textContent=r.ok?'نقش ثبت شد؛ نشست‌های کاربر لغو شدند.':(d.detail||'خطا');
};
window.setAccountStatus=async(id,enabled)=>{
  const {r,d}=await api('/api/superadmin/accounts/'+encodeURIComponent(id)+'/status',
    {method:'POST',body:JSON.stringify({enabled})});
  if(r.ok){ loadManagers(); loadAdvisors(); } else alert(d.detail||'خطا');
};

async function loadModules(){
  const {r,d}=await api('/api/superadmin/modules');
  if(!r.ok){ $('listModules').innerHTML=empty('بارگذاری نشد',''); return; }
  $('listModules').innerHTML=Object.entries(d.modules||{}).map(([k,v])=>
    `<div class="note-row">${esc(v.label)} — ${boolBadge(v.enabled)}
     <button class="btn small ghost" onclick="toggleModule('${esc(k)}',${!v.enabled})" style="margin-right:8px">${v.enabled?'غیرفعال‌کردن':'فعال‌کردن'}</button></div>`).join('');
}
LOADERS.modules=loadModules;
window.toggleModule=async(m,enabled)=>{
  const {r}=await api('/api/superadmin/modules/'+encodeURIComponent(m),{method:'POST',body:JSON.stringify({enabled})});
  if(r.ok) loadModules(); else alert('خطا در تغییر ماژول');
};

async function loadSettings(){
  const {r,d}=await api('/api/superadmin/settings');
  if(!r.ok){ $('setHealth').innerHTML=empty('بارگذاری نشد',''); return; }
  const crm=d.crm||{};
  $('setSystemName').value=crm.system_name||''; $('setSupportNote').value=crm.support_note||''; $('setMaintenance').value=crm.maintenance_message||'';
  $('setHealth').innerHTML=Object.entries(d.health||{}).map(([k,v])=>
    `<div class="note-row">${esc(k)} — ${boolBadge(v,'تنظیم شده','تنظیم نشده')}</div>`).join('');
}
LOADERS.settings=loadSettings;
window.saveCrmSettings=async()=>{
  const body={system_name:$('setSystemName').value,support_note:$('setSupportNote').value,maintenance_message:$('setMaintenance').value};
  const {r,d}=await api('/api/superadmin/settings',{method:'POST',body:JSON.stringify(body)});
  $('setMsg').textContent=r.ok?'ذخیره شد.':(d.detail||'خطا');
};

let repKinds={};
async function loadReporter(){
  const {r,d}=await api('/api/superadmin/reporter/settings');
  if(!r.ok){ $('reporterState').innerHTML=empty('بارگذاری نشد',''); return; }
  const s=d.reporter||{}; repKinds=s.kinds||{};
  const {d:rs}=await api('/api/superadmin/reporter/status');
  const rp=(rs&&rs.reporter)||{};
  const rc=(rs&&rs.confirmed_recipients)||{};
  $('reporterState').innerHTML=`<div class="note-row">توکن بات گزارشگر اختصاصی: ${boolBadge(s.token_configured,'تنظیم شده','تنظیم نشده')} <span class="badge">${esc(rp.username||'')}</span> ${rp.configured?`<span class="badge">${esc(rp.connection_status||'')}</span>`:''}</div>
    <div class="note-row">گیرندگان تأییدشده: مدیر ${fa(rc.manager||0)} · مشاور ${fa(rc.advisor||0)} · در صف ${fa((rs&&rs.pending)||0)} · ناموفق ${fa((rs&&rs.failed)||0)}</div>
    <div class="note-row">گیرندگان دستی سرور: ${boolBadge(s.manager_recipients_configured,'تنظیم شده','تنظیم نشده')}</div>`;
  $('repDailyTime').value=s.daily_time||'08:00';
  $('repKinds').innerHTML=Object.entries(repKinds).map(([k,v])=>
    `<label style="display:block;margin:6px 0"><input type="checkbox" data-kind="${esc(k)}" ${v?'checked':''}> ${esc((s.kind_labels||{})[k]||k)}</label>`).join('');
}
LOADERS.reporter=loadReporter;
window.saveReporter=async()=>{
  const kinds={}; document.querySelectorAll('[data-kind]').forEach(c=>kinds[c.dataset.kind]=c.checked);
  const {r,d}=await api('/api/superadmin/reporter/settings',
    {method:'POST',body:JSON.stringify({kinds,daily_time:$('repDailyTime').value})});
  $('repMsg').textContent=r.ok?'تنظیمات گزارشگر ذخیره شد.':(d.detail||'خطا');
  if(r.ok) loadReporter();
};
window.flushReporter=async()=>{
  const {r,d}=await api('/api/superadmin/reporter/flush',{method:'POST',body:'{}'});
  $('repMsg').textContent=r.ok?('ارسال شد: '+fa(d.sent||0)+' · ناموفق: '+fa(d.failed||0)+(d.no_token?' · توکن تنظیم نشده، صف معوق ماند.':'')):(d.detail||'خطا');
};

async function loadServices(){
  const {r,d}=await api('/api/superadmin/services');
  if(!r.ok){ $('listServices').innerHTML=empty('بررسی انجام نشد',''); return; }
  $('listServices').innerHTML=Object.entries(d.checks||{}).map(([k,v])=>
    `<div class="note-row">${esc(k)} — ${boolBadge(v,'متصل/تنظیم شده','قطع/تنظیم نشده')}</div>`).join('')
    +`<div class="note">آخرین بررسی: ${dtFa(d.generated_at)}</div>`;
}
LOADERS.services=loadServices;

async function loadErrors(){
  const {r,d}=await api('/api/superadmin/errors');
  if(!r.ok){ $('listQueue').innerHTML=empty('بارگذاری نشد',''); return; }
  const q=d.queue||[];
  $('listQueue').innerHTML=q.length?q.map(n=>
    `<div class="note-row"><span class="badge">${esc(n.kind)}</span> ${esc(n.panel)} <span class="badge ${n.status==='failed'?'off':''}">${esc(n.status)}</span> تلاش: ${fa(n.attempts)} <span style="color:#71717A">${dtFa(n.created_at)}</span>${n.last_error?`<div style="font-size:12px;color:#F87171">${esc(n.last_error)}</div>`:''}</div>`).join('')
    : empty('صف معوق یا ناموفقی نیست.','');
  const a=d.audit||[];
  $('listErrors').innerHTML=a.length?a.slice(0,30).map(e=>
    `<div class="note-row">${dtFa(e.occurred_at)} · ${esc(e.username||'—')} · ${esc(e.outcome||'')}</div>`).join('')
    : empty('خطای ورودی ثبت نشده است.','');
}
LOADERS.errors=loadErrors;

async function loadAudit(){
  const {r,d}=await api('/api/superadmin/audit');
  if(!r.ok){ $('listAudit').innerHTML=empty('بارگذاری نشد',''); return; }
  const items=d.items||[];
  $('listAudit').innerHTML=items.length?items.map(e=>
    `<div class="note-row">${dtFa(e.occurred_at)} · <span class="badge">${esc(e.event)}</span> ${esc(e.panel||'')} · ${esc(e.username||'—')} <span style="color:#71717A">${esc(e.outcome||'')}</span></div>`).join('')
    : empty('رویدادی ثبت نشده است.','');
}
LOADERS.audit=loadAudit;

async function loadSessions(){
  const {r,d}=await api('/api/superadmin/sessions');
  if(!r.ok){ $('listSessions').innerHTML=empty('بارگذاری نشد',''); return; }
  const items=d.items||[];
  $('listSessions').innerHTML=items.length?items.map(s=>
    `<div class="note-row">${esc(s.panel)} · <b>${esc(s.username||'—')}</b> <span class="badge">${esc(s.role)}</span>
     <span style="color:#71717A">ایجاد ${dtFa(s.created_at)} · آخرین فعالیت ${dtFa(s.last_seen_at)} · انقضا ${dtFa(s.expires_at)}</span>
     <button class="btn small ghost" onclick="revokeSession('${esc(s.session_hash_full)}')" style="margin-right:8px">لغو نشست</button></div>`).join('')
    : empty('نشست فعالی نیست.','');
}
LOADERS.sessions=loadSessions;
window.revokeSession=async h=>{
  const {r}=await api('/api/superadmin/sessions/'+encodeURIComponent(h)+'/revoke',{method:'POST',body:'{}'});
  if(r.ok) loadSessions(); else alert('خطا در لغو نشست');
};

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
