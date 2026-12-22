/* Manager panel — mobile-first, simplified and human readable.
   Every payload comes from the manager view layer with Persian labels and
   display names; the UI never renders raw ids, property codes or workflow keys. */
const $=id=>document.getElementById(id);
const csrf=(document.cookie.split('; ').find(c=>c.startsWith('aiccrm_manager_csrf='))||'').split('=')[1]||'';
const H={'Content-Type':'application/json','X-CSRF-Token':decodeURIComponent(csrf)};
const fa=n=>Number(n||0).toLocaleString('fa-IR');
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const FA_DIGITS='۰۱۲۳۴۵۶۷۸۹',AR_DIGITS='٠١٢٣٤٥٦٧٨٩';
const toAscii=v=>String(v??'').replace(/[۰-۹٠-٩]/g,d=>{let i=FA_DIGITS.indexOf(d);if(i<0)i=AR_DIGITS.indexOf(d);return String(i)});
const norm=v=>toAscii(v).toLowerCase();
/* ---------- Jalali (Shamsi) calendar ---------- */
const J_MONTHS=['فروردین','اردیبهشت','خرداد','تیر','مرداد','شهریور','مهر','آبان','آذر','دی','بهمن','اسفند'];
const J_WEEKDAYS=['شنبه','یکشنبه','دوشنبه','سه‌شنبه','چهارشنبه','پنجشنبه','جمعه'];
const J_WEEKDAYS_SHORT=['ش','ی','د','س','چ','پ','ج'];
let _jFmt=null;
try{_jFmt=new Intl.DateTimeFormat('en-u-ca-persian',{year:'numeric',month:'numeric',day:'numeric'})}catch(e){}
const faDigits=v=>String(v).replace(/[0-9]/g,d=>FA_DIGITS[Number(d)]);
const pad2=n=>(n<10?'0':'')+n;
function g2jMath(gy,gm,gd){
 const gdm=[0,31,59,90,120,151,181,212,243,273,304,334];
 let jy=(gy<=1600)?0:979;gy-=(gy<=1600)?621:1600;
 const gy2=(gm>2)?(gy+1):gy;
 let days=(365*gy)+Math.floor((gy2+3)/4)-Math.floor((gy2+99)/100)+Math.floor((gy2+399)/400)-80+gd+gdm[gm-1];
 jy+=33*Math.floor(days/12053);days%=12053;
 jy+=4*Math.floor(days/1461);days%=1461;
 if(days>365){jy+=Math.floor((days-1)/365);days=(days-1)%365}
 const jm=(days<186)?1+Math.floor(days/31):7+Math.floor((days-186)/30);
 const jd=1+((days<186)?(days%31):((days-186)%30));
 return {jy,jm,jd};
}
function g2j(date){
 const d=date instanceof Date?date:new Date(date);
 if(_jFmt){
  try{
   const o={};_jFmt.formatToParts(d).forEach(p=>{if(p.type!=='literal')o[p.type]=Number(p.value)});
   if(o.year&&o.month&&o.day)return {jy:o.year,jm:o.month,jd:o.day};
  }catch(e){}
 }
 return g2jMath(d.getFullYear(),d.getMonth()+1,d.getDate());
}
const _nowruzCache={};
function jNowruz(jy){
 if(_nowruzCache[jy])return new Date(_nowruzCache[jy].getTime());
 const d=new Date(jy+621,2,19);
 for(let i=0;i<6;i++){const j=g2j(d);if(j.jy===jy&&j.jm===1&&j.jd===1)break;d.setDate(d.getDate()+1)}
 _nowruzCache[jy]=new Date(d.getTime());
 return d;
}
function j2g(jy,jm,jd){
 const d=jNowruz(jy);
 d.setDate(d.getDate()+((jm<=6?(jm-1)*31:(jm-7)*30+186)+(jd-1)));
 return d;
}
function jMonthDays(jy,jm){
 if(jm<=6)return 31;if(jm<=11)return 30;
 const j=g2j(j2g(jy,12,30));
 return (j.jy===jy&&j.jm===12&&j.jd===30)?30:29;
}
const faTime=(h,m)=>faDigits(pad2(h)+':'+pad2(m));
const dtFa=ts=>{if(!ts)return'—';const d=new Date(ts*1000),j=g2j(d);return faDigits(j.jd)+' '+J_MONTHS[j.jm-1]+' '+faDigits(j.jy)+'، '+faTime(d.getHours(),d.getMinutes())};
const dateFa=ts=>{if(!ts)return'—';const d=new Date(ts*1000),j=g2j(d),cur=g2j(new Date());return faDigits(j.jd)+' '+J_MONTHS[j.jm-1]+(j.jy!==cur.jy?' '+faDigits(j.jy):'')};
const timeFa=ts=>{if(!ts)return'';const d=new Date(ts*1000);return faTime(d.getHours(),d.getMinutes())};
const sameDay=(a,b)=>a.getFullYear()===b.getFullYear()&&a.getMonth()===b.getMonth()&&a.getDate()===b.getDate();
const whenFa=ts=>{if(!ts)return'—';const d=new Date(ts*1000),now=new Date(),tm=timeFa(ts);if(sameDay(d,now))return'امروز، ساعت '+tm;const t=new Date(now);t.setDate(now.getDate()+1);if(sameDay(d,t))return'فردا، ساعت '+tm;return dateFa(ts)+'، ساعت '+tm};
const jLongDate=(date,withYear)=>{const d=date||new Date(),j=g2j(d);return J_WEEKDAYS[(d.getDay()+1)%7]+' '+faDigits(j.jd)+' '+J_MONTHS[j.jm-1]+(withYear?' '+faDigits(j.jy):'')};
const todayStart=()=>{const n=new Date();return new Date(n.getFullYear(),n.getMonth(),n.getDate()).getTime()/1000};
const weekStart=()=>{const n=new Date();return (new Date(n.getFullYear(),n.getMonth(),n.getDate()).getTime()-((n.getDay()+1)%7)*86400000)/1000};
const nowSec=()=>Math.floor(Date.now()/1000);

const PAGES=[
 {key:'overview',label:'نمای کلی',short:'خانه',icon:'lucide:house',group:'اصلی',nav:true},
 {key:'visits',label:'درخواست‌های بازدید',short:'بازدیدها',icon:'lucide:calendar-range',group:'عملیات',nav:true},
 {key:'sales',label:'فایل‌های فروش',short:'فروش',icon:'lucide:house',group:'عملیات',nav:true},
 {key:'customers',label:'مشتریان',short:'مشتریان',icon:'lucide:users',group:'عملیات',nav:true},
 {key:'advisors',label:'مشاوران',short:'مشاوران',icon:'lucide:user-check',group:'عملیات',nav:true},
 {key:'notifications',label:'اعلان‌ها',icon:'lucide:bell',group:'اصلی'},
 {key:'conversations',label:'مرکز مکالمات',icon:'lucide:messages-square',group:'مشتریان'},
 {key:'demands',label:'تقاضاهای ملکی',icon:'lucide:clipboard-list',group:'مشتریان'},
 {key:'tasks',label:'پیگیری‌ها',icon:'lucide:check-square',group:'عملیات'},
 {key:'ads',label:'آگهی‌های اشتراکی',icon:'lucide:building-2',group:'بازاریابی'},
 {key:'campaigns',label:'کمپین‌ها و لینک‌ساز',icon:'lucide:megaphone',group:'بازاریابی'},
 {key:'reports',label:'گزارش‌ها',icon:'lucide:pie-chart',group:'بازاریابی'},
 {key:'settings',label:'تنظیمات',icon:'lucide:settings',group:'سیستم'},
];
const LOADERS={};
let currentPage='overview';
const S={overview:null,visits:[],sales:[],customers:[],demands:[],conversations:[],advisors:[],tasks:[],ads:[],notifs:[],
 filter:{visits:0,sales:0,customers:0,conversations:0,demands:0,tasks:0},q:{},profileCustomerId:null,cred:null};
let pendingAssign=null,pickValue='';

/* ---------- small UI helpers ---------- */
const TONES={green:'tone-green',blue:'tone-blue',orange:'tone-orange',red:'tone-red',purple:'tone-purple',muted:'tone-muted'};
function pill(text,tone='muted',icon=''){return `<span class="pill ${TONES[tone]||tone}">${icon?`<iconify-icon icon="${icon}"></iconify-icon>`:''}${esc(text)}</span>`}
function emptyState(icon,title,sub='',action=''){return `<div class="empty-state"><iconify-icon icon="${icon}"></iconify-icon><div class="t">${esc(title)}</div>${sub?`<div class="s">${esc(sub)}</div>`:''}${action||''}</div>`}
function avatar(name){const t=String(name||'م').trim().replace(/^مشتری\s*ناشناس\s*/,'م');return `<span class="avatar">${esc(t.slice(0,1)||'م')}</span>`}
function phoneDigits(p){return toAscii(p).replace(/[^0-9]/g,'')}
function phoneLink(c){if(!c||!c.phone)return'';const d=phoneDigits(c.phone);if(!/^09\d{9}$/.test(d))return'';return `<a class="btn call" href="tel:${d}"><iconify-icon icon="lucide:phone-call"></iconify-icon>تماس</a>`}
function personRow(c,opts={}){
 c=c||{};
 const name=c.display_name||c.customer_label||'مشتری';
 const meta=[];
 if(c.phone)meta.push(`<bdi class="ltr">${esc(c.phone)}</bdi>`);
 else if(c.phone_status==='restricted')meta.push('شماره تماس در دسترس نیست');
 else meta.push('شماره ثبت نشده');
 if(c.mobile_verified)meta.push('موبایل تأییدشده');
 return `<div class="person-row">${avatar(name)}<div class="person-main"><div class="person-name">${esc(name)}</div><div class="person-meta">${meta.join(' · ')}</div></div>${opts.call===false?'':`<div class="person-actions">${phoneLink(c)}</div>`}</div>`;
}
function propertyBlock(p,opts={}){
 if(!p)return '';
 const meta=[];
 if(p.area)meta.push(`<span><iconify-icon icon="lucide:map-pin"></iconify-icon>${esc(p.area)}</span>`);
 if(p.space_text)meta.push(`<span>${esc(p.space_text)}</span>`);
 if(!opts.priceBig&&p.price_text)meta.push(`<span class="price-text">${esc(p.price_text)}</span>`);
 return `<div class="property-box"><div class="prop-title">${esc(p.title||'فایل ملکی')}</div>${opts.priceBig?`<div class="price-big">${esc(p.price_text||'')}</div>`:''}${meta.length?`<div class="prop-meta">${meta.join('')}</div>`:''}</div>`;
}
function propertyChips(items){
 if(!items||!items.length)return '';
 return `<div class="spec-chips">${items.map(it=>{const pr=(it&&it.property)||it||{};const bits=[pr.title||'فایل ملکی'];if(pr.area)bits.push(pr.area);if(pr.price_text)bits.push(pr.price_text);return `<span class="spec-chip">${esc(bits.join(' · '))}</span>`}).join('')}</div>`;
}
const advisorPill=adv=>adv?pill('مشاور: '+adv.name,'purple','lucide:user-check'):pill('بدون مشاور','orange','lucide:user-x');

