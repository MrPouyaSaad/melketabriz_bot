/* Advisor panel — mobile-first, simplified and human readable.
   Advisors never see raw database ids/codes: every card renders Persian
   labels and friendly names produced by the advisor view layer. */
const $=id=>document.getElementById(id);
const csrf=(document.cookie.split('; ').find(c=>c.startsWith('aiccrm_advisor_csrf='))||'').split('=')[1]||'';
const H={'Content-Type':'application/json','X-CSRF-Token':decodeURIComponent(csrf)};
const fa=n=>Number(n||0).toLocaleString('fa-IR');
const TRANSACTION_FA={buy:'خرید',rent:'اجاره',sale:'فروش',mortgage:'رهن',pre_sale:'پیش‌فروش',rent_to_own:'اجاره به شرط تملیک'};
const PROPERTY_TYPE_FA={apartment:'آپارتمان',villa:'ویلا',house:'خانه ویلایی',land:'زمین',shop:'مغازه',store:'مغازه',office:'دفتر کار',warehouse:'انبار',suite:'سوئیت',garden_villa:'ویلایی',residential:'مسکونی',commercial:'تجاری',pre_sale:'پیش‌فروش',penthouse:'پنت‌هاوس',building:'ساختمان'};
function toman(v){const n=Number(v||0);if(!isFinite(n)||n<=0)return '';if(n>=1e9)return (n/1e9).toLocaleString('fa-IR',{maximumFractionDigits:2})+' میلیارد تومان';if(n>=1e6)return (n/1e6).toLocaleString('fa-IR',{maximumFractionDigits:1})+' میلیون تومان';return n.toLocaleString('fa-IR')+' تومان'}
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
 {key:'dashboard',label:'داشبورد',short:'خانه',icon:'lucide:house',group:'اصلی',nav:true},
 {key:'visits',label:'بازدیدهای من',short:'بازدیدها',icon:'lucide:calendar-range',group:'کارهای من',nav:true},
 {key:'sales',label:'فایل‌های فروش من',short:'فروش',icon:'lucide:house',group:'کارهای من',nav:true},
 {key:'customers',label:'مشتریان من',short:'مشتریان',icon:'lucide:users',group:'کارهای من',nav:true},
 {key:'tasks',label:'وظایف و پیگیری',short:'وظایف',icon:'lucide:check-square',group:'کارهای من',nav:true},
 {key:'notifications',label:'اعلان‌ها',icon:'lucide:bell',group:'اصلی'},
 {key:'conversations',label:'مکالمات مشتریان',icon:'lucide:messages-square',group:'مشتریان'},
 {key:'demands',label:'تقاضاها',icon:'lucide:clipboard-list',group:'مشتریان'},
 {key:'ads',label:'آگهی‌های اشتراکی',icon:'lucide:building-2',group:'ابزارها'},
 {key:'report',label:'گزارش عملکرد',icon:'lucide:pie-chart',group:'ابزارها'},
 {key:'profile',label:'پروفایل من',icon:'lucide:circle-user-round',group:'ابزارها'},
];
const LOADERS={};
let currentPage='dashboard';
const S={me:null,dash:null,customers:[],visits:[],sales:[],demands:[],conversations:[],ads:[],notes:[],notifs:[],
 filter:{visits:0,sales:0,customers:0,conversations:0,demands:0,tasks:0},q:{},profileVisits:[],profileCustomerId:null};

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
 if(opts.code&&c.customer_code)meta.push(`کد مشتری: ${esc(c.customer_code)}`);
 return `<div class="person-row">${avatar(name)}<div class="person-main"><div class="person-name">${esc(name)}</div><div class="person-meta">${meta.join(' · ')}</div></div>${opts.call===false?'':`<div class="person-actions">${phoneLink(c)}</div>`}</div>`;
}
function propertyBlock(p,opts={}){
 if(!p)return '';
 const meta=[];
 if(p.area)meta.push(`<span><iconify-icon icon="lucide:map-pin"></iconify-icon>${esc(p.area)}</span>`);
 if(p.space_text)meta.push(`<span>${esc(p.space_text)}</span>`);
 if(p.rooms_text)meta.push(`<span>${esc(p.rooms_text)} اتاق</span>`);
 if(p.floor_text)meta.push(`<span>طبقه ${esc(p.floor_text)}</span>`);
 if(p.build_type)meta.push(`<span>${esc(p.build_type)}</span>`);
 if(!opts.priceBig&&p.price_text)meta.push(`<span class="price-text">${esc(p.price_text)}</span>`);
 return `<div class="property-box"><div class="prop-title">${esc(p.title||'فایل ملکی')}</div>${opts.priceBig?`<div class="price-big">${esc(p.price_text||'')}</div>`:''}${meta.length?`<div class="prop-meta">${meta.join('')}</div>`:''}</div>`;
}
/* every property of a visit (a visit may cover several files) */
function visitProperties(v){
 const list=Array.isArray(v&&v.properties)?v.properties.filter(Boolean):[];
 if(!list.length){
  if(!(v&&v.property_title))return '';
  return propertyBlock({title:v.property_title,area:v.property_area,price_text:v.property_price_text});
 }
 if(list.length===1){
  const p=list[0];
  return propertyBlock({title:p.title||v.property_title,area:p.area||v.property_area,
   price_text:p.price_text||v.property_price_text,space_text:p.space_text,
   rooms_text:p.rooms_text,floor_text:p.floor_text,build_type:p.build_type});
 }
 return `<div class="sub-block"><div class="sub-title">${fa(list.length)} فایل برای بازدید</div>${list.map(p=>propertyBlock(p)).join('')}</div>`;
}
function propertyChips(items){
 if(!items||!items.length)return '';
 return `<div class="spec-chips">${items.map(it=>{const pr=(it&&it.property)||it||{};const bits=[pr.title||'فایل ملکی'];if(pr.area)bits.push(pr.area);if(pr.price_text)bits.push(pr.price_text);return `<span class="spec-chip">${esc(bits.join(' · '))}</span>`}).join('')}</div>`;
}

