/* Shared interactions. Business actions continue to use the authenticated APIs. */
(() => {
  const $ = (s, root = document) => root.querySelector(s);
  const $$ = (s, root = document) => [...root.querySelectorAll(s)];
  const icons = {home:'M3 10 12 3l9 7v10H3Z M9 20v-7h6v7',bot:'M5 7h14v13H5Z M12 3v4 M8 12h1 M15 12h1 M9 16h6 M2 11v5 M22 11v5',receipt:'M5 3h14v18l-3-2-4 2-4-2-3 2Z M8 8h8 M8 12h8',calendar:'M4 5h16v16H4Z M8 2v6 M16 2v6 M4 11h16',tag:'M3 3h8l10 10-8 8L3 11Z M7 7h.01',chart:'M4 3v18h17 M8 16v-5 M13 16V7 M18 16v-9',message:'M3 4h18v13H8l-5 4Z M7 8h10 M7 12h7',layers:'m12 3 10 5-10 5L2 8Z M2 12l10 5 10-5 M2 16l10 5 10-5',settings:'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8 M12 2v3 M12 19v3 M2 12h3 M19 12h3 M5 5l2 2 M17 17l2 2 M5 19l2-2 M17 7l2-2',help:'M9 8a3 3 0 1 1 5 2c-2 1-2 2-2 4 M12 17h.01 M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20',activity:'M2 12h5l3-8 4 16 3-8h5',menu:'M4 6h16 M4 12h16 M4 18h16',logout:'M10 4H4v16h6 M9 12h12 M17 8l4 4-4 4'};
  $$('[data-icon]').forEach(el => { el.innerHTML = `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${icons[el.dataset.icon] || icons.bot}"/></svg>`; });
  const toast = message => { const el = $('.toast'); if (!el) return; el.textContent = message; el.hidden = false; setTimeout(() => el.hidden = true, 4000); };
  $$('[data-copy-username]').forEach(b=>b.addEventListener('click',async()=>{try{await navigator.clipboard.writeText(b.dataset.copyUsername);toast('نام کاربری کپی شد.');}catch{toast('کپی خودکار در دسترس نیست.');}}));
  const linkForm = $('[data-link-form]');
  if (linkForm) {
    const wrapper=document.createElement('div');wrapper.className='link-builder-layout';linkForm.before(wrapper);wrapper.append(linkForm);
    const aside=document.createElement('aside');aside.className='link-summary-aside';const heading=document.createElement('h3');heading.textContent='خلاصهٔ لینک';aside.append(heading);const summary=$('[data-link-summary]');if(summary)aside.append(summary);wrapper.append(aside);
    const cancel=document.createElement('button');cancel.type='button';cancel.className='button secondary';cancel.textContent='بستن فرم';cancel.addEventListener('click',()=>{if(linkForm.dataset.dirty==='1'&&!confirm('فرم ذخیره نشده است. فعلاً بسته شود؟'))return;$('.link-create').open=false;});aside.append(cancel);
  }
  const chart = $('[data-activity-chart]');
  if (chart) {
    const points=JSON.parse(chart.dataset.points || '[]');
    if (!points.length) chart.innerHTML='<div class="empty-state">در این بازه تعاملی ثبت نشده است.</div>';
    else { const max=Math.max(1,...points.map(p=>p.count)); const coords=points.map((p,i)=>`${20+i*560/Math.max(1,points.length-1)},${180-p.count/max*150}`); chart.innerHTML=`<svg class="chart" viewBox="0 0 600 200" role="img" aria-label="نمودار تعداد تعامل روزانه؛ داده‌ها در جدول زیر موجود است"><path class="chart-grid" d="M20 30H580 M20 80H580 M20 130H580 M20 180H580"/><polygon class="chart-area" points="20,180 ${coords.join(' ')} ${points.length>1?'580':'20'},180"/><polyline class="chart-line" points="${coords.join(' ')}"/>${coords.map(c=>`<circle cx="${c.split(',')[0]}" cy="${c.split(',')[1]}" r="3" fill="currentColor"/>`).join('')}</svg>`; const labels=document.createElement('div'); labels.className='chart-labels'; [points[0],points.at(-1)].forEach(p=>{ const el=document.createElement('span');el.textContent=new Date(p.date).toLocaleDateString('fa-IR',{timeZone:'Asia/Tehran'});labels.append(el);});chart.append(labels); }
  }
  const sidebar = $('#sidebar'); let opener, savedOverflow = null;
  const sidebarMode = () => innerWidth < 768 ? 'mobile' : innerWidth < 1200 ? 'tablet' : 'desktop';
  let menuMode = sidebarMode();
  const syncMenu = () => {
    if (!sidebar) return;
    const open = sidebar.classList.contains('open');
    $('.mobile-backdrop')?.classList.toggle('open', open);
    $$('[data-sidebar-open]').forEach(b => b.setAttribute('aria-expanded', String(open)));
    sidebar.inert = menuMode === 'mobile' && !open;
    [$('#main-content'), $('.bottom-nav')].forEach(el => { if (el) el.inert = open; });
    if (open) {
      sidebar.setAttribute('role', 'dialog'); sidebar.setAttribute('aria-modal', 'true');
      if (savedOverflow === null) savedOverflow = document.body.style.overflow;
      document.body.style.overflow = 'hidden';
    } else {
      sidebar.removeAttribute('role'); sidebar.removeAttribute('aria-modal');
      if (savedOverflow !== null) { document.body.style.overflow = savedOverflow; savedOverflow = null; }
    }
  };
  const setMenu = (open, restoreFocus = true) => {
    if (!sidebar) return;
    open = open && menuMode !== 'desktop';
    const wasOpen = sidebar.classList.contains('open');
    if (open && !wasOpen) opener = document.activeElement;
    sidebar.classList.toggle('open', open); syncMenu();
    if (open && !wasOpen) $('[data-sidebar-close]', sidebar)?.focus();
    else if (wasOpen && !open && restoreFocus && opener?.getClientRects().length) opener.focus();
  };
  $$('[data-sidebar-open]').forEach(b => b.addEventListener('click', () => setMenu(true)));
  $$('[data-sidebar-close]').forEach(b => b.addEventListener('click', () => setMenu(false)));
  syncMenu();
  addEventListener('resize', () => {
    const mode = sidebarMode();
    if (mode === menuMode) return;
    const focusWasInSidebar = sidebar?.contains(document.activeElement);
    menuMode = mode; setMenu(false, false);
    if (mode === 'mobile' && focusWasInSidebar) $('[data-sidebar-open]')?.focus();
  });
  const closeActions = (restoreFocus = false) => $$('details.bot-action-menu[open]').forEach(menu => {
    menu.open = false; if (restoreFocus) $('summary', menu)?.focus();
  });
  document.addEventListener('click', e => { if (!e.target.closest('.bot-action-menu')) closeActions(); });
  document.addEventListener('focusin', e => { if (!e.target.closest('.bot-action-menu')) closeActions(); });
  document.addEventListener('keydown', e => {
    const sheet = $('.mobile-filter-sheet.is-open'); const modal = sidebar?.classList.contains('open') ? sidebar : sheet;
    if (e.key === 'Escape') { if (sidebar?.classList.contains('open')) setMenu(false); if (sheet) $('[data-filter-backdrop]')?.click(); closeActions(true); }
    if (e.key === 'Tab' && modal) { const controls = $$('a[href],button,input,select,textarea,summary,[tabindex="0"]', modal).filter(x => !x.disabled && x.getClientRects().length); const first = controls[0], last = controls.at(-1); if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last?.focus(); } else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first?.focus(); } }
  });
  $$('.bottom-nav a').forEach(a => { if (location.pathname.startsWith(new URL(a.href).pathname)) { a.classList.add('active'); a.setAttribute('aria-current', 'page'); } });
  const env = $('select[data-environment]');
  if (env) { env.value = document.body.dataset.environment || new URL(location).searchParams.get('environment') || 'production'; env.addEventListener('change', () => { const url = new URL(location); url.searchParams.set('environment', env.value); if (/\/admin\/bots\/.+/.test(url.pathname)) { url.pathname = '/admin/bots'; url.hash = ''; } location.assign(url); }); }
  $$('[data-logout]').forEach(b => b.addEventListener('click', async () => { const r = await fetch('/api/logout', {method:'POST'}); if (r.ok) location.assign('/'); else toast('خروج انجام نشد؛ دوباره تلاش کنید.'); }));
  const picker = $('.bot-quick-nav');
  if (picker) {
    const label = document.createElement('label'); label.className = 'mobile-section-picker'; label.textContent = 'بخش‌های بات';
    const select = document.createElement('select'); select.setAttribute('aria-label','بخش‌های بات');
    $$('a', picker).forEach(a => { const o = document.createElement('option'); o.value = a.getAttribute('href'); o.textContent = a.textContent; select.append(o); });
    label.append(select); $('.bot-layout').before(label);
    select.addEventListener('change', () => { const a = $$('a', picker).find(x => x.getAttribute('href') === select.value); a?.click(); });
    const sync = () => { select.value = $('a.is-active', picker)?.getAttribute('href') || '#bot-status'; };
    new MutationObserver(sync).observe(picker, {subtree:true, attributes:true, attributeFilter:['class']}); sync();
  }
  const enhanceTables = () => $$('table').forEach(table => {
    const headers = $$('thead th',table).map(x => x.textContent);
    $$('tbody tr',table).forEach(row => {
      if (row.dataset.enhanced || row.cells.length < 2) return; row.dataset.enhanced = '1';
      [...row.cells].forEach((cell,i) => { if (!cell.dataset.label) cell.dataset.label = headers[i] || ''; if (i >= 3 && i < row.cells.length - 1) cell.classList.add('mobile-extra'); });
      if (row.cells.length > 4) { const b = document.createElement('button'); b.type='button'; b.className='mobile-row-toggle'; b.textContent='نمایش جزئیات بیشتر'; b.setAttribute('aria-expanded','false'); b.addEventListener('click', e => { e.stopPropagation(); const open=row.classList.toggle('row-expanded'); b.setAttribute('aria-expanded',String(open)); b.textContent=open?'بستن جزئیات':'نمایش جزئیات بیشتر'; }); row.cells[row.cells.length-1].append(b); }
    });
  });
  enhanceTables(); const content = $('.page-wrap'); if (content) new MutationObserver(enhanceTables).observe(content,{childList:true,subtree:true});
  const dirty = new Set();
  $$('form[method="post"]').forEach(form => {
    form.addEventListener('input', () => { dirty.add(form); form.dataset.dirty='1'; });
    form.addEventListener('submit', async event => {
      if (event.defaultPrevented || !new URL(form.action).pathname.startsWith('/api/')) return;
      event.preventDefault(); if (form.dataset.saving) return;
      const reason = $('[name="reason"]',form), decision = $('[name="decision"]',form);
      if (reason && decision?.value === 'reject' && !reason.value.trim()) { reason.setCustomValidity('دلیل رد رسید را وارد کنید.'); reason.reportValidity(); reason.addEventListener('input', () => reason.setCustomValidity(''),{once:true}); return; }
      form.dataset.saving='1'; form.setAttribute('aria-busy','true');
      const data = new FormData(form); if (event.submitter?.name) data.set(event.submitter.name,event.submitter.value);
      const buttons = $$('button',form); buttons.forEach(b => { b.dataset.wasDisabled=String(b.disabled); b.disabled=true; });
      let feedback = $('.form-feedback',form); if (!feedback) { feedback=document.createElement('div'); feedback.className='form-feedback'; feedback.setAttribute('role','alert'); form.append(feedback); } feedback.hidden=true;
      try {
        const response=await fetch(form.action,{method:'POST',body:data,credentials:'same-origin'});
        if (!response.ok) { let message='ذخیره انجام نشد؛ دوباره تلاش کنید.'; try { const err=await response.json(); message=typeof err.detail==='string'?err.detail:message; } catch {} throw new Error(message); }
        dirty.delete(form); delete form.dataset.dirty; toast('تغییرات با موفقیت ثبت شد.');
        if (response.redirected) { const dest=new URL(response.url); if (dest.pathname===location.pathname && !dest.hash) dest.hash=location.hash; sessionStorage.setItem('advisor24-saved','1'); location.assign(dest); } else { sessionStorage.setItem('advisor24-saved','1'); location.reload(); }
      } catch (error) { feedback.textContent=error.message; feedback.hidden=false; feedback.scrollIntoView({block:'nearest'}); }
      finally { delete form.dataset.saving; form.removeAttribute('aria-busy'); buttons.forEach(b => b.disabled=b.dataset.wasDisabled==='true'); }
    });
  });
  if (sessionStorage.getItem('advisor24-saved')) { sessionStorage.removeItem('advisor24-saved'); toast('تغییرات با موفقیت ثبت شد.'); }
  addEventListener('beforeunload', e => { if (dirty.size || $('[data-link-form][data-dirty="1"]')) { e.preventDefault(); e.returnValue=''; } });
  $$('input[name*="phone"], input[name*="token"], input[name="username"], input[name*="url"], input[name*="card_number"]').forEach(x => x.dir='ltr');
  $$('input,select,textarea').forEach((el,i) => { if (!el.id) el.id=`field-${i}`; if (!el.labels?.length && !el.getAttribute('aria-label')) el.setAttribute('aria-label',el.placeholder || el.name || 'ورودی'); });
  $$('.content-editor').forEach(editor => {
    const form=$('form',editor), input=$('textarea',form), preview=$('.preview-box',editor); if (!input || !preview) return;
    const layout=document.createElement('div'); layout.className='editor-layout'; form.before(layout); layout.append(form,preview); preview.classList.add('preview-phone');
    const modes=document.createElement('div'); modes.className='editor-mode'; ['ویرایش','پیش‌نمایش'].forEach((text,i) => { const b=document.createElement('button'); b.className='button secondary'; b.type='button'; b.textContent=text; b.addEventListener('click',()=>layout.classList.toggle('is-preview',Boolean(i))); modes.append(b); }); layout.before(modes);
    const update=()=>preview.textContent=input.value; input.addEventListener('input',update); update();
  });
  $$('img.receipt-preview,img.receipt-thumb').forEach(img => img.addEventListener('error',()=> { if (img.nextElementSibling?.dataset.retryImage) return; const retry=document.createElement('button'); retry.type='button'; retry.className='button secondary'; retry.dataset.retryImage='1'; retry.textContent='بارگیری مجدد رسید'; retry.onclick=e=>{e.preventDefault();img.src=new URL(img.src).pathname+'?retry='+Date.now();retry.remove();};img.after(retry); }));
  $$('[data-number]').forEach(el => el.textContent=new Intl.NumberFormat('fa-IR').format(Number(el.dataset.number)));
  $$('[data-date]').forEach(el => { const raw=el.dataset.date; const d=new Date(raw.includes('Z') || /[+]\d\d:\d\d$/.test(raw)?raw:raw.replace(' ','T')+'Z'); if (!isNaN(d)) { el.textContent=new Intl.DateTimeFormat('fa-IR',{dateStyle:'medium',timeStyle:'short',timeZone:'Asia/Tehran'}).format(d); el.title=raw; } });
})();
(() => {
  document.querySelectorAll('[data-order-id]').forEach(a=>a.addEventListener('click',e=>{if(matchMedia('(max-width:767px)').matches){e.preventDefault();location.assign('/admin/orders/'+a.dataset.orderId);}}));
  const form=document.querySelector('#bot-contact form');
  if(form){const preview=document.createElement('div');preview.className='preview-phone';preview.setAttribute('aria-label','پیش‌نمایش اطلاعات مشاور');form.after(preview);const update=()=>{preview.replaceChildren();const title=document.createElement('b');title.textContent='دستیار هوشمند '+form.elements.advisor_name.value;const body=document.createElement('p');body.textContent='خوش آمدید. برای جست‌وجوی ملک همراه شما هستم.';const phone=document.createElement('bdi');phone.textContent=form.elements.advisor_phone.value;preview.append(title,body,phone);};form.addEventListener('input',update);update();}
  const plan=document.querySelector('#plan-form form');
  if(plan){const output=document.createElement('output');output.className='plan-live-preview';output.setAttribute('aria-live','polite');plan.before(output);const update=()=>{output.textContent=Number(plan.elements.duration_value.value||0).toLocaleString('fa-IR')+' '+(plan.elements.duration_unit.value==='month'?'ماهه':'روزه')+' — '+Number(plan.elements.price.value||0).toLocaleString('fa-IR')+' تومان';};plan.addEventListener('input',update);document.querySelectorAll('[data-edit-plan]').forEach(b=>b.addEventListener('click',update));update();}
})();