/* ---------- navigation ---------- */
function renderNav(){
 const groups=[];
 PAGES.forEach(p=>{const g=groups.find(x=>x.name===p.group);if(g)g.items.push(p);else groups.push({name:p.group,items:[p]})});
 $('nav').innerHTML=groups.map(g=>`<div class="nav-group"><div class="nav-group-title">${esc(g.name)}</div>${g.items.map(p=>`<button type="button" data-page="${p.key}"><iconify-icon icon="${p.icon}"></iconify-icon>${esc(p.label)}</button>`).join('')}</div>`).join('');
 $('bottomNav').innerHTML=PAGES.filter(p=>p.nav).map(p=>`<button type="button" data-page="${p.key}"><iconify-icon icon="${p.icon}"></iconify-icon>${esc(p.short||p.label)}</button>`).join('');
 $('menuSheetBody').innerHTML=groups.map(g=>`<div class="menu-group-title">${esc(g.name)}</div><div class="menu-list">${g.items.map(p=>`<button type="button" class="menu-item" data-page="${p.key}"><iconify-icon icon="${p.icon}"></iconify-icon>${esc(p.label)}</button>`).join('')}</div>`).join('');
}
function go(k,load=true){
 if(!PAGES.some(p=>p.key===k))k=PAGES[0].key;
 currentPage=k;
 document.querySelectorAll('[data-page]').forEach(b=>b.classList.toggle('active',b.dataset.page===k));
 document.querySelectorAll('.page').forEach(p=>p.classList.toggle('active',p.id==='page-'+k));
 const pg=PAGES.find(p=>p.key===k);
 if($('crumbCur'))$('crumbCur').textContent=pg.label;
 if($('pageTitle'))$('pageTitle').textContent=pg.label;
 document.title='مشاور24 | '+pg.label;
 try{history.replaceState(null,'','#'+k)}catch(e){}
 $('content').scrollTop=0;
 closeMenu();closeModal();
 if(load)openPanelPage(k);
}
window.go=go;

/* ---------- sheets / modal ---------- */
function openMenu(){$('menuSheet').hidden=false}
function closeMenu(){$('menuSheet').hidden=true}
function openModal(title,html){$('modalTitle').textContent=title;$('modalBody').innerHTML=html;$('modal').hidden=false;$('modalBody').querySelectorAll('[data-jp]').forEach(jpInit);const f=$('modalBody').querySelector('input:not([type=hidden]):not([type=checkbox]),select,textarea');if(f)setTimeout(()=>{try{f.focus({preventScroll:true})}catch(e){}},60)}
function closeModal(){$('modal').hidden=true}

/* ---------- jalali date-time picker ---------- */
function jalaliField(id,placeholder,onchange){
 return `<div class="jp" data-jp="${esc(id)}" data-jp-placeholder="${esc(placeholder)}" data-jp-onchange="${esc(onchange||'')}">
  <div class="jp-row">
   <button type="button" class="jp-display" data-jp-toggle aria-label="${esc(placeholder)}"><iconify-icon icon="lucide:calendar-clock"></iconify-icon><span class="jp-text" data-jp-text>${esc(placeholder)}</span></button>
   <button type="button" class="jp-clear" data-jp-clear aria-label="پاک کردن تاریخ"><span aria-hidden="true" class="x-mark">×</span></button>
  </div>
  <input type="hidden" id="${esc(id)}" value="">
  <div class="jp-panel" data-jp-panel hidden></div>
 </div>`;
}
function jpValue(id){const el=$(id);const v=el?Number(el.value||0):0;return isFinite(v)&&v>0?v:0}
function jpText(ts){const d=new Date(ts*1000),j=g2j(d);return faDigits(j.jd)+' '+J_MONTHS[j.jm-1]+' '+faDigits(j.jy)+'، ساعت '+faTime(d.getHours(),d.getMinutes())}
function jpInit(field){
 if(!field)return;
 const input=field.querySelector('input[type=hidden]');
 const ts=Number((input&&input.value)||0);
 const base=ts>0?new Date(ts*1000):new Date();
 const j=g2j(base);
 field._jp={jy:j.jy,jm:j.jm,jd:j.jd,hh:base.getHours(),mm:Math.floor(base.getMinutes()/5)*5,hasValue:ts>0};
 field.classList.toggle('has-value',ts>0);
 const txt=field.querySelector('[data-jp-text]');
 if(txt)txt.textContent=ts>0?jpText(ts):(field.dataset.jpPlaceholder||'انتخاب زمان');
 const panel=field.querySelector('[data-jp-panel]');if(panel)panel.hidden=true;
}
function renderJpPanel(field){
 const st=field._jp;if(!st)return;
 const panel=field.querySelector('[data-jp-panel]');if(!panel)return;
 const today=g2j(new Date());
 const days=jMonthDays(st.jy,st.jm);
 const first=j2g(st.jy,st.jm,1);
 const offset=(first.getDay()+1)%7;
 let cells='';
 for(let i=0;i<offset;i++)cells+='<span></span>';
 for(let d=1;d<=days;d++){
  const isToday=today.jy===st.jy&&today.jm===st.jm&&today.jd===d;
  const sel=st.jd===d;
  cells+=`<button type="button" class="jp-day${isToday?' today':''}${sel?' sel':''}" data-jp-day="${d}">${faDigits(d)}</button>`;
 }
 const hours=Array.from({length:24},(_,h)=>`<option value="${h}"${h===st.hh?' selected':''}>${faDigits(pad2(h))}</option>`).join('');
 const mins=Array.from({length:12},(_,i)=>i*5).map(m=>`<option value="${m}"${m===st.mm?' selected':''}>${faDigits(pad2(m))}</option>`).join('');
 panel.innerHTML=`
  <div class="jp-head">
   <button type="button" data-jp-nav="year" data-jp-dir="-1" aria-label="سال قبل">»</button>
   <button type="button" data-jp-nav="month" data-jp-dir="-1" aria-label="ماه قبل">›</button>
   <span class="jp-title">${J_MONTHS[st.jm-1]} ${faDigits(st.jy)}</span>
   <button type="button" data-jp-nav="month" data-jp-dir="1" aria-label="ماه بعد">‹</button>
   <button type="button" data-jp-nav="year" data-jp-dir="1" aria-label="سال بعد">«</button>
  </div>
  <div class="jp-week">${J_WEEKDAYS_SHORT.map(w=>`<span>${w}</span>`).join('')}</div>
  <div class="jp-grid">${cells}</div>
  <div class="jp-time">
   <label>ساعت</label><select data-jp-hour aria-label="ساعت">${hours}</select>
   <label>دقیقه</label><select data-jp-min aria-label="دقیقه">${mins}</select>
  </div>
  <div class="jp-actions">
   <button type="button" class="jp-quick" data-jp-quick="today">امروز</button>
   <button type="button" class="jp-quick" data-jp-quick="tomorrow">فردا</button>
   <button type="button" class="jp-quick" data-jp-quick="clear">پاک کردن</button>
   <button type="button" class="jp-ok" data-jp-ok>ثبت زمان</button>
  </div>`;
}
function toggleJp(field){
 if(!field)return;
 if(!field._jp)jpInit(field);
 const panel=field.querySelector('[data-jp-panel]');if(!panel)return;
 const open=panel.hidden;
 document.querySelectorAll('[data-jp-panel]').forEach(p=>{p.hidden=true});
 panel.hidden=!open;
 if(open){
  renderJpPanel(field);
  setTimeout(()=>{try{field.scrollIntoView({block:'start',behavior:'smooth'})}catch(e){}},40);
 }
}
function jpNav(field,part,dir){
 const st=field._jp;if(!st)return;
 if(part==='year')st.jy+=dir;
 else{st.jm+=dir;if(st.jm<1){st.jm=12;st.jy-=1}else if(st.jm>12){st.jm=1;st.jy+=1}}
 const max=jMonthDays(st.jy,st.jm);if(st.jd>max)st.jd=max;
 renderJpPanel(field);
}
function jpQuickSet(field,kind){
 const st=field._jp;if(!st)return;
 if(kind==='clear'){clearJp(field);return}
 const d=new Date();if(kind==='tomorrow')d.setDate(d.getDate()+1);
 const j=g2j(d);st.jy=j.jy;st.jm=j.jm;st.jd=j.jd;
 renderJpPanel(field);
}
function clearJp(field){
 if(!field)return;
 const input=field.querySelector('input[type=hidden]');if(input)input.value='';
 const txt=field.querySelector('[data-jp-text]');if(txt)txt.textContent=field.dataset.jpPlaceholder||'انتخاب زمان';
 field.classList.remove('has-value');
 const panel=field.querySelector('[data-jp-panel]');if(panel)panel.hidden=true;
 if(field._jp)field._jp.hasValue=false;
 if(field.dataset.jpOnchange==='visits'&&currentPage==='visits')renderVisits();
}
function commitJp(field){
 if(!field)return;const st=field._jp;if(!st)return;
 const d=j2g(st.jy,st.jm,st.jd);d.setHours(st.hh,st.mm,0,0);
 const ts=Math.floor(d.getTime()/1000);
 const input=field.querySelector('input[type=hidden]');if(input)input.value=String(ts);
 const txt=field.querySelector('[data-jp-text]');if(txt)txt.textContent=jpText(ts);
 field.classList.add('has-value');st.hasValue=true;
 const panel=field.querySelector('[data-jp-panel]');if(panel)panel.hidden=true;
 if(field.dataset.jpOnchange==='visits'&&currentPage==='visits')renderVisits();
}

/* ---------- filters ---------- */
function passesQuery(row,fields,q){
 const needle=norm(q).trim();if(!needle)return true;
 return norm(fields.map(f=>typeof f==='function'?f(row):row[f]||'').join(' ')).includes(needle);
}
function renderCurrent(){const map={visits:renderVisits,sales:renderSales,customers:renderCustomers,conversations:renderConversations,demands:renderDemands,tasks:renderTasks,ads:renderAds};const fn=map[currentPage];if(fn)fn()}
function refreshCurrent(){
 if(currentPage==='customers'&&S.profileCustomerId){openCustomer(S.profileCustomerId);return}
 openPanelPage(currentPage);
}