/* ---------- navigation ---------- */
function renderNav(){
 const groups=[];
 PAGES.forEach(p=>{const g=groups.find(x=>x.name===p.group);if(g)g.items.push(p);else groups.push({name:p.group,items:[p]})});
 $('nav').innerHTML=groups.map(g=>`<div class="nav-group"><div class="nav-group-title">${esc(g.name)}</div>${g.items.map(p=>`<button type="button" data-page="${p.key}"><iconify-icon icon="${p.icon}"></iconify-icon>${esc(p.label)}</button>`).join('')}</div>`).join('');
 $('bottomNav').innerHTML=PAGES.filter(p=>p.nav).map(p=>`<button type="button" data-page="${p.key}"><iconify-icon icon="${p.icon}"></iconify-icon>${esc(p.short||p.label)}</button>`).join('');
 $('menuSheetBody').innerHTML=groups.map(g=>`<div class="menu-group-title">${esc(g.name)}</div><div class="menu-list">${g.items.map(p=>`<button type="button" class="menu-item" data-page="${p.key}"><iconify-icon icon="${p.icon}"></iconify-icon>${esc(p.label)}</button>`).join('')}</div>`).join('');
}
function go(k,load=true){
 if(!PAGES.some(p=>p.key===k))k='dashboard';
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
function openModal(title,html){$('modalTitle').textContent=title;$('modalBody').innerHTML=html;$('modal').hidden=false;$('modalBody').querySelectorAll('[data-jp]').forEach(jpInit);const f=$('modalBody').querySelector('input:not([type=hidden]),select,textarea');if(f)setTimeout(()=>{try{f.focus({preventScroll:true})}catch(e){}},60)}
function closeModal(){$('modal').hidden=true}

/* ---------- jalali date-time picker ---------- */
function jalaliField(id,placeholder){
 return `<div class="jp" data-jp="${esc(id)}" data-jp-placeholder="${esc(placeholder)}">
  <div class="jp-row">
   <button type="button" class="jp-display" data-jp-toggle aria-label="${esc(placeholder)}"><iconify-icon icon="lucide:calendar-clock"></iconify-icon><span class="jp-text" data-jp-text>${esc(placeholder)}</span></button>
   <button type="button" class="jp-clear" data-jp-clear aria-label="پاک کردن زمان"><span aria-hidden="true" class="x-mark">×</span></button>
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
}
function commitJp(field){
 if(!field)return;const st=field._jp;if(!st)return;
 const d=j2g(st.jy,st.jm,st.jd);d.setHours(st.hh,st.mm,0,0);
 const ts=Math.floor(d.getTime()/1000);
 const input=field.querySelector('input[type=hidden]');if(input)input.value=String(ts);
 const txt=field.querySelector('[data-jp-text]');if(txt)txt.textContent=jpText(ts);
 field.classList.add('has-value');st.hasValue=true;
 const panel=field.querySelector('[data-jp-panel]');if(panel)panel.hidden=true;
}

/* ---------- filters ---------- */
function passesQuery(row,fields,q){
 const needle=norm(q).trim();if(!needle)return true;
 return norm(fields.map(f=>typeof f==='function'?f(row):row[f]||'').join(' ')).includes(needle);
}
function renderCurrent(){const map={visits:renderVisits,sales:renderSales,customers:renderCustomers,conversations:renderConversations,demands:renderDemands,tasks:renderTasks,ads:renderAds};const fn=map[currentPage];if(fn)fn()}
function refreshCurrent(){
 if(currentPage==='customers'&&S.profileCustomerId){openMyCustomer(S.profileCustomerId);return}
 openPanelPage(currentPage);
}

/* ---------- dashboard ---------- */
const VISIT_STATUS_FA={pending_assignment:'در انتظار تخصیص',pending:'در انتظار بررسی',assigned:'در انتظار بازدید',scheduled:'زمان‌بندی‌شده',completed:'انجام‌شده',cancelled:'لغوشده',no_result:'بدون نتیجه',rejected:'ردشده',failed:'ناموفق',expired:'منقضی'};
const VISIT_TONE={assigned:'blue',scheduled:'blue',pending:'orange',pending_assignment:'orange',completed:'green',cancelled:'muted',no_result:'muted',rejected:'red',failed:'red',expired:'muted'};
const visitStatusFa=v=>VISIT_STATUS_FA[String(v&&v.status||'').toLowerCase()]||(v&&v.status_fa)||'در انتظار بررسی';
const NOTE_TONE={note:'blue',call_result:'blue',visit_result:'green',followup:'orange'};
const NOTIF_LABELS={visit_assigned:'تخصیص بازدید',customer_assigned:'تخصیص مشتری',sale_assigned:'تخصیص فایل فروش',daily_report:'گزارش روزانه',overdue_followup:'پیگیری سررسیدشده',new_visit:'درخواست بازدید جدید',new_sale:'درخواست فروش جدید',nofile_demand:'تقاضای بدون فایل',visit_result:'نتیجه بازدید',followup_due:'پیگیری سررسیدشده',visit_request:'درخواست بازدید'};
const notifLabel=kind=>NOTIF_LABELS[kind]||((typeof notificationLabel==='function'&&notificationLabel(kind))||'اعلان');

function applyMe(){
 const p=S.me||{};
 const name=[p.first_name,p.last_name].filter(Boolean).join(' ').trim()||p.username||'مشاور';
 if($('sideName'))$('sideName').textContent=name;
 if($('sideAvatar'))$('sideAvatar').textContent=avatar(name).replace(/<[^>]+>/g,'');
 if($('dashName'))$('dashName').textContent=name;
}
function setNotifDot(n){const dot=$('notifDot');if(dot)dot.hidden=!(Number(n)>0)}

function visitCard(v,opts={}){
 const st=String(v.status||'').toLowerCase(),tone=VISIT_TONE[st]||'muted';
 const when=v.scheduled_at?whenFa(v.scheduled_at):'هنوز مشخص نشده';
 const hasResult=!!v.result_body;
 const result=hasResult?`<div class="result-box">${pill('نتیجه ثبت‌شده','green','lucide:check-circle-2')}<div class="result-text">${esc(v.result_body)}</div></div>`:'';
 const action=v.can_record_result?`<div class="item-actions"><button class="btn primary" type="button" onclick="openVisitResult('${esc(v.visit_id)}')"><iconify-icon icon="lucide:clipboard-check"></iconify-icon> ثبت نتیجه بازدید</button></div>`:'';
 return `<article class="item-card${opts.priority?' priority':''}">
  <div class="item-head">${pill('بازدید','blue','lucide:calendar-range')}${pill(visitStatusFa(v),tone)}<time>${dtFa(v.requested_at||v.created_at)}</time></div>
  ${opts.showPerson===false?'':personRow({display_name:v.customer_label,phone:v.phone,phone_status:v.phone_status,code:v.customer_code})}
  ${visitProperties(v)}
  <div class="info-grid">
   <div class="info-item"><span class="info-label">زمان بازدید</span><span class="info-value ${v.scheduled_at?'green':''}">${esc(when)}</span></div>
   <div class="info-item"><span class="info-label">مهلت خرید مشتری</span><span class="info-value">${esc(v.purchase_timing||'ثبت نشده')}</span></div>
   ${v.visit_code?`<div class="info-item"><span class="info-label">کد بازدید</span><span class="info-value">${esc(v.visit_code)}</span></div>`:''}
   ${v.owner_label?`<div class="info-item"><span class="info-label">مشاور</span><span class="info-value">${esc(v.owner_label)}</span></div>`:''}
   ${v.completed_at?`<div class="info-item"><span class="info-label">زمان ثبت نتیجه</span><span class="info-value">${dtFa(v.completed_at)}</span></div>`:''}
   ${v.next_followup_at?`<div class="info-item"><span class="info-label">پیگیری بعدی</span><span class="info-value">${dtFa(v.next_followup_at)}</span></div>`:''}
  </div>
  ${v.schedule_note?`<p class="manager-note">یادداشت هماهنگی: ${esc(v.schedule_note)}</p>`:''}
  ${result}${action}
 </article>`;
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
 const call=(cust.phone&&opts.call!==false)?`<div class="item-actions"><a class="btn ghost" href="tel:${phoneDigits(cust.phone)}"><iconify-icon icon="lucide:phone-call"></iconify-icon> تماس با مشتری</a></div>`:'';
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
   <div class="info-item"><span class="info-label">نوع ملک</span><span class="info-value">${esc(s.property_type_fa||'ثبت نشده')}</span></div>
   <div class="info-item"><span class="info-label">منطقه</span><span class="info-value">${esc(s.area_text||'ثبت نشده')}</span></div>
   ${s.price_min_text||s.price_max_text?`<div class="info-item"><span class="info-label">بازهٔ قیمت</span><span class="info-value">${esc([s.price_min_text,s.price_max_text].filter(Boolean).join(' تا '))}</span></div>`:''}
   ${s.price_unknown?`<div class="info-item"><span class="info-label">وضعیت قیمت</span><span class="info-value">نیازمند کارشناسی</span></div>`:''}
   ${s.budget_min_text||s.budget_max_text?`<div class="info-item"><span class="info-label">بازهٔ بودجه</span><span class="info-value">${esc([s.budget_min_text,s.budget_max_text].filter(Boolean).join(' تا '))}</span></div>`:''}
   ${cust.customer_code?`<div class="info-item"><span class="info-label">کد مشتری</span><span class="info-value">${esc(cust.customer_code)}</span></div>`:''}
   ${s.updated_at?`<div class="info-item"><span class="info-label">آخرین به‌روزرسانی</span><span class="info-value">${dtFa(s.updated_at)}</span></div>`:''}
  </div>
  ${purchase}${call}
 </article>`;
}

function noteRow(n){
 const overdue=n.next_followup_at&&n.next_followup_at<nowSec();
 return `<div class="note-row">
  <div class="note-head">${pill(n.kind_fa||'یادداشت',NOTE_TONE[n.kind]||'muted')}${n.customer_label?pill(n.customer_label,'muted'):''}<time>${dtFa(n.created_at)}</time></div>
  <div class="note-body">${esc(n.body||'—')}</div>
  ${n.next_followup_at?`<span class="note-followup${overdue?' overdue':''}"><iconify-icon icon="lucide:alarm-clock"></iconify-icon> پیگیری: ${dtFa(n.next_followup_at)}</span>`:''}
 </div>`;
}
const noteCard=n=>`<article class="note-card">${noteRow(n)}</article>`;

function priorityData(d){
 const visits=((d&&d.visits)||[]).filter(v=>v.can_record_result);
 const sched=visits.filter(v=>v.scheduled_at).sort((a,b)=>a.scheduled_at-b.scheduled_at);
 const unsched=visits.filter(v=>!v.scheduled_at).sort((a,b)=>(b.requested_at||b.created_at||0)-(a.requested_at||a.created_at||0));
 const sales=((d&&d.sales)||[]).filter(s=>s.stage_group==='active').sort((a,b)=>(b.created_at||0)-(a.created_at||0));
 return {visits:[...sched,...unsched],sales};
}
function renderDashboard(){
 const d=S.dash;if(!d)return;
 const {visits,sales}=priorityData(d);
 const total=visits.length+sales.length;
 const badge=$('dashHeroBadge');
 if(badge){badge.hidden=!total;badge.innerHTML=total?`<iconify-icon icon="lucide:check-square"></iconify-icon>${fa(total)} کار باز`:''}
 const visShow=visits.slice(0,4),saleShow=sales.slice(0,3);
 let html=`<div class="section-head"><div class="section-title"><iconify-icon icon="lucide:target"></iconify-icon> اولویت‌های من</div>${total?`<span class="section-count">${fa(total)} مورد</span>`:''}</div>`;
 if(!total){
  html+=emptyState('lucide:check-circle-2','فعلاً کار بازی ندارید','بازدیدها و فایل‌های فروشی که به شما تخصیص داده شود، همین‌جا نمایش داده می‌شود.');
 }else{
  if(visShow.length){
   html+=`<div class="section-head" style="margin-top:4px"><div class="section-title" style="font-size:13px"><iconify-icon icon="lucide:calendar-range"></iconify-icon> بازدیدهای پیش رو</div>${visits.length>visShow.length?`<button class="btn link" type="button" data-goto="visits">${fa(visits.length-visShow.length)} بازدید دیگر</button>`:''}</div>`;
   html+=visShow.map(v=>visitCard(v,{priority:true})).join('');
  }
  if(saleShow.length){
   html+=`<div class="section-head" style="margin-top:10px"><div class="section-title" style="font-size:13px"><iconify-icon icon="lucide:house"></iconify-icon> فایل‌های فروش در جریان</div>${sales.length>saleShow.length?`<button class="btn link" type="button" data-goto="sales">${fa(sales.length-saleShow.length)} فایل دیگر</button>`:''}</div>`;
   html+=saleShow.map(s=>saleCard(s,{priority:true,call:false})).join('');
  }
 }
 $('dashPriority').innerHTML=html;

 const st=d.stats||{};
 const tiles=[
  ['بازدیدهای من',st.visits_total,`${fa(st.visits_completed||0)} انجام‌شده`,'lucide:calendar-range','ic-blue','visits'],
  ['فایل‌های فروش فعال',st.sales_active,`از ${fa(st.sales_total||0)} فایل`,'lucide:house','ic-green','sales'],
  ['مشتریان من',st.customers,`${fa(st.demands||0)} تقاضا`,'lucide:users','ic-purple','customers'],
  ['پیگیری سررسید',st.due_followups,`${fa(st.my_notes||0)} یادداشت`,'lucide:alarm-clock','ic-orange','tasks'],
 ];
 $('dashStats').innerHTML=`<div class="section-head"><div class="section-title"><iconify-icon icon="lucide:bar-chart-3"></iconify-icon> اعداد و ارقام</div></div>
  <div class="stat-grid">${tiles.map(([label,val,sub,icon,cls,page])=>`<button type="button" class="stat-tile" data-goto="${page}"><span class="stat-tile-ic ${cls}"><iconify-icon icon="${icon}"></iconify-icon></span><span class="stat-tile-text"><span class="stat-tile-val">${fa(val||0)}</span><span class="stat-tile-label">${esc(label)}</span><span class="stat-tile-sub">${esc(sub)}</span></span></button>`).join('')}</div>`;

 $('ovFollowups').innerHTML=(d.upcoming||[]).length?d.upcoming.map(noteRow).join(''):emptyState('lucide:alarm-clock','پیگیری پیش رویی ندارید','با ثبت زمان پیگیری برای هر یادداشت یا نتیجه تماس، اینجا نمایش داده می‌شود.');
 $('ovNotes').innerHTML=(d.recent_notes||[]).length?d.recent_notes.map(noteRow).join(''):emptyState('lucide:sticky-note','هنوز یادداشتی ثبت نشده است','از بخش «وظایف و پیگیری» اولین یادداشت یا نتیجه تماس را ثبت کنید.');
 setNotifDot(d.unread_notifications);
}
async function loadDashboard(){
 const [{d},{d:me}]=await Promise.all([api('/api/advisor/dashboard'),api('/api/advisor/profile')]);
 if(me&&me.ok&&me.profile){S.me=me.profile;applyMe()}
 if(!d||d.failed)return;
 S.dash=d;
 if($('dashDate'))$('dashDate').textContent=jLongDate(new Date(),false);
 renderDashboard();
}
LOADERS.dashboard=loadDashboard;

/* ---------- visits ---------- */
function renderVisits(){
 const el=$('list-visits');const mode=S.filter.visits||0;const q=(S.q.visits||'').trim();
 const t0=todayStart(),w0=weekStart();
 const list=(S.visits||[]).filter(v=>{
  const when=v.scheduled_at||v.requested_at||v.created_at||0;
  if(mode===1&&!(when>=t0&&when<t0+86400))return false;
  if(mode===2&&!(when>=w0&&when<w0+604800))return false;
  if(mode===3&&!v.can_record_result)return false;
  return passesQuery(v,['customer_label','property_title','property_area','purchase_timing','result_body',v=>visitStatusFa(v)],q);
 });
 const sorted=[...list].sort((a,b)=>{
  const pa=a.can_record_result?0:1,pb=b.can_record_result?0:1;if(pa!==pb)return pa-pb;
  if(pa===0){const sa=a.scheduled_at||0,sb=b.scheduled_at||0;if(sa&&sb)return sa-sb;if(sa!==sb)return sb-sa}
  return (b.requested_at||b.created_at||0)-(a.requested_at||a.created_at||0);
 });
 el.innerHTML=sorted.length?sorted.map(v=>visitCard(v,{priority:v.can_record_result})).join(''):
  emptyState('lucide:calendar-x',mode===3?'بازدیدی نیاز به اقدام شما ندارد':'بازدیدی در این فیلتر پیدا نشد',mode===0?'درخواست‌های بازدیدی که مدیر به شما تخصیص دهد اینجا نمایش داده می‌شود.':'فیلتر یا جست‌وجو را تغییر دهید.');
}
async function loadVisits(){const {d}=await api('/api/advisor/sections/visits');if(!d||d.failed)return;S.visits=d.items||[];renderVisits()}
LOADERS.visits=loadVisits;

/* ---------- sales ---------- */
function renderSales(){
 const el=$('list-sales');const mode=S.filter.sales||0;const q=(S.q.sales||'').trim();
 const list=(S.sales||[]).filter(s=>{
  if(mode===1&&s.stage_group!=='active')return false;
  if(mode===2&&s.stage_group==='active')return false;
  return passesQuery(s,['property_label','area_text','timing','specs_text','stage_fa','kind_fa',s=>(s.customer||{}).display_name],q);
 });
 el.innerHTML=list.length?list.map(s=>saleCard(s)).join(''):
  emptyState('lucide:house',mode===0?'هنوز فایل فروشی به شما تخصیص داده نشده است':'فایلی در این فیلتر پیدا نشد','فقط فایل‌هایی که مدیر به شما تخصیص دهد در این بخش نمایش داده می‌شود.');
}
async function loadSalesList(){const {d}=await api('/api/advisor/sections/sales');if(!d||d.failed)return;S.sales=d.items||[];renderSales()}
LOADERS.sales=loadSalesList;

/* ---------- customers ---------- */
function renderCustomers(){
 const el=$('list-customers');const mode=S.filter.customers||0;const q=(S.q.customers||'').trim();
 S.profileCustomerId=null;$('page-customers').classList.remove('profile-mode');
 const list=(S.customers||[]).filter(c=>{
  if(mode===1&&!(c.mobile_verified||c.phone_verified))return false;
  if(mode===2&&(c.mobile_verified||c.phone_verified))return false;
  return passesQuery(c,['display_name','name','phone','customer_code','demand_summary','customer_id'],q);
 });
 if(!list.length){
  el.innerHTML=emptyState('lucide:users',(S.customers||[]).length?'مشتری‌ای با این مشخصات پیدا نشد':'مشتری اختصاص‌یافته‌ای ندارید','مشتریانی که مدیر به شما اختصاص دهد در این بخش نمایش داده می‌شوند.');
  return;
 }
 el.innerHTML=list.map(c=>{
  const st=c.latest_visit?`<span class="mini-stat">آخرین بازدید: ${esc(visitStatusFa(c.latest_visit))}</span>`:'';
  return `<article class="item-card customer-card" role="button" tabindex="0" onclick="openMyCustomer('${esc(c.customer_id)}')">
   ${personRow(c,{call:false,code:true})}
   ${c.demand_summary?`<p class="demand-line">${esc(c.demand_summary)}</p>`:'<p class="demand-line" style="color:var(--dim)">تقاضایی برای این مشتری ثبت نشده است.</p>'}
   <div class="mini-stats"><span class="mini-stat">${fa(c.demands)} تقاضا</span><span class="mini-stat">${fa(c.visits)} بازدید</span><span class="mini-stat">${fa(c.conversations)} مکالمه</span>${st}</div>
   <div class="item-head" style="margin:10px 0 0"><time>آخرین گفتگو: ${dtFa(c.last_conversation_at)}</time><span class="card-link">مشاهده پرونده <iconify-icon icon="lucide:chevron-left"></iconify-icon></span></div>
  </article>`;
 }).join('');
}
async function loadCustomers(){const {d}=await api('/api/advisor/sections/customers');if(!d||d.failed)return;S.customers=d.items||[];renderCustomers()}
LOADERS.customers=loadCustomers;

async function openMyCustomer(cid){
 const {r,d}=await api('/api/advisor/customers/'+encodeURIComponent(cid));
 if(!r||!r.ok||!d||!d.ok){if($('list-customers')&&currentPage==='customers'){$('list-customers').innerHTML=emptyState('lucide:user-x','پرونده این مشتری در دسترس نیست')+`<button class="btn small ghost" type="button" data-goto="customers" style="margin-top:10px">بازگشت به فهرست مشتریان</button>`}return}
 go('customers',false);
 $('page-customers').classList.add('profile-mode');
 S.profileCustomerId=cid;
 const p=d.profile||{};
 S.profileVisits=p.visits||[];
 const demands=(p.demand_requests||[]).map(x=>{
   const req=x.requirements||{};
   const rows=[
    ['نوع معامله',req.transaction?TRANSACTION_FA[req.transaction]||req.transaction:'ثبت نشده'],
    ['نوع ملک',req.property_type?PROPERTY_TYPE_FA[req.property_type]||req.property_type:'ثبت نشده'],
    ['منطقه',(req.area_names||[]).join('، ')||req.area_name||'ثبت نشده'],
    ['بودجه',[req.budget_min,req.budget_max].some(Boolean)?`${fa(toman(req.budget_min)||'—')} تا ${fa(toman(req.budget_max)||'—')}`:'ثبت نشده'],
    ['متراژ',(req.area_min||req.area_max)?`${fa(req.area_min||'—')} تا ${fa(req.area_max||'—')} متر`:'ثبت نشده'],
    ['اتاق',(req.rooms_min||req.rooms_max)?`${fa(req.rooms_min||'—')} تا ${fa(req.rooms_max||'—')} اتاق`:'ثبت نشده'],
   ].filter(([,v])=>v&&v!=='ثبت نشده');
   return `<article class="item-card">
   <div class="item-head">${pill('تقاضا','blue','lucide:clipboard-list')}${x.has_matching_files?pill('دارای فایل مناسب','green'):pill('بدون فایل مناسب','orange')}<time>${dtFa(x.created_at)}</time></div>
   <p class="demand-line" style="margin-top:0;color:#E4E4E7;font-size:13.5px">${esc(x.summary||'تقاضای ثبت‌شده')}</p>
   ${rows.length?`<div class="info-grid">${rows.map(([l,v])=>`<div class="info-item"><span class="info-label">${esc(l)}</span><span class="info-value">${esc(v)}</span></div>`).join('')}</div>`:''}
   ${x.suggested_properties&&x.suggested_properties.length?`<div class="spec-chips">${x.suggested_properties.map(pr=>`<span class="spec-chip">${esc([pr.title,pr.area,pr.space_text,pr.price_text].filter(Boolean).join(' · '))}</span>`).join('')}</div>`:'<p class="person-meta" style="margin-top:8px">هنوز فایل مناسبی برای این تقاضا پیدا نشده است.</p>'}
  </article>`}).join('')||emptyState('lucide:clipboard-list','تقاضایی برای این مشتری ثبت نشده است');
 const visits=S.profileVisits.length?S.profileVisits.map(v=>visitCard(v,{showPerson:false,priority:v.can_record_result})).join(''):emptyState('lucide:calendar-x','بازدیدی برای این مشتری ثبت نشده است');
 const ads=p.suggested_ads||{};
 const adBlocks=[['فایل‌های معرفی‌شده',ads.suggested],['فایل‌های مشاهده‌شده',ads.seen],['فایل‌های پسندیده‌شده',ads.liked]];
 const adsHtml=adBlocks.some(([,items])=>(items||[]).length)
  ? adBlocks.filter(([,items])=>(items||[]).length).map(([title,items])=>`<div class="section-head" style="margin:6px 2px 2px"><div class="section-title" style="font-size:13px">${title}</div></div>${propertyChips(items)}`).join('')
  : emptyState('lucide:building-2','هنوز فایلی برای این مشتری معرفی نشده است');
 const acts=p.activity_feed||[];
 const feed=acts.map(a=>`<div class="note-row"><div class="note-head">${pill(a.action_fa||'فعالیت','muted')}<time>${dtFa(a.created_at)}</time></div>${a.detail_fa?`<div class="note-body">${esc(a.detail_fa)}</div>`:''}</div>`).join('');
 const el=$('list-customers');
 el.innerHTML=`
  <div class="profile-hero">
   ${avatar(p.display_name)}
   <div class="person-main"><div class="profile-name">${esc(p.display_name||'مشتری')}</div>
    <div class="profile-meta">${p.phone?`<bdi class="ltr">${esc(p.phone)}</bdi>`:'شماره تماس ثبت نشده'}${p.mobile_verified?' · موبایل تأییدشده':''}${p.customer_code?` · کد مشتری: ${esc(p.customer_code)}`:''}</div>
    <div class="mini-stats"><span class="mini-stat">${fa(p.demands_count||0)} تقاضا</span><span class="mini-stat">${fa(p.visits_count||0)} بازدید</span><span class="mini-stat">${fa(p.conversation_count||0)} مکالمه</span><span class="mini-stat">${fa(p.liked_count||0)} فایل پسندیده</span></div>
    <div class="profile-meta">رضایت‌ها: ${esc(p.consents_text||'ثبت نشده')}</div></div>
   <div class="person-actions">${phoneLink(p)}</div>
  </div>
  <button class="btn small ghost" type="button" data-goto="customers"><iconify-icon icon="lucide:arrow-right"></iconify-icon> بازگشت به فهرست مشتریان</button>
  <div class="section-head"><div class="section-title"><iconify-icon icon="lucide:clipboard-list"></iconify-icon> تقاضاهای مشتری</div></div>
  ${demands}
  <div class="section-head"><div class="section-title"><iconify-icon icon="lucide:calendar-range"></iconify-icon> بازدیدها</div></div>
  ${visits}
  <div class="section-head"><div class="section-title"><iconify-icon icon="lucide:building-2"></iconify-icon> فایل‌های معرفی‌شده</div></div>
  ${adsHtml}
  <div class="section-head"><div class="section-title"><iconify-icon icon="lucide:phone-call"></iconify-icon> ثبت نتیجه پیگیری</div></div>
  <form id="outcomeForm" class="note-card">
   <div class="field"><label for="okKind">نوع نتیجه</label><select id="okKind"><option value="call">نتیجه تماس</option><option value="visit">نتیجه بازدید</option><option value="negotiation">مذاکره</option><option value="deal">معامله</option></select></div>
   <div class="field"><label>پیگیری بعدی (اختیاری)</label>${jalaliField('okNext','انتخاب زمان پیگیری')}</div>
   <div class="field"><label for="okBody">توضیحات</label><textarea id="okBody" rows="3" placeholder="خلاصه گفتگو، نتیجه یا اقدام بعدی…"></textarea></div>
   <button class="btn primary block" type="submit"><iconify-icon icon="lucide:save"></iconify-icon> ثبت نتیجه</button>
  </form>
  <div class="section-head"><div class="section-title"><iconify-icon icon="lucide:send"></iconify-icon> اشتراک آگهی با مشتری</div></div>
  <form id="shareForm" class="note-card">
   <div class="field"><label for="scCode">کد آگهی</label><input id="scCode" placeholder="مثلاً ۱۲۳۴۵۶" inputmode="numeric"></div>
   <div class="field"><label for="scNote">یادداشت برای خودتان (اختیاری)</label><input id="scNote" placeholder="مثلاً مورد علاقه مشتری"></div>
   <button class="btn ghost block" type="submit"><iconify-icon icon="lucide:send"></iconify-icon> اشتراک آگهی</button>
  </form>
  ${feed?`<div class="section-head"><div class="section-title"><iconify-icon icon="lucide:history"></iconify-icon> تاریخچهٔ فعالیت‌ها</div></div><div class="card">${feed}</div>`:''}
 `;
 const of=$('outcomeForm');
 if(of)of.onsubmit=async e=>{
  e.preventDefault();
  const kind=$('okKind').value,body=($('okBody').value||'').trim();
  if(!body){toast('توضیحات را وارد کنید.',true);return}
  const nxt=jpValue('okNext');
  const {r}=await api('/api/advisor/outcomes',{method:'POST',body:JSON.stringify({kind,customer_id:cid,body,next_followup_at:nxt})});
  if(r&&r.ok){toast('نتیجه ثبت شد.');openMyCustomer(cid)}
 };
 const sf=$('shareForm');
 if(sf)sf.onsubmit=async e=>{
  e.preventDefault();
  const code=toAscii(($('scCode').value||'').trim()),note=($('scNote').value||'').trim();
  if(!code){toast('کد آگهی را وارد کنید.',true);return}
  const {r}=await api('/api/advisor/ads/share',{method:'POST',body:JSON.stringify({customer_id:cid,property_code:code,note})});
  if(r&&r.ok){toast('آگهی برای مشتری ثبت شد.');$('scCode').value='';$('scNote').value=''}
 };
}
window.openMyCustomer=openMyCustomer;

/* ---------- visit result modal ---------- */
function findVisit(id){return (S.visits||[]).find(v=>v.visit_id===id)||((S.dash&&S.dash.visits)||[]).find(v=>v.visit_id===id)||(S.profileVisits||[]).find(v=>v.visit_id===id)}
const VISIT_OUTCOMES=[['liked','مشتری ملک را پسندید'],['not_liked','مشتری ملک را نپسندید'],['negotiating','در حال مذاکره'],['needs_other','نیازمند معرفی ملک دیگر'],['not_visited','بازدید انجام نشد'],['no_answer','مشتری پاسخگو نبود'],['cancelled','مشتری منصرف شد']];
window.openVisitResult=function(visitId){
 const v=findVisit(visitId)||{};
 openModal('ثبت نتیجه بازدید',`
  <div class="property-box" style="margin:0 0 12px"><div class="prop-title">${esc(v.property_title||'بازدید')}</div>
   <div class="prop-meta">${v.customer_label?`<span>${esc(v.customer_label)}</span>`:''}${v.property_area?`<span>${esc(v.property_area)}</span>`:''}</div></div>
  <form id="visitResultForm" class="stack" style="gap:0">
   <div class="field"><label for="vrOutcome">نتیجه بازدید</label><select id="vrOutcome">${VISIT_OUTCOMES.map(([k,l])=>`<option value="${k}">${l}</option>`).join('')}</select></div>
   <div class="field"><label for="vrNote">توضیحات (اختیاری)</label><textarea id="vrNote" rows="3" placeholder="علاقه مشتری، بودجه اعلام‌شده، علت رد یا تأیید…"></textarea></div>
   <div class="field"><label>پیگیری بعدی (اختیاری)</label>${jalaliField('vrNext','انتخاب زمان پیگیری')}</div>
   <button class="btn primary block" type="submit"><iconify-icon icon="lucide:save"></iconify-icon> ثبت نتیجه</button>
  </form>`);
 const form=$('visitResultForm');
 if(form)form.onsubmit=async e=>{
  e.preventDefault();
  const outcome=$('vrOutcome').value,label=(VISIT_OUTCOMES.find(o=>o[0]===outcome)||['',''])[1];
  const note=($('vrNote').value||'').trim();
  const nxt=jpValue('vrNext');
  const body='[id:'+visitId+'] '+label+(note?' — '+note:'');
  const {r}=await api('/api/advisor/outcomes',{method:'POST',body:JSON.stringify({kind:'visit',customer_id:v.customer_id||'',body,next_followup_at:nxt})});
  if(r&&r.ok){closeModal();toast('نتیجه بازدید ثبت شد.');refreshCurrent()}
 };
};

/* ---------- conversations ---------- */
function renderConversations(){
 const el=$('list-conversations');const mode=S.filter.conversations||0;const q=(S.q.conversations||'').trim();
 const list=(S.conversations||[]).filter(c=>{
  if(mode===1&&!c.outcome)return false;
  if(mode===2&&c.outcome)return false;
  return passesQuery(c,['outcome_fa',c=>(c.customer||{}).display_name,(c.customer||{}).customer_code],q);
 });
 el.innerHTML=list.length?list.map(c=>`<article class="item-card">
   ${personRow(c.customer||{}, {call:false})}
   <div class="item-head" style="margin:10px 0 0">${pill('گفتگو','blue','lucide:messages-square')}${c.outcome_fa?pill(c.outcome_fa,'green'):pill('بدون نتیجه','muted')}<time>${dtFa(c.created_at)}</time></div>
   <div class="item-actions"><button class="btn ghost" type="button" onclick="openMyConv('${esc(c.conversation_id)}')"><iconify-icon icon="lucide:message-square-text"></iconify-icon> مشاهده گفتگو</button></div>
  </article>`).join(''):emptyState('lucide:messages-square',(S.conversations||[]).length?'مکالمه‌ای با این مشخصات پیدا نشد':'مکالمه‌ای ثبت نشده است','گفتگوهای مشتریان شما با دستیار هوشمند اینجا نمایش داده می‌شود.');
}
async function loadConversations(){const {d}=await api('/api/advisor/sections/conversations');if(!d||d.failed)return;S.conversations=d.items||[];renderConversations()}
LOADERS.conversations=loadConversations;

async function openMyConv(id){
 const {r,d}=await api('/api/advisor/conversations/'+encodeURIComponent(id));
 if(!r||!r.ok||!d||!d.ok){if(currentPage==='conversations'){$('list-conversations').innerHTML=emptyState('lucide:message-square-off','تاریخچه این گفتگو در دسترس نیست')+`<button class="btn small ghost" type="button" data-goto="conversations" style="margin-top:10px">بازگشت به فهرست مکالمات</button>`}return}
 go('conversations',false);
 const c=d.detail||{};
 const msgs=(c.messages||[]).map(m=>{const isCustomer=m.role==='user';return `<div class="bubble-row ${isCustomer?'customer':'assistant'}"><div><div class="bubble-meta">${isCustomer?'مشتری':'دستیار هوشمند'}</div><div class="bubble">${esc(m.content||'')}</div></div></div>`}).join('');
 const ads=c.suggested_ads||{};
 const adItems=[...(ads.suggested||[]),...(ads.seen||[]),...(ads.liked||[])];
 const el=$('list-conversations');
 el.innerHTML=`
  <div class="profile-hero">${avatar((c.customer||{}).display_name)}<div class="person-main"><div class="profile-name">${esc((c.customer||{}).display_name||'مشتری')}</div><div class="profile-meta">${dtFa(c.created_at)}</div></div></div>
  <button class="btn small ghost" type="button" data-goto="conversations"><iconify-icon icon="lucide:arrow-right"></iconify-icon> بازگشت به فهرست مکالمات</button>
  ${c.summary?`<div class="card"><div class="card-head"><h2><iconify-icon icon="lucide:clipboard-list"></iconify-icon> خلاصه تقاضای مشتری</h2></div><p class="demand-line" style="margin:0">${esc(c.summary)}</p></div>`:''}
  <div class="section-head"><div class="section-title"><iconify-icon icon="lucide:messages-square"></iconify-icon> گفتگو</div></div>
  ${msgs||emptyState('lucide:message-square-off','پیامی در این گفتگو ثبت نشده است',c.expired_session?'نشست این گفتگو منقضی شده است.':'')}
  ${adItems.length?`<div class="section-head"><div class="section-title"><iconify-icon icon="lucide:building-2"></iconify-icon> فایل‌های معرفی‌شده در گفتگو</div></div>${propertyChips(adItems)}`:''}
 `;
}
window.openMyConv=openMyConv;

/* ---------- demands ---------- */
function renderDemands(){
 const el=$('list-demands');const mode=S.filter.demands||0;const q=(S.q.demands||'').trim();
 const list=(S.demands||[]).filter(x=>{
  if(mode===1&&!x.has_matching_files)return false;
  if(mode===2&&x.has_matching_files)return false;
  return passesQuery(x,['summary',(x.customer||{}).display_name,(x.customer||{}).phone],q);
 });
 el.innerHTML=list.length?list.map(x=>`<article class="item-card">
   <div class="item-head">${pill('تقاضا','blue','lucide:clipboard-list')}${x.has_matching_files?pill('دارای فایل مناسب','green'):pill('بدون فایل مناسب','orange')}<time>${dtFa(x.updated_at)}</time></div>
   ${personRow(x.customer||{}, {call:true})}
   <p class="demand-line">${esc(x.summary||'تقاضای ثبت‌شده')}</p>
   ${x.suggested_properties&&x.suggested_properties.length?propertyChips(x.suggested_properties):''}
  </article>`).join(''):emptyState('lucide:clipboard-list',(S.demands||[]).length?'تقاضایی با این مشخصات پیدا نشد':'تقاضای فعالی برای مشتریان شما ثبت نشده است','وقتی مشتری نیاز خود را در چت ثبت کند، خلاصه آن به زبان ساده اینجا نمایش داده می‌شود.');
}
async function loadDemands(){const {d}=await api('/api/advisor/sections/demands');if(!d||d.failed)return;S.demands=d.items||[];renderDemands()}
LOADERS.demands=loadDemands;

/* ---------- tasks / notes ---------- */
function renderTasks(){
 const el=$('taskList');const mode=S.filter.tasks||0;const q=(S.q.tasks||'').trim();
 const t0=todayStart(),now=nowSec();
 const list=(S.notes||[]).filter(n=>{
  const nf=n.next_followup_at||0;
  if(mode===1){const ref=nf||n.created_at||0;if(!(ref>=t0&&ref<t0+86400))return false}
  if(mode===2&&!(nf&&nf<now))return false;
  return passesQuery(n,['body','customer_label','kind_fa'],q);
 });
 el.innerHTML=list.length?list.map(noteCard).join(''):emptyState('lucide:check-square',(S.notes||[]).length?'یادداشتی با این مشخصات پیدا نشد':'هنوز یادداشت یا پیگیری‌ای ثبت نشده است','با دکمه «ثبت جدید» اولین یادداشت، نتیجه تماس یا زمان پیگیری را ثبت کنید.');
}
async function loadTasks(){const {d}=await api('/api/advisor/notes');if(!d||d.failed)return;S.notes=d.items||[];renderTasks()}
LOADERS.tasks=loadTasks;

async function openNoteModal(){
 if(!(S.customers||[]).length){
  try{const {d}=await api('/api/advisor/sections/customers');if(d&&d.ok)S.customers=d.items||[]}catch(e){}
 }
 const options='<option value="">بدون مشتری</option>'+(S.customers||[]).map(c=>`<option value="${esc(c.customer_id)}">${esc(c.display_name)}</option>`).join('');
 openModal('ثبت یادداشت و پیگیری',`
  <form id="noteForm" class="stack" style="gap:0">
   <div class="form-row">
    <div class="field"><label for="noteKind">نوع ثبت</label><select id="noteKind"><option value="note">یادداشت</option><option value="call_result">نتیجه تماس</option><option value="visit_result">نتیجه بازدید</option><option value="followup">پیگیری</option></select></div>
    <div class="field"><label for="noteCustomer">مشتری</label><select id="noteCustomer">${options}</select></div>
   </div>
   <div class="field"><label for="noteBody">متن</label><textarea id="noteBody" rows="4" placeholder="یادداشت، نتیجه تماس یا خلاصه بازدید…"></textarea></div>
   <div class="field"><label>زمان پیگیری بعدی (اختیاری)</label>${jalaliField('noteNext','انتخاب زمان پیگیری')}</div>
   <button class="btn primary block" type="submit"><iconify-icon icon="lucide:save"></iconify-icon> ثبت</button>
  </form>`);
 const form=$('noteForm');
 if(form)form.onsubmit=async e=>{
  e.preventDefault();
  const kind=$('noteKind').value,body=($('noteBody').value||'').trim(),customer_ref=$('noteCustomer').value||'';
  if(!body&&kind!=='followup'){toast('متن را وارد کنید.',true);return}
  const nxt=jpValue('noteNext');
  if(kind==='followup'&&!nxt){toast('زمان پیگیری را مشخص کنید.',true);return}
  const {r}=await api('/api/advisor/notes',{method:'POST',body:JSON.stringify({kind,customer_ref,body,next_followup_at:nxt})});
  if(r&&r.ok){closeModal();toast('ثبت شد.');refreshCurrent()}
 };
}

/* ---------- ads ---------- */
function renderAds(){
 const el=$('list-ads');const q=(S.q.ads||'').trim();
 const list=(S.ads||[]).filter(a=>passesQuery(a,['note',a=>(a.customer||{}).display_name,(a.property||{}).title,(a.property||{}).area],q));
 el.innerHTML=list.length?list.map(a=>`<article class="item-card">
   <div class="item-head">${pill('آگهی اشتراکی','purple','lucide:send')}<time>${dtFa(a.created_at)}</time></div>
   ${propertyBlock(a.property||{})}
   <div class="item-head" style="margin:10px 0 0">${personRow(a.customer||{}, {call:false})}</div>
   ${a.note?`<p class="manager-note">${esc(a.note)}</p>`:''}
  </article>`).join(''):emptyState('lucide:building-2',(S.ads||[]).length?'آگهی‌ای با این مشخصات پیدا نشد':'آگهی اشتراکی ثبت نشده است','آگهی‌هایی که از پرونده هر مشتری برای او می‌فرستید اینجا نمایش داده می‌شود.');
}
async function loadAds(){const {d}=await api('/api/advisor/sections/ads');if(!d||d.failed)return;S.ads=d.items||[];renderAds()}
LOADERS.ads=loadAds;

/* ---------- report ---------- */
async function loadReport(){
 const {d}=await api('/api/advisor/sections/report');if(!d||d.failed)return;
 const el=$('list-report');
 const breakdown=d.visit_breakdown||[];
 const total=Math.max(1,Number(d.visits_total||0));
 const bars=breakdown.length?breakdown.map(b=>`<div class="bar-row"><span class="bar-label">${esc(b.label)}</span><span class="bar-track"><span class="bar-fill" style="width:${Math.round(Number(b.count||0)*100/total)}%"></span></span><span class="bar-val">${fa(b.count)}</span></div>`).join(''):emptyState('lucide:calendar-x','هنوز بازدیدی ثبت نشده است');
 const rows=[['مشتریان من',d.customers],['تقاضاهای ثبت‌شده',d.demands],['تقاضاهای بدون فایل مناسب',d.without_files],['مکالمات مشتریان',d.open_conversations],['بازدید در انتظار اقدام',d.visits_pending],['بازدید زمان‌بندی‌شده',d.visits_scheduled],['بازدید لغوشده',d.visits_cancelled],['فایل‌های فروش (کل)',d.sales_total],['فایل‌های فروش معامله‌شده',d.sales_won]];
 el.innerHTML=`
  <div class="report-hero">
   <div class="report-big"><div class="v">${fa(d.visits_total||0)}</div><div class="l">کل بازدیدهای من</div></div>
   <div class="report-big"><div class="v green">${fa(d.visits_completed||0)}</div><div class="l">بازدید انجام‌شده</div></div>
   <div class="report-big"><div class="v blue">${fa(d.visit_conversion_rate||0)}٪</div><div class="l">نرخ تبدیل بازدید</div></div>
   <div class="report-big"><div class="v">${fa(d.sales_active||0)}</div><div class="l">فایل فروش در جریان</div></div>
  </div>
  <div class="card"><div class="card-head"><h2><iconify-icon icon="lucide:bar-chart-3"></iconify-icon> وضعیت بازدیدها</h2></div>${bars}</div>
  <div class="info-list">${rows.map(([k,v])=>`<div class="info-row"><span class="k">${esc(k)}</span><span class="v">${fa(v||0)}</span></div>`).join('')}</div>`;
}
LOADERS.report=loadReport;

/* ---------- notifications ---------- */
const NOTIF_META={daily_report:['lucide:bar-chart-3','blue'],visit_request:['lucide:calendar-plus','orange'],visit_result:['lucide:clipboard-check','green'],customer_assignment:['lucide:user-plus','green'],visit_assignment:['lucide:calendar-check','blue'],sale_assigned:['lucide:house','green'],followup_due:['lucide:alarm-clock','orange'],demand_no_match:['lucide:clipboard-list','orange'],new_visit:['lucide:calendar-plus','orange'],new_sale:['lucide:house','green'],nofile_demand:['lucide:clipboard-list','orange'],overdue_followup:['lucide:alarm-clock','red']};
async function loadNotifications(){
 const {d}=await api('/api/advisor/notifications');if(!d||d.failed)return;
 S.notifs=d.items||[];setNotifDot(d.unread);
 const el=$('list-notifications');
 el.innerHTML=S.notifs.length?S.notifs.map(n=>{
  const [icon,tone]=NOTIF_META[n.kind]||['lucide:bell','blue'];const unread=!n.read_at;
  return `<article class="note-card notif-card${unread?' unread':''}">
   <div class="person-row"><span class="notif-icon ic-${tone}"><iconify-icon icon="${icon}"></iconify-icon></span>
    <div class="person-main"><div class="note-head">${pill(notifLabel(n.kind),tone)}${unread?pill('جدید','green'):''}<time>${dtFa(n.created_at)}</time></div>
     <div class="notif-title">${esc(n.title)}</div><div class="notif-body">${esc(n.body)}</div></div></div>
   ${(n.link_path||unread)?`<div class="item-actions">${n.link_path?`<button class="btn small" type="button" data-goto="${esc(n.link_path)}">مشاهده</button>`:''}${unread?`<button class="btn small ghost" type="button" onclick="notifRead(${Number(n.id)})">علامت خوانده‌شدن</button>`:''}</div>`:''}
  </article>`;
 }).join(''):emptyState('lucide:inbox','اعلان جدیدی ندارید','تخصیص مشتری، بازدید و فایل فروش و پیگیری‌های سررسیدشده اینجا نمایش داده می‌شود.');
}
LOADERS.notifications=loadNotifications;
window.notifRead=async id=>{const {r}=await api('/api/advisor/notifications/'+Number(id)+'/read',{method:'POST'});if(r&&r.ok){toast('اعلان خوانده شد.');loadNotifications()}};
window.notifReadAll=async()=>{const {r}=await api('/api/advisor/notifications/read-all',{method:'POST'});if(r&&r.ok){toast('همه اعلان‌ها خوانده شدند.');loadNotifications()}};

/* ---------- profile ---------- */
const ACCOUNT_STATUS={active:'فعال',disabled:'غیرفعال',pending_activation:'در انتظار فعال‌سازی'};
LOADERS.profile=async()=>{
 const {d}=await api('/api/advisor/profile');if(!d||d.failed)return;
 const el=$('profileBody');
 if(!d.ok){el.innerHTML=emptyState('lucide:user-x','پروفایل در دسترس نیست');return}
 const p=d.profile||{};S.me=p;applyMe();
 const name=[p.first_name,p.last_name].filter(Boolean).join(' ').trim()||p.username||'مشاور';
 el.innerHTML=`
  <div class="profile-hero">${avatar(name)}<div class="person-main"><div class="profile-name">${esc(name)}</div><div class="profile-meta">مشاور املاک</div></div></div>
  <div class="info-list">
   <div class="info-row"><span class="k">نام کاربری</span><span class="v ltr">${esc(p.username||'—')}</span></div>
   <div class="info-row"><span class="k">شماره موبایل</span><span class="v ltr">${esc(p.mobile||'—')}</span></div>
   <div class="info-row"><span class="k">وضعیت حساب</span><span class="v">${esc(ACCOUNT_STATUS[p.status]||p.status||'—')}</span></div>
  </div>
  <div class="card"><p class="person-meta" style="margin:0">اطلاعات حساب توسط مدیر سامانه ثبت می‌شود. برای تغییر نام یا شماره با مدیر در تماس باشید.</p></div>`;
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
   const key=chip.closest('[data-filters]').dataset.filters;
   S.filter[key]=Number(chip.dataset.index||0);
   chip.closest('[data-filters]').querySelectorAll('.chip').forEach(c=>c.classList.toggle('active',c===chip));
   renderCurrent();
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
 document.addEventListener('keydown',e=>{if(e.key==='Escape'){closeMenu();closeModal()}});
 document.addEventListener('keydown',e=>{if((e.key==='Enter'||e.key===' ')&&e.target.classList&&e.target.classList.contains('customer-card')){e.preventDefault();e.target.click()}});
 const searchMap={visitQ:'visits',saleQ:'sales',custQ:'customers',convQ:'conversations',demandQ:'demands',taskQ:'tasks',adQ:'ads'};
 Object.entries(searchMap).forEach(([id,key])=>{
  const input=$(id);if(!input)return;
  input.addEventListener('input',debounce(()=>{S.q[key]=input.value;if(currentPage===key)renderCurrent()},140));
 });
 $('notifBtn').onclick=()=>go('notifications');
 $('menuBtn').onclick=openMenu;
 $('newNoteBtn').onclick=openNoteModal;
 $('logoutBtn').onclick=logout;
 const lb=$('logoutBtnSide');if(lb)lb.onclick=logout;
 const tb=$('themeBtn');if(tb)tb.onclick=toggleTheme;
 const tt=$('themeToggle');if(tt)tt.onclick=toggleTheme;
}

renderNav();
bindEvents();
applyTheme(document.documentElement.dataset.theme==='light'?'light':'dark',false);
try{$('todayLabel').textContent=jLongDate(new Date(),true)}catch(e){}
go(PAGES.some(p=>p.key===location.hash.slice(1))?location.hash.slice(1):'dashboard');
if('serviceWorker' in navigator)navigator.serviceWorker.register('/sw.js').catch(()=>{});
