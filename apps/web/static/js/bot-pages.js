/* تب‌های صفحهٔ بات گزارشگر و نمایش وضعیت گزارشگر AI Chat */
(() => {
  const tabs = [...document.querySelectorAll('[data-reporter-tab]')];
  const panels = [...document.querySelectorAll('[data-reporter-panel]')];

  const activate = (key, pushHash) => {
    if (!tabs.some(tab => tab.dataset.reporterTab === key)) return;
    tabs.forEach(tab => {
      const active = tab.dataset.reporterTab === key;
      tab.classList.toggle('is-active', active);
      tab.setAttribute('aria-selected', String(active));
      tab.tabIndex = active ? 0 : -1;
    });
    panels.forEach(panel => panel.classList.toggle('is-active', panel.dataset.reporterPanel === key));
    if (pushHash) history.replaceState(null, '', key === 'central' ? location.pathname + location.search : '#ai-chat');
  };

  if (tabs.length && panels.length) {
    tabs.forEach((tab, index) => {
      tab.addEventListener('click', () => activate(tab.dataset.reporterTab, true));
      tab.addEventListener('keydown', event => {
        if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
        event.preventDefault();
        const step = event.key === 'ArrowRight' ? -1 : 1;
        const next = tabs[(index + step + tabs.length) % tabs.length];
        activate(next.dataset.reporterTab, true);
        next.focus();
      });
    });
    const wanted = location.hash === '#ai-chat' || location.hash === '#ai-chat-reporter' ? 'ai-chat' : 'central';
    activate(wanted, false);
  }

  const root = document.querySelector('#ai-chat-reporter-status');
  if (!root || !root.dataset.endpoint) return;

  const pill = (tone, text) => `<span class="status-pill ${tone}">${text}</span>`;
  const card = (label, value, hint) => `<div class="ai-status-card"><small>${label}</small><b>${value}</b>${hint ? `<span>${hint}</span>` : ''}</div>`;

  const render = data => {
    const bot = data.reporter || {};
    const admins = Array.isArray(data.admins) ? data.admins : [];
    const statusText = bot.status === 'active' ? 'فعال' : 'غیرفعال';
    const statusTone = bot.status === 'active' ? 'success' : 'neutral';
    const connTone = bot.connection_status === 'verified' ? 'success' : 'neutral';
    const connText = bot.connection_status === 'verified' ? 'تأیید شده' : (bot.configured ? 'نیازمند بررسی' : 'ثبت نشده');

    const cards = [
      card('وضعیت ارسال', pill(statusTone, statusText), bot.configured ? '' : 'توکن ثبت نشده'),
      card('اتصال بله', pill(connTone, connText), bot.verified_at ? `آخرین تأیید: ${bot.verified_at}` : ''),
      card('نام کاربری', bot.username ? `@${bot.username}` : '—', bot.display_name || ''),
      card('شناسه بله', bot.bale_bot_id || '—', 'ادمین‌های مجاز: ' + admins.length.toLocaleString('fa-IR')),
    ].join('');

    const adminRows = admins.length
      ? admins.map(admin => `<li><code dir="ltr">${admin.bale_user_id} · ${admin.bale_chat_id}</code>${pill(admin.status === 'active' ? 'success' : 'neutral', admin.status === 'active' ? 'تأیید شده' : 'در انتظار تأیید')}</li>`).join('')
      : '<li class="ai-empty">هنوز ادمینی ثبت نشده است.</li>';

    root.innerHTML = `<div class="ai-status-grid">${cards}</div><ul class="ai-admin-list">${adminRows}</ul>`;
  };

  fetch(root.dataset.endpoint, { credentials: 'same-origin' })
    .then(response => (response.ok ? response.json() : Promise.reject()))
    .then(render)
    .catch(() => {
      root.innerHTML = '<div class="ai-status-card"><small>وضعیت</small><b>دریافت وضعیت ناموفق بود</b><span>صفحه را دوباره بارگذاری کنید.</span></div>';
    });
})();