/* ---------- labels ---------- */
const VISIT_STATUS_FA={pending_assignment:'در انتظار تخصیص',unassigned:'در انتظار تخصیص',pending:'در انتظار بررسی',assigned:'در انتظار بازدید',scheduled:'زمان‌بندی‌شده',completed:'انجام‌شده',cancelled:'لغوشده',no_result:'بدون نتیجه',rejected:'ردشده',failed:'ناموفق',expired:'منقضی'};
const VISIT_TONE={pending_assignment:'orange',unassigned:'orange',pending:'orange',assigned:'blue',scheduled:'blue',completed:'green',cancelled:'muted',no_result:'muted',rejected:'red',failed:'red',expired:'muted'};
const visitStatusFa=v=>VISIT_STATUS_FA[String(v||'').toLowerCase()]||'در انتظار بررسی';
const ADVISOR_STATUS={active:'فعال',disabled:'غیرفعال',pending_activation:'در انتظار فعال‌سازی'};
const OUTCOME_FA={buying:'در حال خرید',selling:'در حال فروش',renting:'در حال اجاره',completed:'تکمیل‌شده',cancelled:'منصرف‌شده'};
const outcomeFa=s=>OUTCOME_FA[String(s||'').toLowerCase()]||'';
const NOTIF_LABELS={visit_assigned:'تخصیص بازدید',customer_assigned:'تخصیص مشتری',sale_assigned:'تخصیص فایل فروش',daily_report:'گزارش روزانه',overdue_followup:'پیگیری سررسیدشده',new_visit:'درخواست بازدید جدید',new_sale:'درخواست فروش جدید',nofile_demand:'تقاضای بدون فایل',visit_result:'نتیجه بازدید',followup_due:'پیگیری سررسیدشده',visit_request:'درخواست بازدید'};
const notifLabel=kind=>NOTIF_LABELS[kind]||((typeof notificationLabel==='function'&&notificationLabel(kind))||'اعلان');
const NOTIF_META={daily_report:['lucide:bar-chart-3','blue'],visit_request:['lucide:calendar-plus','orange'],visit_result:['lucide:clipboard-check','green'],customer_assignment:['lucide:user-plus','green'],visit_assignment:['lucide:calendar-check','blue'],sale_assigned:['lucide:house','green'],followup_due:['lucide:alarm-clock','orange'],demand_no_match:['lucide:clipboard-list','orange'],new_visit:['lucide:calendar-plus','orange'],new_sale:['lucide:house','green'],nofile_demand:['lucide:clipboard-list','orange'],overdue_followup:['lucide:alarm-clock','red']};
function setNotifDot(n){const dot=$('notifDot');if(dot)dot.hidden=!(Number(n)>0)}

/* ---------- cards ---------- */
function visitCard(v,opts={}){
 const st=String(v.status||'').toLowerCase(),tone=VISIT_TONE[st]||'muted';
 const when=v.scheduled_at?whenFa(v.scheduled_at):'هنوز زمان‌بندی نشده';
 const props=(v.properties&&v.properties.length)?v.properties:[{title:v.property_title,area:v.property_area==='منطقه نامشخص'?'':v.property_area,price_text:v.property_price_text==='قیمت ثبت نشده'?'':v.property_price_text}];
 const propHtml=props.map(p=>propertyBlock(p)).join('');
 const result=v.result_body?`<div class="result-box">${pill('نتیجه ثبت‌شده','green','lucide:check-circle-2')}<div class="result-text">${esc(v.result_body)}</div></div>`:'';
 const adv=v.advisor?pill('مشاور: '+v.advisor.name,'purple','lucide:user-check'):pill('بدون مشاور','orange','lucide:user-x');
 const call=(v.phone&&opts.showPerson!==false)?`<a class="btn call" href="tel:${phoneDigits(v.phone)}"><iconify-icon icon="lucide:phone-call"></iconify-icon> تماس با مشتری</a>`:'';
 const assign=v.visit_id?`<button class="btn ${v.needs_assignment?'primary':'ghost'}" type="button" onclick="openAssignVisit('${esc(v.visit_id)}')"><iconify-icon icon="lucide:user-check"></iconify-icon> ${v.needs_assignment?'تخصیص مشاور':'تغییر مشاور'}</button>`:'';
 return `<article class="item-card${opts.priority?' priority':''}">
  <div class="item-head">${pill('بازدید','blue','lucide:calendar-range')}${pill(v.status_fa||visitStatusFa(v.status),tone)}<time>${dtFa(v.requested_at||v.created_at)}</time></div>
  ${opts.showPerson===false?'':personRow({display_name:v.customer_label,phone:v.phone,phone_status:v.phone_status})}
  ${propHtml}
  <div class="info-grid">
   <div class="info-item"><span class="info-label">زمان بازدید</span><span class="info-value ${v.scheduled_at?'green':''}">${esc(when)}</span></div>
   <div class="info-item"><span class="info-label">مهلت خرید مشتری</span><span class="info-value">${esc(v.purchase_timing||'ثبت نشده')}</span></div>
  </div>
  <div class="mini-stats">${adv}</div>
  ${v.schedule_note?`<p class="manager-note">یادداشت هماهنگی: ${esc(v.schedule_note)}</p>`:''}
  ${result}
  ${(assign||call)?`<div class="item-actions">${assign}${call}</div>`:''}
 </article>`;
}
function visitRow(v){
 const st=String(v.status||'').toLowerCase();
 return `<div class="note-row">
  <div class="note-head">${pill(v.status_fa||visitStatusFa(v.status),VISIT_TONE[st]||'muted')}<time>${dtFa(v.requested_at||v.created_at)}</time></div>
  <div class="person-name" style="margin-top:6px">${esc(v.customer_label||'مشتری')}</div>
  <div class="person-meta">${esc(v.property_title||'فایل ملکی')}${v.property_area&&v.property_area!=='منطقه نامشخص'?' · '+esc(v.property_area):''}${v.advisor?' · مشاور: '+esc(v.advisor.name):' · بدون مشاور'}</div>
 </div>`;
}
function stageOptions(selected){
 return Object.entries(saleStages).map(([k,v])=>`<option value="${esc(k)}"${k===selected?' selected':''}>${esc(v)}</option>`).join('');
}
function saleCard(s,opts={}){
 const tone=s.stage_group==='won'?'green':(s.stage_group==='closed'?'muted':'blue');
 let specs='';
 if(s.specs_list&&s.specs_list.length){
  if(s.specs_list.length>1||s.specs_list[0].length<=28)specs=`<div class="spec-chips">${s.specs_list.map(x=>`<span class="spec-chip">${esc(x)}</span>`).join('')}</div>`;
  else specs=`<p class="spec-text">${esc(s.specs_text)}</p>`;
 }else if(s.specs_text)specs=`<p class="spec-text">${esc(s.specs_text)}</p>`;
 const p=s.purchase;
 const purchase=p?`<div class="sub-block"><div class="sub-title">درخواست خرید هم‌زمان</div><div class="sub-body">${esc([p.property_type_fa?'خرید '+p.property_type_fa:'',p.area_text?'در '+p.area_text:'',p.budget_text?'بودجه تا '+p.budget_text:'',p.timing?'مهلت خرید '+p.timing:''].filter(Boolean).join('، ')||'در حال تکمیل اطلاعات')}</div></div>`:'';
 const cust=s.customer||{};
 const adv=advisorPill(s.advisor);
 const assign=`<button class="btn ${s.assigned?'ghost':'primary'}" type="button" onclick="openAssignSale('${esc(s.sale_id)}')"><iconify-icon icon="lucide:user-check"></iconify-icon> ${s.assigned?'تغییر مشاور':'تخصیص مشاور'}</button>`;
 const call=cust.phone?`<a class="btn call" href="tel:${phoneDigits(cust.phone)}"><iconify-icon icon="lucide:phone-call"></iconify-icon> تماس با مشتری</a>`:'';
 const stageRow=opts.compact?'':`<div class="stage-row">
   <select data-sale-stage="${esc(s.sale_id)}" aria-label="مرحله فروش">${stageOptions(s.stage_key)}</select>
   <button class="btn small" type="button" onclick="saveSaleStage('${esc(s.sale_id)}')"><iconify-icon icon="lucide:save"></iconify-icon> ثبت مرحله</button>
  </div>`;
 return `<article class="item-card${opts.priority?' priority-sale':''}">
  <div class="item-head">${pill(s.kind_fa||'فروش',s.both?'purple':'green','lucide:house')}${pill(s.stage_fa||'ثبت اولیه',tone)}<time>${dateFa(s.created_at)}</time></div>
  <div class="property-box">
   <div class="prop-title">${esc(s.property_label||'فایل ملکی')}</div>
   <div class="prop-address">${esc(s.area_text||'')}</div>
   <div class="price-big">${esc(s.price_text||'نیازمند کارشناسی قیمت')}</div>
  </div>
  ${specs}
  <div class="info-grid">
   <div class="info-item"><span class="info-label">مهلت فروش</span><span class="info-value">${esc(s.timing||'ثبت نشده')}</span></div>
   <div class="info-item"><span class="info-label">مشتری</span><span class="info-value">${esc(cust.display_name||'—')}</span></div>
  </div>
  <div class="mini-stats">${adv}${cust.phone?`<span class="mini-stat ltr">${esc(cust.phone)}</span>`:''}</div>
  ${purchase}
  ${stageRow}
  <div class="item-actions">${assign}${call}</div>
 </article>`;
}

