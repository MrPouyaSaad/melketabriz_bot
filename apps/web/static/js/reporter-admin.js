(() => {
  'use strict';

  const BOT_LABELS = {
    central: 'بات گزارشگر مرکزی Advisor24',
    ai_chat: 'بات گزارشگر اختصاصی AI Chat',
  };
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

  /* Modal: token change / add admin */
  const tokenModal = $('#rp-token-modal');
  const adminModal = $('#rp-admin-modal');
  const setupModal = (modal, form, openerSelector) => {
    if (!modal || !form) return;
    $$(openerSelector).forEach(button => {
      button.addEventListener('click', () => {
        const key = button.dataset.openToken || button.dataset.openAdmin;
        const suffix = button.dataset.openToken ? '/token' : '/admins';
        form.action = `/api/admin/reporter/${key}${suffix}`;
        $$('[data-modal-bot]', form).forEach(node => { node.textContent = BOT_LABELS[key] || key; });
        if (typeof modal.showModal === 'function') modal.showModal();
        else modal.setAttribute('open', '');
        const first = form.querySelector('input:not([type="hidden"]):not([type="hidden"])');
        if (first) first.focus();
      });
    });
    $$('[data-close-modal]', modal).forEach(button => {
      button.addEventListener('click', () => modal.close ? modal.close() : modal.removeAttribute('open'));
    });
    modal.addEventListener('click', event => {
      if (event.target === modal) modal.close ? modal.close() : modal.removeAttribute('open');
    });
  };
  setupModal(tokenModal, $('#rp-token-form'), '[data-open-token]');
  setupModal(adminModal, $('#rp-admin-form'), '[data-open-admin]');

  /* Per-bot tabs */
  const activateView = (botKey, view, scroll = false) => {
    const bot = document.getElementById(`bot-${botKey}`);
    if (!bot) return;
    $$(`[data-rp-tab="${botKey}"]`, bot).forEach(tab => {
      const active = tab.dataset.rpView === view;
      tab.classList.toggle('is-active', active);
      tab.setAttribute('aria-selected', String(active));
    });
    $$(`[data-rp-panel="${botKey}"]`, bot).forEach(panel => {
      panel.classList.toggle('is-active', panel.dataset.rpViewPanel === view);
    });
    if (scroll) {
      const nav = $('.rp-tabs', bot);
      if (nav) nav.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  };
  $$('[data-rp-tab]').forEach(tab => {
    tab.addEventListener('click', () => activateView(tab.dataset.rpTab, tab.dataset.rpView));
  });
  $$('[data-rp-open-view]').forEach(button => {
    button.addEventListener('click', () => activateView(button.dataset.rpOpenView, button.dataset.rpTarget, true));
  });

  /* Confirm destructive forms */
  $$('form[data-confirm]').forEach(form => {
    form.addEventListener('submit', event => {
      if (!window.confirm(form.dataset.confirm || 'ادامه می‌دهید؟')) event.preventDefault();
    });
  });

  /* Loading state + duplicate submit guard */
  $$('form').forEach(form => {
    if (form.id === 'rp-token-form' || form.id === 'rp-admin-form') return;
    form.addEventListener('submit', event => {
      if (event.defaultPrevented) return;
      if (form.dataset.submitting === '1') { event.preventDefault(); return; }
      form.dataset.submitting = '1';
      const button = form.querySelector('button[type="submit"], button:not([type])');
      if (button) {
        button.classList.add('is-loading');
        button.setAttribute('aria-busy', 'true');
        const label = button.textContent;
        if (label && button.classList.contains('rp-btn')) button.textContent = 'در حال انجام…';
      }
    });
  });

  /* Copy invite links */
  $$('[data-copy]').forEach(button => {
    button.addEventListener('click', async () => {
      const value = button.dataset.copy || '';
      const original = button.textContent;
      try {
        await navigator.clipboard.writeText(value);
        button.textContent = 'کپی شد';
        button.classList.add('is-copied');
        setTimeout(() => { button.textContent = original; button.classList.remove('is-copied'); }, 1600);
      } catch {
        window.prompt('لینک را کپی کنید:', value);
      }
    });
  });

  /* Operational logs (kept from previous page) */
  const root = $('[data-operational-logs]');
  if (!root) return;
  root.innerHTML = '<form class="management-filters rp-log-filters"><label>سطح<select name="level"><option value="">همه</option><option>INFO</option><option>WARNING</option><option>ERROR</option></select></label><label>دسته<input name="category"></label><label>جستجو<input name="q" type="search"></label><label>از<input type="date" name="start"></label><label>تا<input type="date" name="end"></label><button class="button secondary">اعمال / تازه‌سازی</button></form><p role="status" data-meta></p><div data-rows class="rp-log-rows"></div><div class="pagination"><button class="button ghost small" data-prev>قبلی</button><span data-page></span><button class="button ghost small" data-next>بعدی</button></div>';
  let page = 1;
  let pages = 1;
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
