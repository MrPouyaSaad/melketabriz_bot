const $=id=>document.getElementById(id);
const csrf=(document.cookie.split('; ').find(c=>c.startsWith('aiccrm_manager_csrf='))||'').split('=')[1]||'';
const H={'Content-Type':'application/json','X-CSRF-Token':decodeURIComponent(csrf)};
const fa=n=>Number(n||0).toLocaleString('fa-IR');
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function toast(m){const t=$('toast');t.textContent=m;t.classList.add('show');setTimeout(()=>t.classList.remove('show'),3400)}
async function api(path,opts={}){const r=await fetch(path,{headers:H,...opts});const d=await r.json().catch(()=>({}));return{r,d}}
const empty=(t,s='هنوز داده‌ای ثبت نشده است. این بخش پس از اتصال سرویس مربوطه در مرحلهٔ هشتم دادهٔ واقعی نشان می‌دهد.')=>`<div class="empty"><iconify-icon icon="lucide:inbox"></iconify-icon><div>${esc(t)}</div><div style="font-size:12px">${esc(s)}</div></div>`;
const badge=s=>`<span class="badge ${s==='sent'||s==='active'?'b-s':s==='failed'||s==='disabled'?'b-f':'b-p'}">${esc(s)}</span>`;
const PAGES=[['overview','نمای کلی','lucide:layout-grid','اصلی'],['conversations','مرکز مکالمات','lucide:messages-square','اصلی'],['customers','مشتریان و CRM','lucide:users','اصلی'],['demands','تقاضاهای ملکی','lucide:clipboard-list','عملیات'],['visits','درخواست‌های بازدید','lucide:calendar-range','عملیات'],['advisors','مدیریت مشاوران','lucide:user-check','عملیات'],['tasks','پیگیری‌ها و وظایف','lucide:check-square','عملیات'],['ads','آگهی‌ها و اشتراک‌گذاری','lucide:building-2','بازاریابی و ابزار'],['campaigns','کمپین‌ها و لینک‌ساز','lucide:megaphone','بازاریابی و ابزار'],['reports','تحلیل و گزارش‌ها','lucide:pie-chart','بازاریابی و ابزار'],['ai','مدیریت هوش مصنوعی','lucide:cpu','بازاریابی و ابزار'],['settings','تنظیمات','lucide:settings','بازاریابی و ابزار']];
(function renderNav(){let html='',last='';
 for(const[k,l,i,g]of PAGES){if(g!==last){if(last)html+='</div>';html+=`<div class="nav-group"><div class="nav-group-title">${g}</div>`;last=g;}
  html+=`<button data-page="${k}"><iconify-icon icon="${i}"></iconify-icon>${l}</button>`;}
 html+='</div>';$('nav').innerHTML=html;})();
function go(k){document.querySelectorAll('.nav button').forEach(b=>b.classList.toggle('active',b.dataset.page===k));
 document.querySelectorAll('.page').forEach(p=>p.classList.toggle('active',p.id==='page-'+k));
 $('sidebar').classList.remove('open'); const pg=PAGES.find(p=>p[0]===k); if($('crumbCur'))$('crumbCur').textContent=pg?pg[1]:''; const tEl=$('title'); if(tEl)tEl.textContent=pg?pg[1]:''; location.hash=k;
 $('content').scrollTop=0;
 if(LOADERS[k])LOADERS[k]();}