/* ---------- overview ---------- */
function renderOverview(){
 const d=S.overview;if(!d)return;
 const visits=d.visits||[],sales=d.sales||[];
 const needVisit=visits.filter(v=>v.needs_assignment).sort((a,b)=>(b.requested_at||0)-(a.requested_at||0));
 const needSale=sales.filter(s=>s.needs_assignment).sort((a,b)=>(b.created_at||0)-(a.created_at||0));
 const totalPending=needVisit.length+needSale.length;
 const badge=$('dashHeroBadge');
 if(badge){badge.hidden=!totalPending;badge.innerHTML=totalPending?`<iconify-icon icon="lucide:alarm-clock"></iconify-icon>${fa(totalPending)} مورد در انتظار تخصیص`:'';}
 let html=`<div class="section-head"><div class="section-title"><iconify-icon icon="lucide:target"></iconify-icon> کارهای فوری</div>${totalPending?`<span class="section-count">${fa(totalPending)} مورد</span>`:''}</div>`;
 if(!totalPending){
  html+=emptyState('lucide:check-circle-2','کار معوقی برای تخصیص نیست','فایل‌های فروش و بازدیدهای جدید، پس از ثبت درخواست، همین‌جا برای تخصیص نمایش داده می‌شوند.');
 }else{
  const sShow=needSale.slice(0,3),vShow=needVisit.slice(0,3);
  if(sShow.length){
   html+=`<div class="section-head" style="margin-top:4px"><div class="section-title" style="font-size:13px"><iconify-icon icon="lucide:house"></iconify-icon> فایل‌های فروش در انتظار تخصیص</div>${needSale.length>sShow.length?`<button class="btn link" type="button" data-goto="sales">${fa(needSale.length-sShow.length)} فایل دیگر</button>`:''}</div>`;
   html+=sShow.map(s=>saleCard(s,{priority:true,compact:true})).join('');
  }
  if(vShow.length){
   html+=`<div class="section-head" style="margin-top:10px"><div class="section-title" style="font-size:13px"><iconify-icon icon="lucide:calendar-range"></iconify-icon> بازدیدهای در انتظار تخصیص</div>${needVisit.length>vShow.length?`<button class="btn link" type="button" data-goto="visits">${fa(needVisit.length-vShow.length)} بازدید دیگر</button>`:''}</div>`;
   html+=vShow.map(v=>visitCard(v,{priority:true})).join('');
  }
 }
 $('dashPriority').innerHTML=html;

 const tiles=[
  ['بازدید امروز',d.visits_today,`${fa(d.visits_total||0)} بازدید در کل`,'lucide:calendar-clock','ic-blue','visits'],
  ['در انتظار تخصیص',totalPending,`${fa(needSale.length)} فایل · ${fa(needVisit.length)} بازدید`,'lucide:alarm-clock','ic-orange','sales'],
  ['فایل‌های فروش در جریان',d.sales_active,`از ${fa(d.sales_total||0)} فایل`,'lucide:house','ic-green','sales'],
  ['بازدید انجام‌شده',d.visits_completed,`نرخ تبدیل ${fa(d.visit_conversion_rate||0)}٪`,'lucide:calendar-check-2','ic-green','reports'],
  ['مشتریان',d.customers,`${fa(d.demands||0)} تقاضا`,'lucide:users','ic-purple','customers'],
  ['پیگیری سررسید',d.due_tasks,`${fa(d.active_advisors||0)} مشاور فعال`,'lucide:check-square','ic-orange','tasks'],
 ];
 $('dashStats').innerHTML=`<div class="section-head"><div class="section-title"><iconify-icon icon="lucide:bar-chart-3"></iconify-icon> اعداد و ارقام</div></div>
  <div class="stat-grid">${tiles.map(([label,val,sub,icon,cls,page])=>`<button type="button" class="stat-tile" data-goto="${page}"><span class="stat-tile-ic ${cls}"><iconify-icon icon="${icon}"></iconify-icon></span><span class="stat-tile-text"><span class="stat-tile-val">${fa(val||0)}</span><span class="stat-tile-label">${esc(label)}</span><span class="stat-tile-sub">${esc(sub)}</span></span></button>`).join('')}</div>`;

 const recent=[...visits].sort((a,b)=>(b.requested_at||b.created_at||0)-(a.requested_at||a.created_at||0)).slice(0,4);
 $('ovVisits').innerHTML=recent.length?recent.map(visitRow).join(''):emptyState('lucide:calendar-x','درخواست بازدیدی ثبت نشده است','درخواست‌های جدید بازدید اینجا دیده می‌شوند.');
 const advs=d.recent_advisors||[];
 $('ovAdvisors').innerHTML=advs.length?advs.map(advisorRow).join(''):emptyState('lucide:users','هنوز مشاوری ثبت نشده است','از بخش مشاوران اولین مشاور را ایجاد کنید.');
 setNotifDot(d.unread_notifications);
}
function advisorRow(a){
 const st=a.status||'';
 return `<div class="note-row"><div class="person-row">${avatar(a.name)}<div class="person-main"><div class="person-name">${esc(a.name||a.username||'مشاور')}</div><div class="person-meta"><bdi class="ltr">${esc(a.mobile||a.username||'')}</bdi></div></div>${pill(a.status_fa||ADVISOR_STATUS[st]||st,st==='active'?'green':st==='disabled'?'red':'orange')}</div></div>`;
}
async function loadOverview(){
 const {d}=await api('/api/manager/overview');
 if(!d||d.failed)return;
 if(!d.ok){$('dashPriority').innerHTML=emptyState('lucide:alert-circle','دادهٔ نمای کلی در دسترس نیست','اتصال سامانه را بررسی کنید.');return}
 S.overview=d;
 if($('dashDate'))$('dashDate').textContent=jLongDate(new Date(),true);
 renderOverview();
}
LOADERS.overview=loadOverview;

/* ---------- visits ---------- */
function renderVisits(){
 const el=$('list-visits');const mode=S.filter.visits||0;const q=(S.q.visits||'').trim();
 const t0=todayStart(),w0=weekStart();
 const dateTs=jpValue('visitDate');
 const list=(S.visits||[]).filter(v=>{
  const when=v.scheduled_at||v.requested_at||v.created_at||0;
  if(mode===1&&!v.needs_assignment)return false;
  if(mode===2&&!(when>=t0&&when<t0+86400))return false;
  if(mode===3&&!(when>=w0&&when<w0+604800))return false;
  if(dateTs>0&&!sameDay(new Date(when*1000),new Date(dateTs*1000)))return false;
  return passesQuery(v,['customer_label','property_title','property_area','purchase_timing','result_body','status_fa',v=>(v.advisor||{}).name],q);
 });
 const sorted=[...list].sort((a,b)=>{
  const rank=v=>v.needs_assignment?0:((v.status==='assigned'||v.status==='scheduled')?1:2);
  const pa=rank(a),pb=rank(b);if(pa!==pb)return pa-pb;
  if(pa===1){const sa=a.scheduled_at||0,sb=b.scheduled_at||0;if(sa&&sb)return sa-sb}
  return (b.requested_at||b.created_at||0)-(a.requested_at||a.created_at||0);
 });
 el.innerHTML=sorted.length?sorted.map(v=>visitCard(v,{priority:v.needs_assignment})).join(''):
  emptyState('lucide:calendar-x',(S.visits||[]).length?'بازدیدی با این مشخصات پیدا نشد':'درخواست بازدیدی ثبت نشده است','فیلتر یا جست‌وجو را تغییر دهید.');
}
async function loadVisits(){const {d}=await api('/api/manager/sections/visits');if(!d||d.failed)return;S.visits=d.items||[];renderVisits()}
LOADERS.visits=loadVisits;

/* ---------- sales ---------- */
function renderSales(){
 const el=$('list-sales');const mode=S.filter.sales||0;const q=(S.q.sales||'').trim();
 const list=(S.sales||[]).filter(s=>{
  if(mode===1&&!s.needs_assignment)return false;
  if(mode===2&&s.stage_group!=='active')return false;
  if(mode===3&&s.stage_group==='active')return false;
  return passesQuery(s,['property_label','area_text','timing','specs_text','stage_fa','kind_fa',s=>(s.customer||{}).display_name,s=>(s.advisor||{}).name],q);
 });
 el.innerHTML=list.length?list.map(s=>saleCard(s)).join(''):
  emptyState('lucide:house',(S.sales||[]).length?'فایلی با این مشخصات پیدا نشد':'هنوز فایل فروشی ثبت نشده است','فایل‌های فروش مشتریان پس از ثبت درخواست، اینجا نمایش داده می‌شوند.');
}
async function loadSalesList(){const {d}=await api('/api/manager/sections/sales');if(!d||d.failed)return;S.sales=d.items||[];renderSales()}
LOADERS.sales=loadSalesList;
window.saveSaleStage=async id=>{
 const sel=document.querySelector('[data-sale-stage="'+id+'"]');if(!sel)return;
 const {r}=await api('/api/manager/sales/'+encodeURIComponent(id)+'/stage',{method:'POST',body:JSON.stringify({stage:sel.value})});
 if(r&&r.ok){toast('مرحله فروش ثبت شد.');refreshCurrent()}
};

/* ---------- customers ---------- */
function renderCustomers(){
 const el=$('list-customers');const mode=S.filter.customers||0;const q=(S.q.customers||'').trim();
 S.profileCustomerId=null;$('page-customers').classList.remove('profile-mode');
 const list=(S.customers||[]).filter(c=>{
  if(mode===1&&!(c.mobile_verified||c.phone_verified))return false;
  if(mode===2&&(c.mobile_verified||c.phone_verified))return false;
  if(mode===3&&c.advisor)return false;
  return passesQuery(c,['display_name','name','phone','customer_code','demand_summary',c=>(c.advisor||{}).name],q);
 });
 if(!list.length){
  el.innerHTML=emptyState('lucide:users',(S.customers||[]).length?'مشتری‌ای با این مشخصات پیدا نشد':'مشتری ثبت‌شده‌ای نیست','مشتریانی که در چت ثبت‌نام کرده‌اند و رضایت پیگیری داده‌اند اینجا نمایش داده می‌شوند.');
  return;
 }
 el.innerHTML=list.map(c=>{
  const st=c.latest_visit?`<span class="mini-stat">آخرین بازدید: ${esc(c.latest_visit.status_fa||visitStatusFa(c.latest_visit.status))}</span>`:'';
  return `<article class="item-card customer-card" role="button" tabindex="0" onclick="openCustomer('${esc(c.customer_id)}')">
   ${personRow(c,{call:false})}
   ${c.demand_summary?`<p class="demand-line">${esc(c.demand_summary)}</p>`:'<p class="demand-line" style="color:var(--dim)">تقاضایی برای این مشتری ثبت نشده است.</p>'}
   <div class="mini-stats"><span class="mini-stat">${fa(c.demands)} تقاضا</span><span class="mini-stat">${fa(c.visits)} بازدید</span><span class="mini-stat">${fa(c.conversations)} مکالمه</span>${st}${advisorPill(c.advisor)}</div>
   <div class="item-head" style="margin:10px 0 0"><time>آخرین گفتگو: ${dtFa(c.last_conversation_at)}</time><span class="card-link">مشاهده پرونده <iconify-icon icon="lucide:chevron-left"></iconify-icon></span></div>
  </article>`;
 }).join('');
}
async function loadCustomers(){const {d}=await api('/api/manager/sections/customers');if(!d||d.failed)return;S.customers=d.items||[];renderCustomers()}
LOADERS.customers=loadCustomers;

