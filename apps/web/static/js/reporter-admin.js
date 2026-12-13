(() => {
  'use strict';

  // Form submit: disable button while submitting
  document.querySelectorAll('.reporter-secure-form').forEach(form => form.addEventListener('submit', () => {
    const button = form.querySelector('button[type="submit"],button:not([type])');
    if (button) { button.disabled = true; button.textContent = 'در حال بررسی…'; }
  }));

  // AI Chat reporter status: fetch from data-endpoint and render inline cards
  const statusRoot = document.getElementById('ai-chat-reporter-status');
  if (statusRoot && statusRoot.dataset.endpoint) {
    (async () => {
      const grid = statusRoot.querySelector('.ai-status-grid');
      const label = (key, fallback) => {
        const map = {
          inactive: 'غیرفعال', active: 'فعال', not_configured: 'ثبت نشده',
          verified: 'تأیید شده', pending: 'در انتظار', disabled: 'غیرفعال',
        };
        return map[key] || key || fallback;
      };
      try {
        const response = await fetch(statusRoot.dataset.endpoint, { credentials: 'same-origin' });
        if (!response.ok) throw new Error();
        const data = await response.json();
        const reporter = data.reporter || {};
        const configured = reporter.configured === true;
        const cards = [];
        cards.push(`<div class="ai-status-card"><small>ثبت شده</small><b>${configured ? 'بله' : 'خیر'}</b></div>`);
        cards.push(`<div class="ai-status-card"><small>وضعیت</small><b>${label(reporter.status, '—')}</b></div>`);
        cards.push(`<div class="ai-status-card"><small>اتصال</small><b>${label(reporter.connection_status, '—')}</b></div>`);
        if (reporter.bale_bot_id) {
          cards.push(`<div class="ai-status-card"><small>شناسه بله</small><b dir="ltr">${reporter.bale_bot_id}</b></div>`);
        }
        if (reporter.username) {
          cards.push(`<div class="ai-status-card"><small>نام کاربری</small><b>@${reporter.username}</b></div>`);
        }
        if (reporter.verified_at) {
          cards.push(`<div class="ai-status-card"><small>آخرین تأیید</small><b>${reporter.verified_at}</b></div>`);
        }
        grid.innerHTML = cards.join('');
      } catch {
        grid.innerHTML = '<div class="ai-status-card"><small>وضعیت</small><b>دریافت ناموفق بود</b></div>';
      }
    })();
  }

  // Operational logs panel (existing functionality)
  const root = document.querySelector('[data-operational-logs]');
  if (!root) return;
  root.innerHTML = '<form class="management-filters"><label>سطح<select name="level"><option value="">همه</option><option>INFO</option><option>WARNING</option><option>ERROR</option></select></label><label>دسته<input name="category"></label><label>جستجو<input name="q" type="search"></label><label>از<input type="date" name="start"></label><label>تا<input type="date" name="end"></label><button class="button secondary">اعمال / تازه‌سازی</button></form><p role="status" data-meta></p><div data-rows></div><div class="pagination"><button class="button ghost small" data-prev>قبلی</button><span data-page></span><button class="button ghost small" data-next>بعدی</button></div>';
  let page = 1, pages = 1;
  const load = async () => {
    const params = new URLSearchParams(new FormData(root.querySelector('form')));
    params.set('page', page);
    params.set('page_size', '25');
    const meta = root.querySelector('[data-meta]');
    meta.textContent = 'در حال دریافت…';
    try {
      const response = await fetch(root.dataset.endpoint + '?' + params, { credentials: 'same-origin' });
      if (!response.ok) throw new Error();
      const data = await response.json();
      pages = Math.max(1, Math.ceil(data.total / data.page_size));
      meta.textContent = data.total.toLocaleString('fa-IR') + ' رویداد';
      const rows = root.querySelector('[data-rows]');
      rows.replaceChildren();
      for (const row of data.logs) {
        const item = document.createElement('details');
        const summary = document.createElement('summary');
        summary.textContent = `${row.timestamp} · ${row.level} · ${row.category} · ${row.message}`;
        const pre = document.createElement('pre');
        pre.style.whiteSpace = 'pre-wrap';
        pre.style.overflowWrap = 'anywhere';
        pre.textContent = `${row.bot_id}\n${row.technical_detail || 'بدون جزئیات بیشتر'}\n${row.correlation_id || ''}`;
        item.append(summary, pre);
        rows.append(item);
      }
      if (!data.logs.length) rows.textContent = 'رویدادی ثبت نشده است.';
      root.querySelector('[data-page]').textContent = `صفحه ${page} از ${pages}`;
      root.querySelector('[data-prev]').disabled = page <= 1;
      root.querySelector('[data-next]').disabled = page >= pages;
    } catch {
      meta.textContent = 'دریافت لاگ‌ها ناموفق بود.';
    }
  };
  root.querySelector('form').addEventListener('submit', event => { event.preventDefault(); page = 1; load(); });
  root.querySelector('[data-prev]').addEventListener('click', () => { if (page > 1) { page--; load(); } });
  root.querySelector('[data-next]').addEventListener('click', () => { if (page < pages) { page++; load(); } });
  load();
})();
