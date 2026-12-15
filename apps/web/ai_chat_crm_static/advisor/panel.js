const $=id=>document.getElementById(id);
const csrf=(document.cookie.split('; ').find(c=>c.startsWith('aiccrm_advisor_csrf='))||'').split('=')[1]||'';
const H={'Content-Type':'application/json','X-CSRF-Token':decodeURIComponent(csrf)};
const fa=n=>Number(n||0).toLocaleString('fa-IR');
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function toast(m){const t=$('toast');t.textContent=m;t.classList.add('show');setTimeout(()=>t.classList.remove('show'),3400)}
async function api(path,opts={}){const r=await fetch(path,{headers:H,...opts});const d=await r.json().catch(()=>({}));return{r,d}}
const empty=(t,s='هنوز داده‌ای ثبت نشده است. این بخش پس از اتصال سرویس مربوطه در مرحلهٔ هشتم فقط مشتریان اختصاص‌یافته به شما را نشان می‌دهد.')=>`<div class="empty"><iconify-icon icon="lucide:inbox"></iconify-icon><div>${esc(t)}</div><div style="font-size:12px">${esc(s)}</div></div>`;
const KIND_FA={note:'یادداشت',call_result:'نتیجه تماس',visit_result:'نتیجه بازدید',followup:'پیگیری'};
const dtFa=ts=>{if(!ts)return'—';try{return new Intl.DateTimeFormat('fa-IR',{dateStyle:'medium',timeStyle:'short'}).format(new Date(ts*1000))}catch(e){return'—'}};
const PAGES=[
 ['dashboard','داشبورد','lucide:layout-grid','اصلی',true],
 ['customers','مشتریان من','lucide:users','اصلی',true],
 ['conversations','مکالمات AI','lucide:messages-square','اصلی',false],
 ['demands','تقاضاها','lucide:clipboard-list','عملیات',false],
 ['visits','بازدیدها','lucide:calendar-range','عملیات',true],
 ['tasks','وظایف و پیگیری','lucide:check-square','عملیات',true],
 ['ads','آگهی‌ها','lucide:building-2','ابزار',false],
 ['report','گزارش من','lucide:pie-chart','ابزار',false],
 ['profile','پروفایل','lucide:circle-user-round','ابزار',true],
];
(function renderNav(){
 let html='',last='';
 for(const[k,l,i,g]of PAGES){if(g!==last){if(last&&innerWidth>860)html+='</div>';if(innerWidth>860)html+=`<div class="nav-group"><div class="nav-group-title">${g}</div>`;last=g;}
  if(innerWidth>860)html+=`<button data-page="${k}"><iconify-icon icon="${i}"></iconify-icon>${l}</button>`;}
 if(innerWidth>860){html+='</div>';$('nav').innerHTML=html;}
 $('bottomNav').innerHTML=PAGES.filter(p=>p[4]).map(([k,l,i])=>`<button data-page="${k}"><iconify-icon icon="${i}"></iconify-icon>${l}</button>`).join('');
})();
const LOADERS={};
function go(k){
 document.querySelectorAll('[data-page]').forEach(b=>b.classList.toggle('active',b.dataset.page===k));
 document.querySelectorAll('.page').forEach(p=>p.classList.toggle('active',p.id==='page-'+k));
 const pg=PAGES.find(p=>p[0]===k); if($('crumbCur'))$('crumbCur').textContent=pg?pg[1]:'';
 location.hash=k; $('content').scrollTop=0;
 if(LOADERS[k])LOADERS[k]();
}
window.go=go;
document.addEventListener('click',e=>{const b=e.target.closest('[data-page]');if(b)go(b.dataset.page)});
try{$('todayLabel').textContent=new Intl.DateTimeFormat('fa-IR',{weekday:'long',day:'numeric',month:'long',year:'numeric'}).format(new Date());}catch(e){}
/* ---------- dashboard ---------- */
function noteRow(n){return `<div class="note-row"><div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><span class="badge b-s">${esc(KIND_FA[n.kind]||n.kind)}</span><span style="font-size:12px;color:#71717A">${dtFa(n.created_at)}</span>${n.customer_ref?`<span class="badge" dir="ltr">${esc(n.customer_ref)}</span>`:''}</div><div style="margin-top:6px;white-space:pre-wrap">${esc(n.body||'—')}</div>${n.next_followup_at?`<div style="font-size:12px;color:#FB923C;margin-top:4px">پیگیری بعدی: ${dtFa(n.next_followup_at)}</div>`:''}</div>`}
async function loadDashboard(){
 const {d}=await api('/api/advisor/overview');
 if(!d.ok){$('ovStats').innerHTML=empty('دادهٔ داشبورد در دسترس نیست.');return}
 $('ovStats').innerHTML=[['مشتریان اختصاص‌یافته',d.assigned_customers,'lucide:users','ic-green'],['مکالمات باز مشتریان من',d.open_conversations,'lucide:messages-square','ic-blue'],['بازدیدهای پیش رو',d.upcoming_visits,'lucide:calendar-range','ic-orange'],['پیگیری‌های سررسیدشده',d.due_followups,'lucide:alarm-clock','ic-orange'],['تقاضاهای فعال مشتریان من',d.active_demands,'lucide:clipboard-list','ic-green'],['یادداشت‌های ثبت‌شده توسط من',d.my_notes,'lucide:sticky-note','ic-blue']]
  .map(([l,v,ic,cls])=>`<div class="stat"><div class="stat-ic ${cls}"><iconify-icon icon="${ic}"></iconify-icon></div><div class="stat-label">${l}</div><div class="stat-val">${fa(v)}</div></div>`).join('');
 $('ovFollowups').innerHTML=(d.upcoming||[]).length?d.upcoming.map(noteRow).join(''):empty('پیگیری پیش رویی ندارم.','با ثبت زمان پیگیری بعدی برای هر یادداشت یا نتیجه تماس، اینجا دیده می‌شود.');
 $('ovNotes').innerHTML=(d.recent_notes||[]).length?d.recent_notes.map(noteRow).join(''):empty('هنوز یادداشتی ثبت نشده است.','از بخش «وظایف و پیگیری» اولین یادداشت یا نتیجه تماس را ثبت کنید.');
}
LOADERS.dashboard=loadDashboard;
/* ---------- sections without backend yet (phase 8): own items only ---------- */
for(const k of ['customers','conversations','demands','visits','ads','report']){
 LOADERS[k]=async()=>{const el=$('list-'+k); if(!el||el.dataset.done)return; el.dataset.done='1';
  const {r,d}=await api('/api/advisor/sections/'+k);
  el.innerHTML=d.ok?empty(d.empty_text||'موردی ثبت نشده است.'):empty('این بخش هنوز به سرویس متصل نیست.','اتصال داده در مرحلهٔ هشتم انجام می‌شود و فقط موارد اختصاص‌یافته به شما نمایش داده می‌شود.');};
}
/* ---------- tasks & notes (own rows only) ---------- */
async function loadTasks(){
 const {d}=await api('/api/advisor/notes');
 const items=d.items||[];
 $('taskList').innerHTML=items.length?items.map(noteRow).join(''):empty('هنوز یادداشت یا وظیفه‌ای ثبت نشده است.','با فرم بالا اولین یادداشت، نتیجه تماس یا زمان پیگیری بعدی را ثبت کنید.');
}
LOADERS.tasks=loadTasks;
async function submitNote(form,kindOverride){
 const fd=new FormData(form);
 let nxt=0; const ndt=fd.get('next_dt');
 if(ndt){const t=Date.parse(ndt); if(!isNaN(t))nxt=Math.floor(t/1000);}
 const payload={kind:kindOverride||fd.get('kind')||'note',customer_ref:String(fd.get('customer_ref')||'').trim(),body:String(fd.get('body')||'').trim(),next_followup_at:nxt};
 const {r,d}=await api('/api/advisor/notes',{method:'POST',body:JSON.stringify(payload)});
 if(r.ok){toast('ثبت شد.');form.reset();loadTasks(); if(location.hash.slice(1)==='dashboard')loadDashboard();}
 else toast('خطا: '+(d.detail||r.status));
}
$('noteForm').onsubmit=e=>{e.preventDefault();submitNote(e.target);};
$('visitForm').onsubmit=e=>{e.preventDefault();submitNote(e.target,'visit_result');};
if($('custQ'))$('custQ').addEventListener('input',()=>{
 /* customer directory arrives in phase 8; the search box sits on that section */
});
/* ---------- profile ---------- */
LOADERS.profile=async()=>{
 const {d}=await api('/api/advisor/profile');
 if(!d.ok){$('profileBody').innerHTML=empty('پروفایل در دسترس نیست.');return}
 const p=d.profile||{};
 $('profileBody').innerHTML=`<table><tbody>
 ${[['نام کاربری',p.username,'ltr'],['نام',p.first_name],['نام خانوادگی',p.last_name],['موبایل',p.mobile,'ltr'],['وضعیت حساب',p.status]].map(([l,v,dir])=>`<tr><td style="color:#71717A;width:140px">${l}</td><td ${dir==='ltr'?'dir="ltr"':''}>${esc(v??'—')}</td></tr>`).join('')}
 </tbody></table><div style="color:#71717A;font-size:12px;margin-top:10px">تغییر اطلاعات حساب از پنل مشاور انجام نمی‌شود؛ در صورت نیاز با مدیر سامانه در تماس باشید.</div>`;
 if(p.first_name||p.last_name)$('sideName').textContent=((p.first_name||'')+' '+(p.last_name||'')).trim()||p.username||'مشاور';
};
async function logout(){const{r}=await api('/api/auth/logout',{method:'POST'});if(r.ok)location.href='/login';}
$('logoutBtn').onclick=logout; const lb=$('logoutBtnSide'); if(lb)lb.onclick=logout;
go(PAGES.some(p=>p[0]===location.hash.slice(1))?location.hash.slice(1):'dashboard');
if('serviceWorker' in navigator)navigator.serviceWorker.register('/sw.js').catch(()=>{});