async function openCustomer(cid){
 const {r,d}=await api('/api/manager/customers/'+encodeURIComponent(cid));
 if(!r||!r.ok||!d||!d.ok){toast('پرونده این مشتری در دسترس نیست.',true);return}
 go('customers',false);
 $('page-customers').classList.add('profile-mode');
 S.profileCustomerId=cid;
 const p=d.profile||{};
 const demands=(p.demand_requests||[]).map(x=>`<article class="item-card">
   <div class="item-head">${pill('تقاضا','blue','lucide:clipboard-list')}${x.has_matching_files?pill('دارای فایل مناسب','green'):pill('بدون فایل مناسب','orange')}<time>${dtFa(x.created_at)}</time></div>
   <p class="demand-line" style="margin-top:0;color:var(--strong);font-size:13.5px">${esc(x.summary||'تقاضای ثبت‌شده')}</p>
   ${x.suggested_properties&&x.suggested_properties.length?propertyChips(x.suggested_properties):'<p class="person-meta" style="margin-top:8px">هنوز فایل مناسبی برای این تقاضا پیدا نشده است.</p>'}
  </article>`).join('')||emptyState('lucide:clipboard-list','تقاضایی برای این مشتری ثبت نشده است');
 const visits=(p.visits||[]).map(v=>visitCard({...v,requested_at:v.created_at,needs_assignment:false},{showPerson:false})).join('')||emptyState('lucide:calendar-x','بازدیدی برای این مشتری ثبت نشده است');
 const ads=p.suggested_ads||{};
 const adBlocks=[['فایل‌های معرفی‌شده',ads.suggested],['فایل‌های مشاهده‌شده',ads.seen],['فایل‌های پسندیده‌شده',ads.liked]];
 const adsHtml=adBlocks.some(([,items])=>(items||[]).length)
  ? adBlocks.filter(([,items])=>(items||[]).length).map(([title,items])=>`<div class="section-head" style="margin:6px 2px 2px"><div class="section-title" style="font-size:13px">${title}</div></div>${propertyChips(items)}`).join('')
  : emptyState('lucide:building-2','هنوز فایلی برای این مشتری معرفی نشده است');
 const feed=(p.activity_feed||[]).slice(0,6).map(a=>`<div class="note-row"><div class="note-head">${pill(a.action_fa||'فعالیت','muted')}<time>${dtFa(a.created_at)}</time></div></div>`).join('');
 const el=$('list-customers');
 el.innerHTML=`
  <div class="profile-hero">
   ${avatar(p.display_name)}
   <div class="person-main"><div class="profile-name">${esc(p.display_name||'مشتری')}</div>
    <div class="profile-meta">${p.phone?`<bdi class="ltr">${esc(p.phone)}</bdi>`:'شماره تماس ثبت نشده'}${p.mobile_verified?' · موبایل تأییدشده':''}</div></div>
   <div class="person-actions">${phoneLink(p)}</div>
  </div>
  <div class="mini-stats" style="margin-top:0">${advisorPill(p.advisor)}<span class="mini-stat">${fa(p.demands)} تقاضا</span><span class="mini-stat">${fa(p.visits)} بازدید</span><span class="mini-stat">${fa(p.conversations)} مکالمه</span></div>
  <div class="item-actions" style="margin-top:0">
   <button class="btn small ghost" type="button" data-goto="customers"><iconify-icon icon="lucide:arrow-right"></iconify-icon> بازگشت به فهرست</button>
   <button class="btn small" type="button" onclick="openAssignCustomer('${esc(cid)}')"><iconify-icon icon="lucide:user-check"></iconify-icon> ${p.advisor?'تغییر مشاور':'تخصیص مشاور'}</button>
  </div>
  <div class="section-head"><div class="section-title"><iconify-icon icon="lucide:clipboard-list"></iconify-icon> تقاضاهای مشتری</div></div>
  ${demands}
  <div class="section-head"><div class="section-title"><iconify-icon icon="lucide:calendar-range"></iconify-icon> بازدیدها</div></div>
  ${visits}
  <div class="section-head"><div class="section-title"><iconify-icon icon="lucide:building-2"></iconify-icon> فایل‌های معرفی‌شده</div></div>
  ${adsHtml}
  ${feed?`<div class="section-head"><div class="section-title"><iconify-icon icon="lucide:history"></iconify-icon> آخرین فعالیت‌ها</div></div><div class="card">${feed}</div>`:''}
 `;
}
window.openCustomer=openCustomer;

/* ---------- demands ---------- */
function renderDemands(){
 const el=$('list-demands');const mode=S.filter.demands||0;const q=(S.q.demands||'').trim();
 const list=(S.demands||[]).filter(x=>{
  if(mode===1&&!x.has_matching_files)return false;
  if(mode===2&&x.has_matching_files)return false;
  return passesQuery(x,['summary',x=>(x.customer||{}).display_name,x=>(x.customer||{}).phone,x=>(x.advisor||{}).name],q);
 });
 el.innerHTML=list.length?list.map(x=>`<article class="item-card">
   <div class="item-head">${pill('تقاضا','blue','lucide:clipboard-list')}${x.has_matching_files?pill('دارای فایل مناسب','green'):pill('بدون فایل مناسب','orange')}<time>${dtFa(x.updated_at)}</time></div>
   ${personRow(x.customer||{}, {call:true})}
   <p class="demand-line">${esc(x.summary||'تقاضای ثبت‌شده')}</p>
   ${x.suggested_properties&&x.suggested_properties.length?propertyChips(x.suggested_properties):''}
   <div class="mini-stats">${advisorPill(x.advisor)}</div>
   <div class="item-actions"><button class="btn ghost" type="button" onclick="openCustomer('${esc(x.customer_id)}')"><iconify-icon icon="lucide:users"></iconify-icon> مشاهده پرونده مشتری</button></div>
  </article>`).join(''):emptyState('lucide:clipboard-list',(S.demands||[]).length?'تقاضایی با این مشخصات پیدا نشد':'تقاضای ثبت‌شده‌ای نیست','وقتی مشتری نیاز خود را در چت ثبت کند، خلاصهٔ آن به زبان ساده اینجا نمایش داده می‌شود.');
}
async function loadDemands(){const {d}=await api('/api/manager/sections/demands');if(!d||d.failed)return;S.demands=d.items||[];renderDemands()}
LOADERS.demands=loadDemands;

/* ---------- conversations ---------- */
function renderConversations(){
 const el=$('list-conversations');const mode=S.filter.conversations||0;const q=(S.q.conversations||'').trim();
 const list=(S.conversations||[]).filter(c=>{
  if(mode===1&&!c.outcome)return false;
  if(mode===2&&c.outcome)return false;
  return passesQuery(c,['outcome_fa',c=>(c.customer||{}).display_name,c=>(c.customer||{}).phone,c=>(c.advisor||{}).name],q);
 });
 el.innerHTML=list.length?list.map(c=>`<article class="item-card">
   ${personRow(c.customer||{}, {call:false})}
   <div class="item-head" style="margin:10px 0 0">${pill('گفتگو','blue','lucide:messages-square')}${c.outcome_fa?pill(c.outcome_fa,'green'):pill('بدون نتیجه','muted')}<time>${dtFa(c.created_at)}</time></div>
   <div class="mini-stats">${advisorPill(c.advisor)}</div>
   <div class="item-actions"><button class="btn ghost" type="button" onclick="openConv('${esc(c.conversation_id)}')"><iconify-icon icon="lucide:message-square-text"></iconify-icon> مشاهده گفتگو</button></div>
  </article>`).join(''):emptyState('lucide:messages-square',(S.conversations||[]).length?'مکالمه‌ای با این مشخصات پیدا نشد':'مکالمه‌ای ثبت نشده است','گفتگوهای مشتریان با دستیار هوشمند اینجا نمایش داده می‌شود.');
}
async function loadConversations(){const {d}=await api('/api/manager/sections/conversations');if(!d||d.failed)return;S.conversations=d.items||[];renderConversations()}
LOADERS.conversations=loadConversations;

async function openConv(id){
 const {r,d}=await api('/api/manager/conversations/'+encodeURIComponent(id));
 if(!r||!r.ok||!d||!d.ok){toast('تاریخچهٔ این گفتگو در دسترس نیست.',true);return}
 go('conversations',false);
 const c=d.detail||{};
 const cust=c.customer||{};
 const msgs=(c.messages||[]).map(m=>{const isCustomer=m.role==='user';return `<div class="bubble-row ${isCustomer?'customer':'assistant'}"><div><div class="bubble-meta">${isCustomer?'مشتری':'دستیار هوشمند'}</div><div class="bubble">${esc(m.content||'')}</div></div></div>`}).join('');
 const ads=c.suggested_ads||{};
 const adItems=[...(ads.suggested||[]),...(ads.seen||[]),...(ads.liked||[])];
 const visits=(c.visits||[]).map(v=>`<div class="note-row"><div class="note-head">${pill(v.status_fa||'بازدید','blue','lucide:calendar-range')}<time>${dtFa(v.created_at)}</time></div>${propertyBlock(v.property||{})}${v.purchase_timing?`<div class="person-meta" style="margin-top:6px">مهلت خرید مشتری: ${esc(v.purchase_timing)}</div>`:''}</div>`).join('');
 const el=$('list-conversations');
 el.innerHTML=`
  <div class="profile-hero">${avatar(cust.display_name)}<div class="person-main"><div class="profile-name">${esc(cust.display_name||'مشتری')}</div><div class="profile-meta">${dtFa(c.created_at)}${cust.phone?` · <bdi class="ltr">${esc(cust.phone)}</bdi>`:''}</div></div></div>
  <div class="item-actions" style="margin-top:0">
   <button class="btn small ghost" type="button" data-goto="conversations"><iconify-icon icon="lucide:arrow-right"></iconify-icon> بازگشت به فهرست مکالمات</button>
   ${c.customer_id?`<button class="btn small" type="button" onclick="openCustomer('${esc(c.customer_id)}')"><iconify-icon icon="lucide:users"></iconify-icon> پرونده مشتری</button>`:''}
  </div>
  ${c.summary?`<div class="card"><div class="card-head"><h2><iconify-icon icon="lucide:clipboard-list"></iconify-icon> خلاصه تقاضای مشتری</h2></div><p class="demand-line" style="margin:0">${esc(c.summary)}</p></div>`:''}
  <div class="section-head"><div class="section-title"><iconify-icon icon="lucide:messages-square"></iconify-icon> گفتگو</div></div>
  ${msgs||emptyState('lucide:message-square-off','پیامی در این گفتگو ثبت نشده است',c.expired_session?'نشست این گفتگو منقضی شده است.':'')}
  ${visits?`<div class="section-head"><div class="section-title"><iconify-icon icon="lucide:calendar-range"></iconify-icon> بازدیدهای این مشتری</div></div><div class="card">${visits}</div>`:''}
  ${adItems.length?`<div class="section-head"><div class="section-title"><iconify-icon icon="lucide:building-2"></iconify-icon> فایل‌های معرفی‌شده در گفتگو</div></div>${propertyChips(adItems)}`:''}
 `;
}
window.openConv=openConv;

