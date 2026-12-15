const $=id=>document.getElementById(id);
const csrf=(document.cookie.split('; ').find(c=>c.startsWith('aiccrm_manager_csrf='))||'').split('=')[1]||'';
const H={'Content-Type':'application/json','X-CSRF-Token':decodeURIComponent(csrf)};
const fa=n=>Number(n||0).toLocaleString('fa-IR');
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function toast(m){const t=$('toast');t.textContent=m;t.classList.add('show');setTimeout(()=>t.classList.remove('show'),3400)}
async function api(path,opts={}){const r=await fetch(path,{headers:H,...opts});const d=await r.json().catch(()=>({}));return{r,d}}
const empty=(t,s='هنوز داده‌ای ثبت نشده است. این بخش پس از اتصال سرویس مربوطه در مرحلهٔ هشتم دادهٔ واقعی نشان می‌دهد.')=>`<div class="empty"><div style="font-size:30px">∅</div><div>${esc(t)}</div><div style="font-size:12px">${esc(s)}</div></div>`;
const badge=s=>`<span class="badge ${s==='sent'||s==='active'?'b-s':s==='failed'||s==='disabled'?'b-f':'b-p'}">${esc(s)}</span>`;
const PAGES=[['overview','نمای کلی','▦'],['conversations','مرکز مکالمات','✉'],['customers','مشتریان و CRM','☰'],['demands','تقاضاهای ملکی','⌂'],['visits','درخواست‌های بازدید','🗓'],['advisors','مدیریت مشاوران','👥'],['tasks','پیگیری‌ها و وظایف','✓'],['ads','آگهی‌ها و اشتراک‌گذاری','📣'],['campaigns','کمپین‌ها و لینک‌ساز','🔗'],['reports','تحلیل و گزارش‌ها','📊'],['ai','مدیریت هوش مصنوعی','✦'],['settings','تنظیمات','⚙']];
$('nav').innerHTML=PAGES.map(([k,l,i])=>`<button data-page="${k}"><span>${i}</span>${l}</button>`).join('');
function go(k){document.querySelectorAll('.nav button').forEach(b=>b.classList.toggle('active',b.dataset.page===k));
 document.querySelectorAll('.page').forEach(p=>p.classList.toggle('active',p.id==='page-'+k));
 $('sidebar').classList.remove('open'); const pg=PAGES.find(p=>p[0]===k); $('title').textContent=pg?pg[1]:''; location.hash=k;
 if(LOADERS[k])LOADERS[k]();}
$('nav').addEventListener('click',e=>{const b=e.target.closest('[data-page]');if(b)go(b.dataset.page)});
$('menuBtn').onclick=()=>$('sidebar').classList.toggle('open');
const LOADERS={};
/* ---------- overview ---------- */
async function loadOverview(){
 const {d}=await api('/api/manager/overview');
 if(!d.ok){$('ovStats').innerHTML=empty('دادهٔ نمای کلی در دسترس نیست.');return}
 $('ovStats').innerHTML=[['مشتریان',d.customers],['تقاضای فعال',d.demands],['بازدید امروز',d.visits_today],['مکالمهٔ باز',d.open_conversations],['وظیفهٔ سررسید',d.due_tasks],['مشاور فعال',d.active_advisors]]
  .map(([l,v])=>`<div class="stat"><span>${l}</span><b>${fa(v)}</b></div>`).join('');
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
$('logoutBtn').onclick=async()=>{const{r}=await api('/api/auth/logout',{method:'POST'});if(r.ok)location.href='/login';};
go(location.hash.slice(1)||'overview');
