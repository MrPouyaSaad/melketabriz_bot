/* Shared interactions. Business actions continue to use the authenticated APIs. */
(() => {
  const $ = (s, root = document) => root.querySelector(s);
  const $$ = (s, root = document) => [...root.querySelectorAll(s)];
  // Dashboard data is rendered into HTML attributes.  A malformed/empty
  // payload must not abort the rest of the page (the old code stopped here,
  // leaving the donut and bar charts invisible).
  const chartData = (raw, label) => {
    try {
      const value = JSON.parse(raw || '[]');
      if (!Array.isArray(value)) throw new TypeError(`${label} is not an array`);
      return value;
    } catch (error) {
      console.error(`[dashboard] invalid ${label} data`, error);
      return [];
    }
  };
  const icons = {home:'M3 10 12 3l9 7v10H3Z M9 20v-7h6v7',bot:'M5 7h14v13H5Z M12 3v4 M8 12h1 M15 12h1 M9 16h6 M2 11v5 M22 11v5',users:'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2 M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8 M22 21v-2a4 4 0 0 0-3-3.87 M16 3.13a4 4 0 0 1 0 7.75',receipt:'M5 3h14v18l-3-2-4 2-4-2-3 2Z M8 8h8 M8 12h8',calendar:'M4 5h16v16H4Z M8 2v6 M16 2v6 M4 11h16',tag:'M3 3h8l10 10-8 8L3 11Z M7 7h.01',chart:'M4 3v18h17 M8 16v-5 M13 16V7 M18 16v-9',message:'M3 4h18v13H8l-5 4Z M7 8h10 M7 12h7',layers:'m12 3 10 5-10 5L2 8Z M2 12l10 5 10-5 M2 16l10 5 10-5',settings:'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8 M12 2v3 M12 19v3 M2 12h3 M19 12h3 M5 5l2 2 M17 17l2 2 M5 19l2-2 M17 7l2-2',help:'M9 8a3 3 0 1 1 5 2c-2 1-2 2-2 4 M12 17h.01 M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20',activity:'M2 12h5l3-8 4 16 3-8h5',menu:'M4 6h16 M4 12h16 M4 18h16',logout:'M10 4H4v16h6 M9 12h12 M17 8l4 4-4 4'};
  $$('[data-icon]').forEach(el => { el.innerHTML = `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${icons[el.dataset.icon] || icons.bot}"/></svg>`; });
  const toast = message => { const el = $('.toast'); if (!el) return; el.textContent = message; el.hidden = false; setTimeout(() => el.hidden = true, 4000); };
  $$('[data-copy-username]').forEach(b=>b.addEventListener('click',async()=>{try{await navigator.clipboard.writeText(b.dataset.copyUsername);toast('نام کاربری کپی شد.');}catch{toast('کپی خودکار در دسترس نیست.');}}));
  const linkForm = $('[data-link-form]');
  if (linkForm && !linkForm.closest('.link-builder-v2')) {
    const wrapper=document.createElement('div');wrapper.className='link-builder-layout';linkForm.before(wrapper);wrapper.append(linkForm);
    const aside=document.createElement('aside');aside.className='link-summary-aside';const heading=document.createElement('h3');heading.textContent='خلاصهٔ لینک';aside.append(heading);const summary=$('[data-link-summary]');if(summary)aside.append(summary);wrapper.append(aside);
    const cancel=document.createElement('button');cancel.type='button';cancel.className='button secondary';cancel.textContent='بستن فرم';cancel.addEventListener('click',()=>{if(linkForm.dataset.dirty==='1'&&!confirm('فرم ذخیره نشده است. فعلاً بسته شود؟'))return;$('.link-create').open=false;});aside.append(cancel);
  }
  const chart = $('[data-activity-chart]');
  if (chart) {
    const points = chartData(chart.dataset.points, 'activity');
    chart.innerHTML = '';
    const legend = document.createElement('div');
    legend.className = 'chart-legend';
    legend.innerHTML = '<span><i></i>تعامل روزانه</span>';
    chart.append(legend);
    if (!points.length) {
      chart.classList.add('is-empty');
      chart.innerHTML += '<div class="dashboard-empty chart-empty"><span aria-hidden="true">◷</span><b>داده‌ای برای بازه انتخاب‌شده وجود ندارد.</b><small>نمودار پس از ثبت تعامل جدید به‌روز می‌شود.</small></div>';
      const summary = $('[data-chart-summary]');
      if (summary) summary.textContent = 'در بازه انتخاب‌شده هیچ تعاملی ثبت نشده است.';
    } else {
      const width = 760;
      const height = 320;
      const left = 58;
      const right = 24;
      const top = 24;
      const bottom = 54;
      const plotWidth = width - left - right;
      const plotHeight = height - top - bottom;
      const maxValue = Math.max(1, ...points.map(point => Number(point.count) || 0));
      const step = maxValue > 20 ? Math.ceil(maxValue / 4 / 10) * 10 : maxValue > 5 ? Math.ceil(maxValue / 4) : 1;
      const axisMax = Math.max(step * 4, Math.ceil(maxValue / step) * step);
      const coords = points.map((point, index) => ({
        x: points.length === 1 ? left + plotWidth / 2 : left + (index * plotWidth / (points.length - 1)),
        y: top + plotHeight - ((Number(point.count) || 0) / axisMax * plotHeight),
        ...point
      }));
      const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
      svg.setAttribute('preserveAspectRatio', 'none');
      svg.setAttribute('class', 'activity-line-chart');
      svg.setAttribute('role', 'img');
      svg.setAttribute('aria-label', `نمودار روزانه؛ ${points.reduce((sum, point) => sum + (Number(point.count) || 0), 0)} تعامل در بازه انتخاب‌شده`);
      const defs = document.createElementNS('http://www.w3.org/2000/svg', 'defs');
      defs.innerHTML = '<linearGradient id="activityArea" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="#10B981" stop-opacity=".32"/><stop offset="100%" stop-color="#10B981" stop-opacity=".02"/></linearGradient>';
      svg.append(defs);
      for (let index = 0; index <= 4; index += 1) {
        const y = top + (plotHeight * index / 4);
        const value = axisMax - (axisMax * index / 4);
        const grid = document.createElementNS('http://www.w3.org/2000/svg', 'line');
        grid.setAttribute('x1', left); grid.setAttribute('x2', width - right); grid.setAttribute('y1', y); grid.setAttribute('y2', y);
        grid.setAttribute('class', 'chart-grid-line');
        svg.append(grid);
        const label = document.createElementNS('http://www.w3.org/2000/svg', 'text');
        label.setAttribute('x', left - 12); label.setAttribute('y', y + 4); label.setAttribute('text-anchor', 'end'); label.setAttribute('class', 'chart-axis-label');
        label.textContent = new Intl.NumberFormat('fa-IR', {maximumFractionDigits: 0}).format(Math.round(value));
        svg.append(label);
      }
      const linePath = coords.map((point, index) => {
        if (index === 0) return `M ${point.x} ${point.y}`;
        const previous = coords[index - 1];
        const controlX = (previous.x + point.x) / 2;
        return `C ${controlX} ${previous.y}, ${controlX} ${point.y}, ${point.x} ${point.y}`;
      }).join(' ');
      const areaPath = `${linePath} L ${coords.at(-1).x} ${top + plotHeight} L ${coords[0].x} ${top + plotHeight} Z`;
      const area = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      area.setAttribute('d', areaPath); area.setAttribute('fill', 'url(#activityArea)'); area.setAttribute('class', 'activity-area');
      svg.append(area);
      const line = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      line.setAttribute('d', linePath); line.setAttribute('fill', 'none'); line.setAttribute('class', 'activity-line');
      svg.append(line);
      const labelCount = Math.min(5, points.length);
      const labelIndexes = new Set(Array.from({length: labelCount}, (_, index) => labelCount === 1 ? 0 : Math.round(index * (points.length - 1) / (labelCount - 1))));
      coords.forEach((point, index) => {
        if (labelIndexes.has(index)) {
          const dateLabel = document.createElementNS('http://www.w3.org/2000/svg', 'text');
          dateLabel.setAttribute('x', point.x); dateLabel.setAttribute('y', height - 18); dateLabel.setAttribute('text-anchor', 'middle'); dateLabel.setAttribute('class', 'chart-axis-label');
          dateLabel.textContent = new Date(`${point.date}T12:00:00`).toLocaleDateString('fa-IR', {month: 'short', day: 'numeric', timeZone: 'Asia/Tehran'});
          svg.append(dateLabel);
        }
        const dot = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
        dot.setAttribute('cx', point.x); dot.setAttribute('cy', point.y); dot.setAttribute('r', '5');
        dot.setAttribute('class', 'activity-dot-chart'); dot.setAttribute('tabindex', '0');
        dot.setAttribute('aria-label', `${new Date(`${point.date}T12:00:00`).toLocaleDateString('fa-IR')}، ${new Intl.NumberFormat('fa-IR').format(point.count)} تعامل`);
        dot.dataset.tooltipDate = new Date(`${point.date}T12:00:00`).toLocaleDateString('fa-IR', {year: 'numeric', month: 'long', day: 'numeric'});
        dot.dataset.tooltipValue = new Intl.NumberFormat('fa-IR').format(point.count);
        svg.append(dot);
      });
      chart.append(svg);
      const tooltip = document.createElement('div');
      tooltip.className = 'chart-tooltip';
      tooltip.setAttribute('aria-hidden', 'true');
      chart.append(tooltip);
      const showTooltip = (dot) => {
        const chartRect = chart.getBoundingClientRect();
        const dotRect = dot.getBoundingClientRect();
        tooltip.innerHTML = `<small>${dot.dataset.tooltipDate}</small><b>${dot.dataset.tooltipValue} تعامل</b>`;
        tooltip.style.left = `${Math.max(8, Math.min(chartRect.width - 132, dotRect.left - chartRect.left - 62))}px`;
        tooltip.style.top = `${Math.max(38, dotRect.top - chartRect.top - 68)}px`;
        tooltip.classList.add('is-visible');
        tooltip.setAttribute('aria-hidden', 'false');
      };
      chart.querySelectorAll('.activity-dot-chart').forEach(dot => {
        dot.addEventListener('mouseenter', () => showTooltip(dot));
        dot.addEventListener('focus', () => showTooltip(dot));
        dot.addEventListener('mouseleave', () => tooltip.classList.remove('is-visible'));
        dot.addEventListener('blur', () => tooltip.classList.remove('is-visible'));
      });
      const total = points.reduce((sum, point) => sum + (Number(point.count) || 0), 0);
      const summary = $('[data-chart-summary]');
      if (summary) summary.textContent = `جمع تعامل‌های ثبت‌شده در بازه: ${new Intl.NumberFormat('fa-IR').format(total)}؛ بیشترین روز دارای ${new Intl.NumberFormat('fa-IR').format(maxValue)} تعامل بوده است.`;
    }
  }
  const donut = $('[data-donut-chart]');
  if (donut) {
    const values = chartData(donut.dataset.values, 'bot status');
    const total = values.reduce((sum, item) => sum + (Number(item.count) || 0), 0);
    const palette = ['#10B981', '#6366F1', '#0EA5E9', '#F59E0B', '#EC4899', '#8B5CF6'];
    if (!total) {
      donut.innerHTML = '<div class="dashboard-empty donut-empty"><span aria-hidden="true">◌</span><b>باتی در این محیط وجود ندارد.</b></div>';
      const legend = $('[data-donut-legend]');
      if (legend) legend.innerHTML = '<span class="donut-empty-label">دادهٔ وضعیتی ثبت نشده است.</span>';
    } else {
      let offset = 0;
      const segments = values.map((item, index) => {
        const count = Number(item.count) || 0;
        const percent = count / total * 100;
        const segment = `<circle cx="110" cy="110" r="72" fill="none" stroke="${palette[index % palette.length]}" stroke-width="18" pathLength="100" stroke-dasharray="${percent} ${100 - percent}" stroke-dashoffset="${-offset}" class="donut-segment"><title>${item.label}: ${new Intl.NumberFormat('fa-IR').format(count)}</title></circle>`;
        offset += percent;
        return segment;
      }).join('');
      donut.innerHTML = `<svg viewBox="0 0 220 220" aria-label="مجموع ${new Intl.NumberFormat('fa-IR').format(total)} بات"><g transform="rotate(-90 110 110)">${segments}</g><text x="110" y="104" text-anchor="middle" class="donut-total">${new Intl.NumberFormat('fa-IR').format(total)}</text><text x="110" y="128" text-anchor="middle" class="donut-caption">بات</text></svg>`;
      const legend = $('[data-donut-legend]');
      if (legend) {
        legend.innerHTML = values.map((item, index) => `<div class="donut-legend-row"><span><i style="background:${palette[index % palette.length]}"></i>${item.label}</span><b>${new Intl.NumberFormat('fa-IR').format(item.count)}</b></div>`).join('');
      }
    }
  }
  const barChart = $('[data-bar-chart]');
  if (barChart) {
    const values = chartData(barChart.dataset.values, 'request categories');
    if (!values.length) {
      barChart.innerHTML = '<div class="dashboard-empty chart-empty"><span aria-hidden="true">▥</span><b>فعالیتی در این بازه ثبت نشده است.</b><small>دادهٔ دسته‌بندی پس از دریافت رویداد نمایش می‌گیرد.</small></div>';
    } else {
      const width = 640;
      const height = 280;
      const labelX = 610;
      const barStart = 76;
      const barWidth = 500;
      const rowHeight = 42;
      const top = 24;
      const maxValue = Math.max(1, ...values.map(item => Number(item.count) || 0));
      const palette = ['#10B981', '#6366F1', '#0EA5E9', '#F59E0B', '#EC4899', '#8B5CF6'];
      let svg = `<svg class="bar-chart-svg" viewBox="0 0 ${width} ${height}" aria-label="توزیع نوع فعالیت‌ها">`;
      values.forEach((item, index) => {
        const count = Number(item.count) || 0;
        const y = top + index * rowHeight;
        const barLength = count / maxValue * barWidth;
        svg += `<g class="bar-chart-row"><rect x="${barStart}" y="${y}" width="${barWidth}" height="24" rx="8" class="bar-chart-track"></rect><rect x="${barStart}" y="${y}" width="${barLength}" height="24" rx="8" fill="${palette[index % palette.length]}" class="bar-chart-bar"><title>${item.label}: ${new Intl.NumberFormat('fa-IR').format(count)}</title></rect><text x="${labelX}" y="${y + 17}" text-anchor="end" class="bar-chart-label">${item.label}</text><text x="${barStart + barLength + 12}" y="${y + 17}" class="bar-chart-value">${new Intl.NumberFormat('fa-IR').format(count)}</text></g>`;
      });
      svg += '</svg>';
      barChart.innerHTML = svg;
    }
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
    if (open && !wasOpen) ($('.nav-link[href]', sidebar) || $('.brand', sidebar) || sidebar)?.focus();
    else if (wasOpen && !open && restoreFocus && opener?.getClientRects().length) opener.focus();
  };
  $$('[data-sidebar-open]').forEach(b => b.addEventListener('click', () => setMenu(true)));
  $$('[data-sidebar-close]').forEach(b => b.addEventListener('click', () => setMenu(false)));
  $$('.sidebar .nav-link[href], .sidebar .brand').forEach(link => link.addEventListener('click', () => {
    if (menuMode === 'mobile') setMenu(false, false);
  }));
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
  $$('[data-logout]').forEach(b => b.addEventListener('click', async () => { const cookieName = document.body.dataset.csrfCookie || 'advisor24_csrf'; const csrf = document.cookie.split('; ').find(x => x.startsWith(cookieName + '='))?.split('=').slice(1).join('=') || document.querySelector('input[name="csrf_token"]')?.value || ''; try { const r = await fetch('/api/logout', {method:'POST', headers:{'X-CSRF-Token':decodeURIComponent(csrf)}}); if (r.ok) location.assign('/'); else toast('خروج انجام نشد؛ دوباره تلاش کنید.'); } catch { toast('ارتباط قطع است؛ خروج انجام نشد.'); } }));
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
  $$('form[method="post"]:not([data-native-submit])').forEach(form => {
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