$('nav').addEventListener('click',e=>{const b=e.target.closest('[data-page]');if(b)go(b.dataset.page)});
$('menuBtn').onclick=()=>$('sidebar').classList.toggle('open');
const LOADERS={};
/* ---------- overview ---------- */
async function loadOverview(){
 const {d}=await api('/api/manager/overview');
 if(!d.ok){$('ovStats').innerHTML=empty('دادهٔ نمای کلی در دسترس نیست.');return}
 $('ovStats').innerHTML=[['کل مشتریان',d.customers,'lucide:users-2','ic-blue'],['تقاضای فعال',d.demands,'lucide:clipboard-list','ic-emerald'],['مکالمات باز',d.open_conversations,'lucide:messages-square','ic-orange'],['بازدید امروز',d.visits_today,'lucide:calendar-clock','ic-blue'],['وظیفهٔ سررسید',d.due_tasks,'lucide:check-square','ic-orange'],['مشاور فعال',d.active_advisors,'lucide:user-check','ic-emerald']]
  .map(([l,v,ic,cls])=>`<div class="stat" onclick="go('${cls==='ic-emerald'?'advisors':'conversations'}')"><div class="stat-top"><span class="stat-ic ${cls}"><iconify-icon icon="${ic}"></iconify-icon></span></div><div class="stat-label">${l}</div><div class="stat-val">${fa(v)}</div></div>`).join('');
 const attn=[];
 if(d.open_conversations>0)attn.push(['مکالمهٔ باز','lucide:message-circle','ic-orange',d.open_conversations]);
 if(d.due_tasks>0)attn.push(['وظیفهٔ سررسید گذشته','lucide:alarm-clock','ic-orange',d.due_tasks]);
 if(d.visits_today>0)attn.push(['بازدید امروز','lucide:calendar-clock','ic-blue',d.visits_today]);
 $('ovAttention').innerHTML=attn.length?attn.map(([l,ic,cls,n])=>`<div class="attn-row"><span style="display:flex;gap:10px;align-items:center"><span class="act-ic ${cls}"><iconify-icon icon="${ic}"></iconify-icon></span>${l}</span><span class="badge b-p">${fa(n)} مورد</span></div>`).join(''):empty('موردی نیاز به توجه نیست.','با ثبت اولین فعالیت‌ها، موارد مهم اینجا دیده می‌شوند.');
 try{$('todayLabel').textContent=new Intl.DateTimeFormat('fa-IR',{weekday:'long',day:'numeric',month:'long',year:'numeric'}).format(new Date());}catch(e){}
 $('ovRecent').innerHTML=(d.recent_advisors||[]).length?`<table><thead><tr><th>مشاور</th><th>نام کاربری</th><th>وضعیت</th></tr></thead><tbody>${d.recent_advisors.map(a=>`<tr><td>${esc(a.first_name)} ${esc(a.last_name)}</td><td dir="ltr">${esc(a.username)}</td><td>${badge(a.status)}</td></tr>`).join('')}</tbody></table>`:empty('هنوز مشاوری ثبت نشده است.','پس از ایجاد اولین مشاور، خلاصهٔ فعالیت او اینجا دیده می‌شود.');
}
LOADERS.overview=loadOverview;
/* ---------- generic empty sections (backend arrives in phase 8) ---------- */
for(const k of ['conversations','customers','demands','visits','tasks','ads','campaigns','reports','ai']){
 LOADERS[k]=async()=>{const el=$('list-'+k); if(el&&el.dataset.done)return; if(el)el.dataset.done='1';
  const {r,d}=await api('/api/manager/sections/'+k);
  el.innerHTML=d.ok?empty(d.empty_text||'موردی ثبت نشده است.'):empty('این بخش هنوز به سرویس متصل نیست.','اتصال داده در مرحلهٔ هشتم انجام می‌شود.');};
}
/* ---------- settings ---------- */
LOADERS.settings=async()=>{const {d}=await api('/api/manager/settings');
 $('setBody').innerHTML=d.ok?`<table><tbody>${Object.entries(d.settings).map(([k,v])=>`<tr><td>${esc(k)}</td><td>${esc(v)}</td></tr>`).join('')}</tbody></table>`+`<div class="note" style="color:var(--muted);font-size:12px;margin-top:10px">تغییر این تنظیمات از پنل انجام نمی‌شود؛ فقط مدیر سیستم سرور آن‌ها را تنظیم می‌کند.</div>`
 :empty('تنظیمات در دسترس نیست.');};