/* ---------- advisor picker / assignment ---------- */
async function openAdvisorPicker(kind,id,title){
 pendingAssign={kind,id};pickValue='';
 openModal(title,'<div id="pickerBody">'+emptyState('lucide:users-2','در حال دریافت مشاوران…')+'</div>');
 const {d}=await api('/api/manager/advisors?q=');
 const body=$('pickerBody');if(!body)return;
 if(!d||!d.items){body.innerHTML=emptyState('lucide:user-x','فهرست مشاوران در دسترس نیست','اتصال سامانه را بررسی کنید.');return}
 const items=d.items.filter(a=>a.status!=='disabled');
 if(!items.length){body.innerHTML=emptyState('lucide:user-x','مشاور فعالی وجود ندارد','ابتدا از بخش مشاوران، مشاور جدید ایجاد کنید.');return}
 body.innerHTML=`
  <div class="field"><label for="advPickSearch">جست‌وجوی مشاور</label><input id="advPickSearch" type="search" placeholder="نام یا شماره موبایل…"></div>
  <div class="pick-list" id="advPickList">${items.map(a=>{const nm=[a.first_name,a.last_name].filter(Boolean).join(' ')||a.username;return `<button type="button" class="pick-item" data-username="${esc(a.username)}" data-search="${esc([nm,a.username,a.mobile].join(' '))}">${avatar(nm)}<span class="pick-main"><span class="pick-name">${esc(nm)}</span><span class="pick-meta ltr">${esc(a.username)}</span></span></button>`}).join('')}</div>
  <button class="btn primary block" type="button" id="pickConfirm" disabled onclick="confirmAdvisorPick()">تأیید تخصیص</button>`;
 const input=$('advPickSearch');
 if(input)input.addEventListener('input',debounce(()=>{const q=norm(input.value).trim();document.querySelectorAll('#advPickList .pick-item').forEach(el=>{el.hidden=!!q&&!norm(el.dataset.search||'').includes(q)})},120));
}
window.openAssignCustomer=id=>openAdvisorPicker('customer',id,'تخصیص مشتری به مشاور');
window.openAssignSale=id=>openAdvisorPicker('sale',id,'تخصیص فایل فروش به مشاور');
window.openAssignVisit=id=>openAdvisorPicker('visit',id,'تخصیص بازدید به مشاور');
window.confirmAdvisorPick=async()=>{
 if(!pendingAssign||!pickValue){toast('مشاور را انتخاب کنید.',true);return}
 const {kind,id}=pendingAssign;
 const url=kind==='customer'?`/api/manager/customers/${encodeURIComponent(id)}/assign`:kind==='sale'?`/api/manager/sales/${encodeURIComponent(id)}/assign`:`/api/manager/visits/${encodeURIComponent(id)}/assign`;
 const {r}=await api(url,{method:'POST',body:JSON.stringify({advisor_username:pickValue})});
 if(r&&r.ok){
  closeModal();
  toast(kind==='customer'?'مشتری به مشاور تخصیص داده شد.':kind==='sale'?'فایل فروش به مشاور تخصیص داده شد.':'بازدید به مشاور تخصیص داده شد.');
  if(kind==='customer'&&S.profileCustomerId===id){openCustomer(id);return}
  refreshCurrent();
 }
};

/* ---------- advisors ---------- */
const balePill=a=>{const s=(a.bale_link||{}).status;return s==='confirmed'?pill('بله متصل','green','lucide:link-2'):s==='expired'?pill('لینک بله منقضی','red','lucide:link-2'):s==='revoked'?pill('اتصال بله لغوشده','muted','lucide:link-2'):pill('در انتظار اتصال بله','orange','lucide:link-2')};
function advisorCard(a){
 const name=[a.first_name,a.last_name].filter(Boolean).join(' ')||a.username;
 const st=a.status||'';
 const tone=st==='active'?'green':st==='disabled'?'red':'orange';
 const confirmed=(a.bale_link||{}).status==='confirmed';
 return `<article class="item-card">
  <div class="person-row">${avatar(name)}<div class="person-main"><div class="person-name">${esc(name)}</div><div class="person-meta"><bdi class="ltr">${esc(a.mobile||a.username||'')}</bdi>${a.username&&a.mobile?` · نام کاربری: <bdi class="ltr">${esc(a.username)}</bdi>`:''}</div></div></div>
  <div class="mini-stats">${pill(ADVISOR_STATUS[st]||st,tone)}${balePill(a)}</div>
  <div class="item-actions">
   <button class="btn small" type="button" onclick="openAdvisorEdit(${Number(a.id)})"><iconify-icon icon="lucide:user-cog"></iconify-icon> ویرایش</button>
   ${confirmed?`<button class="btn small ghost" type="button" onclick="revokeBaleLink(${Number(a.id)})">لغو اتصال بله</button>`:`<button class="btn small ghost" type="button" onclick="copyBaleLink(${Number(a.id)})">لینک اتصال بله</button>`}
  </div>
  <details class="adv-more"><summary>سایر عملیات</summary><div class="adv-more-body">
   <button class="btn small ghost" type="button" onclick="advAct(${Number(a.id)},'status',{enabled:${st==='disabled'?'true':'false'}})">${st==='disabled'?'فعال‌سازی حساب':'غیرفعال‌سازی حساب'}</button>
   <button class="btn small ghost" type="button" onclick="advAct(${Number(a.id)},'resend-invite',{})">ارسال مجدد دعوت‌نامه</button>
   <button class="btn small ghost" type="button" onclick="advAct(${Number(a.id)},'password-reset',{})">بازیابی رمز عبور</button>
   <button class="btn small ghost" type="button" onclick="advAct(${Number(a.id)},'revoke-sessions',{})">لغو نشست‌های فعال</button>
  </div></details>
 </article>`;
}
async function loadAdvisors(){
 const {d}=await api('/api/manager/advisors?q='+encodeURIComponent(($('aq')||{}).value||''));
 if(!d||d.failed)return;
 S.advisors=d.items||[];
 $('advBody').innerHTML=S.advisors.length?S.advisors.map(advisorCard).join(''):
  emptyState('lucide:users','مشاوری ثبت نشده است','با دکمه «مشاور جدید» اولین مشاور را ایجاد کنید.');
}
LOADERS.advisors=loadAdvisors;
function showCredentials(title,username,password){
 S.cred={username,password};
 openModal(title,`
  <div class="cred-box">
   <div class="cred-row"><span class="k">نام کاربری</span><span class="v">${esc(username)}</span></div>
   <div class="cred-row"><span class="k">رمز عبور</span><span class="v">${esc(password)}</span></div>
  </div>
  <p class="person-meta">این اطلاعات فقط یک بار نمایش داده می‌شود؛ آن را برای مشاور ارسال کنید تا پس از اولین ورود، رمز خود را تغییر دهد.</p>
  <div class="form-actions"><button class="btn primary" type="button" onclick="copyCreds()"><iconify-icon icon="lucide:save"></iconify-icon> کپی اطلاعات ورود</button><button class="btn ghost" type="button" data-close-modal>بستن</button></div>`);
}
window.copyCreds=async()=>{
 if(!S.cred)return;
 try{await navigator.clipboard.writeText(S.cred.username+' / '+S.cred.password);toast('اطلاعات ورود کپی شد.')}catch(e){toast('کپی نشد؛ اطلاعات را دستی یادداشت کنید.',true)}
};
window.copyBaleLink=async id=>{
 if(!confirm('لینک اتصال جدید ساخته شود؟ لینک قبلی نامعتبر می‌شود.'))return;
 const {r,d}=await api(`/api/manager/advisors/${id}/bale-link/regenerate`,{method:'POST',body:JSON.stringify({})});
 if(r&&r.ok&&d.bale_invite_link){
  try{await navigator.clipboard.writeText(d.bale_invite_link);toast('لینک اتصال بله کپی شد؛ آن را برای مشاور ارسال کنید.')}
  catch(e){openModal('لینک اتصال بله',`<p class="person-meta">این لینک را برای مشاور ارسال کنید:</p><div class="cred-row" style="margin:10px 0"><span class="v">${esc(d.bale_invite_link)}</span></div><button class="btn primary block" type="button" data-close-modal>بستن</button>`)}
 }else if(r&&!r.ok){/* api() already toasted the reason */}
 loadAdvisors();
};
window.revokeBaleLink=async id=>{
 if(!confirm('اتصال بلهٔ این مشاور لغو شود؟'))return;
 const {r}=await api(`/api/manager/advisors/${id}/bale-link/revoke`,{method:'POST',body:JSON.stringify({})});
 if(r&&r.ok){toast('اتصال بله لغو شد.');loadAdvisors()}
};
window.advAct=async(id,path,body)=>{
 const action={'password-reset':'بازنشانی رمز عبور','revoke-sessions':'لغو نشست‌های فعال','resend-invite':'ارسال مجدد دعوت‌نامه',status:body.enabled?'فعال‌سازی حساب':'غیرفعال‌سازی حساب'}[path];
 if(action&&!confirm(action+' این مشاور انجام شود؟'))return;
 const {r,d}=await api(`/api/manager/advisors/${id}/${path}`,{method:'POST',body:JSON.stringify(body)});
 if(r&&r.ok){
  if(d&&d.initial_password){showCredentials('اطلاعات ورود جدید',d.initial_username||'',d.initial_password)}
  else toast('انجام شد.');
 }
 loadAdvisors();
};
window.openAdvisorEdit=id=>{
 const a=(S.advisors||[]).find(x=>Number(x.id)===Number(id));if(!a)return;
 openModal('ویرایش مشاور',`
  <form id="advisorEditForm">
   <div class="form-row">
    <div class="field"><label for="aeFirst">نام</label><input id="aeFirst" value="${esc(a.first_name||'')}" autocomplete="off"></div>
    <div class="field"><label for="aeLast">نام خانوادگی</label><input id="aeLast" value="${esc(a.last_name||'')}" autocomplete="off"></div>
   </div>
   <div class="field"><label for="aeMobile">شماره موبایل</label><input id="aeMobile" inputmode="tel" value="${esc(a.mobile||'')}" autocomplete="off"></div>
   <div class="form-actions"><button class="btn primary" type="submit"><iconify-icon icon="lucide:save"></iconify-icon> ذخیره تغییرات</button><button class="btn ghost" type="button" data-close-modal>انصراف</button></div>
  </form>`);
 const form=$('advisorEditForm');
 if(form)form.onsubmit=async e=>{
  e.preventDefault();
  const first_name=($('aeFirst').value||'').trim(),last_name=($('aeLast').value||'').trim(),mobile=($('aeMobile').value||'').trim();
  if(!first_name||!last_name||!mobile){toast('نام، نام خانوادگی و شماره موبایل را کامل کنید.',true);return}
  const {r}=await api(`/api/manager/advisors/${id}`,{method:'PUT',body:JSON.stringify({first_name,last_name,mobile})});
  if(r&&r.ok){closeModal();toast('اطلاعات مشاور ذخیره شد.');loadAdvisors()}
 };
};
function openAdvisorCreate(){
 openModal('مشاور جدید',`
  <form id="advisorCreateForm">
   <div class="form-row">
    <div class="field"><label for="acFirst">نام</label><input id="acFirst" name="first_name" autocomplete="off"></div>
    <div class="field"><label for="acLast">نام خانوادگی</label><input id="acLast" name="last_name" autocomplete="off"></div>
   </div>
   <div class="field"><label for="acMobile">شماره موبایل</label><input id="acMobile" name="mobile" inputmode="tel" placeholder="09…" autocomplete="off"></div>
   <div class="field"><label for="acUser">نام کاربری <span class="hint">(اختیاری؛ خالی بگذارید تا خودکار ساخته شود)</span></label><input id="acUser" name="username" dir="ltr" autocomplete="off"></div>
   <div class="form-actions"><button class="btn primary" type="submit"><iconify-icon icon="lucide:user-check"></iconify-icon> ایجاد مشاور و ارسال دعوت‌نامه</button><button class="btn ghost" type="button" data-close-modal>انصراف</button></div>
  </form>`);
 const form=$('advisorCreateForm');
 if(form)form.onsubmit=async e=>{
  e.preventDefault();
  const data=Object.fromEntries(new FormData(e.target));
  if(!String(data.first_name||'').trim()||!String(data.last_name||'').trim()||!String(data.mobile||'').trim()){toast('نام، نام خانوادگی و شماره موبایل را کامل کنید.',true);return}
  const {r,d}=await api('/api/manager/advisors',{method:'POST',body:JSON.stringify(data)});
  if(r&&r.ok){
   const link=d&&d.bale_invite_link;
   if(d&&d.initial_password){showCredentials('اطلاعات ورود مشاور جدید',d.initial_username||'',d.initial_password)}
   else{closeModal();toast('حساب مشاور ایجاد شد.')}
   if(link&&link!=='https://ble.ir/?start=aicrm_'){
    try{await navigator.clipboard.writeText(link);toast('لینک اتصال بله کپی شد؛ آن را برای مشاور ارسال کنید.')}catch(err){}
   }
   loadAdvisors();
  }
 };
}