/* ---------- advisors (phase 5, unchanged endpoints) ---------- */
const AFIELDS=[['first_name','نام'],['last_name','نام خانوادگی'],['mobile','شماره موبایل (09…)'],['bale_user_id','شناسه تأییدشده کاربر در بله'],['username','نام کاربری (خالی = تولید خودکار)']];
$('advFields').innerHTML=AFIELDS.map(([k,l])=>`<label>${l}</label><input name="${k}" ${k==='username'?'dir="ltr"':''}>`).join('');
async function loadAdvisors(){const {d}=await api('/api/manager/advisors?q='+encodeURIComponent($('aq').value));
 const items=d.items||[];
 $('advBody').innerHTML=items.length?`<table><thead><tr><th>مشاور</th><th>موبایل</th><th>نام کاربری</th><th>وضعیت حساب</th><th>وضعیت ارسال دعوت‌نامه</th><th>عملیات</th></tr></thead><tbody>${items.map(a=>`<tr>
 <td>${esc(a.first_name)} ${esc(a.last_name)}</td><td dir="ltr">${esc(a.mobile)}</td><td dir="ltr">${esc(a.username)}</td><td>${badge(a.status)}</td><td>${badge(a.invite_delivery_status)}</td>
 <td><div class="row">
 <button class="btn small" onclick="advAct(${a.id},'status',{enabled:${a.status==='disabled'?'true':'false'}})">${a.status==='disabled'?'فعال‌سازی':'غیرفعال‌سازی'}</button>
 <button class="btn small" onclick="advAct(${a.id},'resend-invite',{})">ارسال مجدد دعوت‌نامه</button>
 <button class="btn small" onclick="advAct(${a.id},'password-reset',{})">بازیابی رمز عبور</button>
 <button class="btn small" onclick="advAct(${a.id},'revoke-sessions',{})">لغو نشست‌ها</button>
 <button class="btn small" onclick="advEdit(${a.id},'${esc(a.first_name)}','${esc(a.last_name)}','${esc(a.mobile)}','${esc(a.bale_user_id)}')">ویرایش</button>
 </div></td></tr>`).join('')}</tbody></table>`:empty('مشاوری ثبت نشده است.','با فرم بالا اولین مشاور را ایجاد کنید.');}
LOADERS.advisors=loadAdvisors;
window.advAct=async(id,path,body)=>{const{r}=await api(`/api/manager/advisors/${id}/${path}`,{method:'POST',body:JSON.stringify(body)});toast(r.ok?'انجام شد.':'خطا: '+r.status);loadAdvisors();};
window.advEdit=async(id,fn,ln,mob,bale)=>{const f=prompt('نام',fn),l=prompt('نام خانوادگی',ln),m=prompt('موبایل',mob),b=prompt('شناسه بله',bale);if(!f||!l||!m||!b)return;
 const{r}=await api(`/api/manager/advisors/${id}`,{method:'PUT',body:JSON.stringify({first_name:f,last_name:l,mobile:m,bale_user_id:b})});toast(r.ok?'ویرایش ذخیره شد.':'خطا: '+r.status);loadAdvisors();};
$('advCreate').onsubmit=async e=>{e.preventDefault();const data=Object.fromEntries(new FormData(e.target));
 const{r,d}=await api('/api/manager/advisors',{method:'POST',body:JSON.stringify(data)});
 toast(r.ok?('حساب ایجاد شد. ارسال دعوت‌نامه: '+(d.invite_sent?'موفق':'ناموفق')):('خطا: '+(d.detail||r.status)));loadAdvisors();};
$('aq').oninput=loadAdvisors;
if($('globalSearch'))$('globalSearch').addEventListener('input',e=>{const v=e.target.value.trim(); if(location.hash.slice(1)==='advisors'){$('aq').value=v;loadAdvisors();} else if(v){const t=$('aq'); if(t){t.value=v;go('advisors');}}});
$('logoutBtn').onclick=async()=>{const{r}=await api('/api/auth/logout',{method:'POST'});if(r.ok)location.href='/login';};
go(location.hash.slice(1)||'overview');