/* ---------- tasks ---------- */
function renderTasks(){
 const el=$('list-tasks');const mode=S.filter.tasks||0;const q=(S.q.tasks||'').trim();
 const t0=todayStart(),now=nowSec();
 const list=(S.tasks||[]).filter(t=>{
  const nf=Number(t.next_followup_at||0);
  if(mode===1&&!(nf>=t0&&nf<t0+86400))return false;
  if(mode===2&&!(nf&&nf<now))return false;
  return passesQuery(t,['advisor_name','customer_label','kind_fa'],q);
 });
 el.innerHTML=list.length?list.map(t=>{
  const overdue=t.next_followup_at&&t.next_followup_at<now;
  return `<article class="note-card">
   <div class="note-head">${pill(t.kind_fa||'یادداشت','blue','lucide:sticky-note')}<time>${t.next_followup_at?whenFa(t.next_followup_at):'بدون زمان'}</time></div>
   <div class="person-name" style="margin-top:8px">${esc(t.customer_label||'بدون مشتری')}</div>
   <div class="mini-stats">${pill('مشاور: '+(t.advisor_name||'—'),'purple','lucide:user-check')}${overdue?pill('سررسید گذشته','red','lucide:alarm-clock'):''}</div>
  </article>`;
 }).join(''):emptyState('lucide:check-square',(S.tasks||[]).length?'پیگیری‌ای با این مشخصات پیدا نشد':'پیگیری زمان‌داری ثبت نشده است','پیگیری‌هایی که مشاوران برای مشتریان زمان‌بندی کنند اینجا نمایش داده می‌شود.');
}
async function loadTasks(){const {d}=await api('/api/manager/sections/tasks');if(!d||d.failed)return;S.tasks=d.items||[];renderTasks()}
LOADERS.tasks=loadTasks;

/* ---------- ads ---------- */
function renderAds(){
 const el=$('list-ads');const q=(S.q.ads||'').trim();
 const list=(S.ads||[]).filter(a=>passesQuery(a,['note',a=>(a.customer||{}).display_name,(a.property||{}).title,(a.property||{}).area,a=>(a.advisor||{}).name],q));
 el.innerHTML=list.length?list.map(a=>`<article class="item-card">
   <div class="item-head">${pill('آگهی اشتراکی','purple','lucide:send')}<time>${dtFa(a.created_at)}</time></div>
   ${propertyBlock(a.property||{})}
   <div class="item-head" style="margin:10px 0 0">${personRow(a.customer||{}, {call:false})}</div>
   <div class="mini-stats">${advisorPill(a.advisor)}</div>
   ${a.note?`<p class="manager-note">${esc(a.note)}</p>`:''}
  </article>`).join(''):emptyState('lucide:building-2',(S.ads||[]).length?'آگهی‌ای با این مشخصات پیدا نشد':'آگهی اشتراکی ثبت نشده است','آگهی‌هایی که مشاوران برای مشتریان می‌فرستند اینجا نمایش داده می‌شود.');
}
async function loadAds(){const {d}=await api('/api/manager/sections/ads');if(!d||d.failed)return;S.ads=d.items||[];renderAds()}
LOADERS.ads=loadAds;

/* ---------- campaigns ---------- */
LOADERS.campaigns=function(){
 const el=$('list-campaigns');if(!el)return;
 if(!window.AIChatCampaigns){el.innerHTML=emptyState('lucide:megaphone','ماژول کمپین بارگذاری نشد.');return}
 window.AIChatCampaigns.mount(el,{apiPrefix:'/api/manager/campaigns',request:api,toast:toast,esc:esc,fa:fa,dt:dtFa,showCreators:false});
};

/* ---------- reports ---------- */
const barRow=(label,count,total)=>`<div class="bar-row"><span class="bar-label">${esc(label)}</span><span class="bar-track"><span class="bar-fill" style="width:${Math.round(Number(count||0)*100/Math.max(1,total))}%"></span></span><span class="bar-val">${fa(count)}</span></div>`;
async function loadReports(){
 const {d}=await api('/api/manager/sections/reports');if(!d||d.failed)return;
 const el=$('list-reports');
 if(!d.ok){el.innerHTML=emptyState('lucide:pie-chart','گزارش در دسترس نیست');return}
 const total=Math.max(1,Number(d.visits_total||0));
 const vbars=(d.visit_breakdown||[]).length?d.visit_breakdown.map(b=>barRow(b.label,b.count,total)).join(''):emptyState('lucide:calendar-x','هنوز بازدیدی ثبت نشده است');
 const stTotal=Math.max(1,Number(d.sales_total||0));
 const sbars=(d.sales_stage_breakdown||[]).length?d.sales_stage_breakdown.map(b=>barRow(b.label,b.count,stTotal)).join(''):emptyState('lucide:house','هنوز فایل فروشی ثبت نشده است');
 const advs=(d.advisors||[]).map(a=>`<div class="advisor-stat">${avatar(a.name)}<div class="advisor-stat-main"><div class="advisor-stat-name">${esc(a.name)}</div><div class="mini-stats"><span class="mini-stat">${fa(a.sales_total)} فایل فروش</span><span class="mini-stat">${fa(a.visits_total)} بازدید</span><span class="mini-stat">${fa(a.customers)} مشتری</span></div></div></div>`).join('')||emptyState('lucide:users','مشاوری برای گزارش وجود ندارد');
 const rows=[['مشتریان',d.customers],['مشتریان بدون مشاور',d.unassigned_customers],['تقاضاهای ثبت‌شده',d.demands],['تقاضاهای بدون فایل مناسب',d.without_files],['مکالمات',d.open_conversations],['بازدید در انتظار اقدام',d.visits_pending],['بازدید زمان‌بندی‌شده',d.visits_scheduled],['بازدید لغوشده',d.visits_cancelled],['بازدید بدون نتیجه',d.visits_no_result],['فایل‌های فروش (کل)',d.sales_total],['فایل فروش در انتظار تخصیص',d.sales_pending],['فایل فروش معامله‌شده',d.sales_won]];
 el.innerHTML=`
  <div class="report-hero">
   <div class="report-big"><div class="v">${fa(d.visits_total||0)}</div><div class="l">کل بازدیدها</div></div>
   <div class="report-big"><div class="v green">${fa(d.visits_completed||0)}</div><div class="l">بازدید انجام‌شده</div></div>
   <div class="report-big"><div class="v blue">${fa(d.visit_conversion_rate||0)}٪</div><div class="l">نرخ تبدیل بازدید</div></div>
   <div class="report-big"><div class="v">${fa(d.sales_active||0)}</div><div class="l">فایل فروش در جریان</div></div>
  </div>
  <div class="card"><div class="card-head"><h2><iconify-icon icon="lucide:bar-chart-3"></iconify-icon> وضعیت بازدیدها</h2></div>${vbars}</div>
  <div class="card"><div class="card-head"><h2><iconify-icon icon="lucide:house"></iconify-icon> وضعیت فایل‌های فروش</h2></div>${sbars}</div>
  <div class="card"><div class="card-head"><h2><iconify-icon icon="lucide:users"></iconify-icon> عملکرد مشاوران</h2></div>${advs}</div>
  <div class="info-list">${rows.map(([k,v])=>`<div class="info-row"><span class="k">${esc(k)}</span><span class="v">${fa(v||0)}</span></div>`).join('')}</div>`;
}
LOADERS.reports=loadReports;

/* ---------- notifications ---------- */
async function loadNotifications(){
 const {d}=await api('/api/manager/notifications');if(!d||d.failed)return;
 S.notifs=d.items||[];setNotifDot(d.unread);
 const el=$('list-notifications');
 el.innerHTML=S.notifs.length?S.notifs.map(n=>{
  const [icon,tone]=NOTIF_META[n.kind]||['lucide:bell','blue'];const unread=!n.read_at;
  const target=String(n.link_path||'').replace(/^#?\/*/,'');
  return `<article class="note-card notif-card${unread?' unread':''}">
   <div class="person-row"><span class="notif-icon ic-${tone}"><iconify-icon icon="${icon}"></iconify-icon></span>
    <div class="person-main"><div class="note-head">${pill(notifLabel(n.kind),tone)}${unread?pill('جدید','green'):''}<time>${dtFa(n.created_at)}</time></div>
     <div class="notif-title">${esc(n.title)}</div><div class="notif-body">${esc(n.body)}</div></div></div>
   ${(target||unread)?`<div class="item-actions">${target?`<button class="btn small" type="button" data-goto="${esc(target)}">مشاهده</button>`:''}${unread?`<button class="btn small ghost" type="button" onclick="notifRead(${Number(n.id)})">علامت خوانده‌شدن</button>`:''}</div>`:''}
  </article>`;
 }).join(''):emptyState('lucide:inbox','اعلان جدیدی ندارید','رویدادهای تازهٔ سامانه اینجا نمایش داده می‌شود.');
}
LOADERS.notifications=loadNotifications;
window.notifRead=async id=>{const {r}=await api('/api/manager/notifications/'+Number(id)+'/read',{method:'POST'});if(r&&r.ok){toast('اعلان خوانده شد.');loadNotifications()}};
window.notifReadAll=async()=>{const {r}=await api('/api/manager/notifications/read-all',{method:'POST'});if(r&&r.ok){toast('همه اعلان‌ها خوانده شدند.');loadNotifications()}};

/* ---------- settings + reporter ---------- */
async function reporterSettingsHtml(){
 const {d}=await api('/api/manager/reporter/settings');if(!d||!d.ok)return'';
 const kinds=Object.entries(d.kinds||{}).map(([k,v])=>`<label class="check-row"><input type="checkbox" data-kind="${esc(k)}" ${v?'checked':''}> ${esc((d.kind_labels||{})[k]||k)}</label>`).join('');
 return `<div class="card"><div class="card-head"><h2><iconify-icon icon="lucide:bell-ring"></iconify-icon> گزارشگر و اعلان‌ها</h2></div>
  <div class="info-list" style="margin-bottom:10px">
   <div class="info-row"><span class="k">توکن بات گزارشگر</span><span class="v">${d.token_configured?'تنظیم شده':'تنظیم نشده'}</span></div>
   <div class="info-row"><span class="k">گیرندگان مدیر</span><span class="v">${d.manager_recipients_configured?'تنظیم شده':'تنظیم نشده'}</span></div>
  </div>
  <div class="field"><label>انواع اعلان</label>${kinds}</div>
  <div class="field"><label for="repDaily">ساعت گزارش روزانه</label><input id="repDaily" type="time" value="${esc(d.daily_time||'08:00')}" dir="ltr"></div>
  <div class="form-actions"><button class="btn small" type="button" onclick="saveReporterSettings()"><iconify-icon icon="lucide:save"></iconify-icon> ذخیره تنظیمات اعلان</button><button class="btn small ghost" type="button" onclick="flushReporter()">ارسال اعلان‌های در صف</button></div>
  <p class="person-meta" style="margin-top:8px">توکن و گیرندگان بات از تنظیمات سرور خوانده می‌شوند و از پنل قابل مشاهده یا تغییر نیستند.</p>
 </div>`;
}
window.saveReporterSettings=async()=>{
 const kinds={};document.querySelectorAll('[data-kind]').forEach(c=>kinds[c.dataset.kind]=c.checked);
 const {r}=await api('/api/manager/reporter/settings',{method:'POST',body:JSON.stringify({kinds,daily_time:($('repDaily')||{}).value||''})});
 if(r&&r.ok){toast('تنظیمات اعلان ذخیره شد.');LOADERS.settings()}
};
window.flushReporter=async()=>{
 if(!confirm('اعلان‌های در انتظار ارسال شوند؟'))return;
 const {r,d}=await api('/api/manager/reporter/flush',{method:'POST'});
 if(r&&r.ok)toast('ارسال: '+fa(d.sent||0)+' موفق، '+fa(d.failed||0)+' ناموفق',Number(d.failed)>0);
};
LOADERS.settings=async()=>{
 const el=$('setBody');
 const {d}=await api('/api/manager/settings');if(!d||d.failed)return;
 if(!d.ok){el.innerHTML=emptyState('lucide:settings','تنظیمات در دسترس نیست');return}
 const rows=Object.entries(d.settings||{}).map(([k,v])=>`<div class="info-row"><span class="k">${esc(k)}</span><span class="v">${esc(v)}</span></div>`).join('');
 el.innerHTML=`<div class="info-list">${rows}</div>`+await reporterSettingsHtml();
};

/* ---------- theme (dark / light) ---------- */
const THEME_KEY='advisor24-panel-theme-v1';
function applyTheme(theme,save){
 const light=theme==='light';
 document.documentElement.dataset.theme=light?'light':'dark';
 document.documentElement.style.colorScheme=light?'light':'dark';
 const meta=document.querySelector('meta[name="theme-color"]');
 if(meta)meta.setAttribute('content',light?'#F2F4F8':'#09090B');
 const btn=$('themeBtn');
 if(btn){
  const ic=btn.querySelector('iconify-icon');if(ic)ic.setAttribute('icon',light?'lucide:moon':'lucide:sun');
  const lbl=light?'تغییر به تم تاریک':'تغییر به تم روشن';btn.setAttribute('aria-label',lbl);btn.title=lbl;
 }
 const tg=$('themeToggle');
 if(tg){
  tg.setAttribute('aria-checked',light?'true':'false');
  const l=$('themeToggleLabel');if(l)l.textContent=light?'تم روشن':'تم تاریک';
 }
 if(save){try{localStorage.setItem(THEME_KEY,light?'light':'dark')}catch(e){}}
}
function toggleTheme(){applyTheme(document.documentElement.dataset.theme==='light'?'dark':'light',true)}

/* ---------- logout & events ---------- */
async function logout(){const {r}=await api('/api/auth/logout',{method:'POST'});if(r&&r.ok)location.replace('/login')}
function bindEvents(){
 document.addEventListener('click',e=>{
  const pageBtn=e.target.closest('[data-page]');
  if(pageBtn){go(pageBtn.dataset.page);return}
  const goto=e.target.closest('[data-goto]');
  if(goto){go(goto.dataset.goto);return}
  const chip=e.target.closest('.chips [data-index]');
  if(chip){
   const group=chip.closest('[data-filters]');const key=group.dataset.filters;
   S.filter[key]=Number(chip.dataset.index||0);
   group.querySelectorAll('.chip').forEach(c=>c.classList.toggle('active',c===chip));
   if(key==='visits'){const f=$('visitDateWrap')&&$('visitDateWrap').querySelector('[data-jp]');if(f)clearJp(f)}
   renderCurrent();
   return;
  }
  const pick=e.target.closest('.pick-item');
  if(pick){
   pickValue=pick.dataset.username||'';
   document.querySelectorAll('.pick-item').forEach(el=>el.classList.toggle('selected',el===pick));
   const ok=$('pickConfirm');if(ok)ok.disabled=!pickValue;
   return;
  }
  const jpToggle=e.target.closest('[data-jp-toggle]');
  if(jpToggle){toggleJp(jpToggle.closest('[data-jp]'));return}
  const jpClear=e.target.closest('[data-jp-clear]');
  if(jpClear){clearJp(jpClear.closest('[data-jp]'));return}
  const jpNavBtn=e.target.closest('[data-jp-nav]');
  if(jpNavBtn){jpNav(jpNavBtn.closest('[data-jp]'),jpNavBtn.dataset.jpNav,Number(jpNavBtn.dataset.jpDir));return}
  const jpDay=e.target.closest('[data-jp-day]');
  if(jpDay){const f=jpDay.closest('[data-jp]');if(f&&f._jp){f._jp.jd=Number(jpDay.dataset.jpDay);renderJpPanel(f)}return}
  const jpQuick=e.target.closest('[data-jp-quick]');
  if(jpQuick){jpQuickSet(jpQuick.closest('[data-jp]'),jpQuick.dataset.jpQuick);return}
  const jpOk=e.target.closest('[data-jp-ok]');
  if(jpOk){commitJp(jpOk.closest('[data-jp]'));return}
  if(e.target.closest('[data-close-sheet]')||e.target===$('menuSheet')){closeMenu();return}
  if(e.target.closest('[data-close-modal]')||e.target===$('modal')){closeModal();return}
  if(e.target.closest('[data-refresh]')){openPanelPage(currentPage);return}
 });
 document.addEventListener('change',e=>{
  const h=e.target.closest('[data-jp-hour]');
  if(h){const f=h.closest('[data-jp]');if(f&&f._jp)f._jp.hh=Number(h.value);return}
  const m=e.target.closest('[data-jp-min]');
  if(m){const f=m.closest('[data-jp]');if(f&&f._jp)f._jp.mm=Number(m.value);return}
 });
 document.addEventListener('keydown',e=>{
  if(e.key==='Escape'){closeMenu();closeModal()}
  if((e.key==='Enter'||e.key===' ')&&e.target.classList&&e.target.classList.contains('customer-card')){e.preventDefault();e.target.click()}
 });
 const searchMap={visitQ:'visits',saleQ:'sales',custQ:'customers',convQ:'conversations',demandQ:'demands',taskQ:'tasks',adQ:'ads'};
 Object.entries(searchMap).forEach(([id,key])=>{
  const input=$(id);if(!input)return;
  input.addEventListener('input',debounce(()=>{S.q[key]=input.value;if(currentPage===key)renderCurrent()},140));
 });
 bindPanelSearch($('aq'),'advisors',loadAdvisors);
 $('notifBtn').onclick=()=>go('notifications');
 $('menuBtn').onclick=openMenu;
 $('newAdvisorBtn').onclick=openAdvisorCreate;
 $('logoutBtn').onclick=logout;
 const lb=$('logoutBtnSide');if(lb)lb.onclick=logout;
 const tb=$('themeBtn');if(tb)tb.onclick=toggleTheme;
 const tt=$('themeToggle');if(tt)tt.onclick=toggleTheme;
}

renderNav();
$('visitDateWrap').innerHTML=jalaliField('visitDate','فیلتر تاریخ بازدید','visits');
bindEvents();
applyTheme(document.documentElement.dataset.theme==='light'?'light':'dark',false);
try{$('todayLabel').textContent=jLongDate(new Date(),true)}catch(e){}
go(PAGES.some(p=>p.key===location.hash.slice(1))?location.hash.slice(1):'overview');
