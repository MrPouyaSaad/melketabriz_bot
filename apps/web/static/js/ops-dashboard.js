(() => {
  const root = document.querySelector('#ops-dashboard');
  if (!root) return;
  const $ = (selector) => root.querySelector(selector);
  const filters = $('[data-filters]');
  let page = 1;
  let pages = 1;
  const text = (tag, value, className) => {
    const node = document.createElement(tag);
    node.textContent = value == null || value === '' ? '—' : String(value);
    if (className) node.className = className;
    return node;
  };
  const date = (value) => {
    if (!value) return '—';
    const parsed = new Date(value);
    return Number.isNaN(parsed.valueOf()) ? '—' : new Intl.DateTimeFormat('fa-IR', { dateStyle: 'short', timeStyle: 'medium', timeZone: 'Asia/Tehran' }).format(parsed);
  };
  const option = (select, value, label) => {
    if ([...select.options].some((entry) => entry.value === value)) return;
    const item = document.createElement('option'); item.value = value; item.textContent = label || value; select.append(item);
  };
  const loadOverview = async () => {
    const hours = root.querySelector('[data-window]').value;
    const response = await fetch(`${root.dataset.overview}?hours=${encodeURIComponent(hours)}`, { credentials: 'same-origin', headers: { Accept: 'application/json' } });
    if (!response.ok) throw new Error('دریافت نمای کلی ناموفق بود.');
    const data = await response.json();
    $('[data-release]').textContent = data.release_version || 'نامشخص';
    for (const [key, value] of Object.entries(data.totals || {})) {
      const node = root.querySelector(`[data-kpi="${key}"]`);
      if (node) node.textContent = Number(value || 0).toLocaleString('fa-IR');
    }
    const services = $('[data-services]'); services.replaceChildren();
    for (const service of data.services || []) {
      const card = document.createElement('article'); card.className = 'ops-service';
      const dot = document.createElement('span'); dot.className = `ops-dot ${service.state}`; dot.setAttribute('aria-hidden', 'true');
      const content = document.createElement('div'); content.append(text('strong', `${service.service} · ${service.state}`), text('small', service.basis));
      card.append(dot, content); services.append(card);
    }
    const trend = $('[data-trend]'); trend.replaceChildren();
    const max = Math.max(1, ...(data.trends || []).flatMap((item) => [item.errors, item.warnings]));
    for (const item of data.trends || []) {
      const column = document.createElement('div'); column.className = 'ops-trend-column';
      const bars = document.createElement('div'); bars.className = 'ops-bars';
      for (const [kind, value] of [['error', item.errors], ['warning', item.warnings]]) {
        const bar = document.createElement('span'); bar.className = `ops-bar ${kind}`; bar.style.height = `${Math.max(2, (Number(value) / max) * 76)}px`; bar.title = `${kind}: ${value}`; bars.append(bar);
      }
      column.append(bars, text('small', item.label)); trend.append(column);
    }
    const serviceSelect = filters.elements.service; const categorySelect = filters.elements.category;
    for (const value of data.services_filter || []) option(serviceSelect, value);
    for (const value of data.categories || []) option(categorySelect, value, value);
    const bots = $('[data-bots]'); bots.replaceChildren();
    for (const bot of data.bots || []) {
      const row = document.createElement('tr');
      for (const value of [bot.display_name ? `${bot.display_name} · ${bot.bot_id}` : bot.bot_id, bot.status, bot.desired_status, date(bot.last_successful_poll_at), bot.last_runtime_error]) row.append(text('td', value));
      bots.append(row);
    }
    if (!bots.children.length) { const row = document.createElement('tr'); const cell = text('td', 'باتی ثبت نشده است.'); cell.colSpan = 5; row.append(cell); bots.append(row); }
  };
  const loadEvents = async () => {
    const params = new URLSearchParams();
    for (const [key, value] of new FormData(filters)) { const clean = String(value).trim(); if (clean) params.set(key, clean); }
    params.set('page', page); params.set('page_size', '25');
    const state = $('[data-state]'); state.classList.remove('is-error'); state.textContent = 'در حال دریافت رویدادها…';
    try {
      const response = await fetch(`${root.dataset.events}?${params}`, { credentials: 'same-origin', headers: { Accept: 'application/json' } });
      if (!response.ok) throw new Error('دسترسی یا ارتباط با API برقرار نشد.');
      const data = await response.json(); pages = Number(data.pages || 1);
      const rows = $('[data-rows]'); rows.replaceChildren();
      for (const event of data.events || []) {
        const row = document.createElement('tr');
        row.append(text('td', date(event.timestamp)));
        const level = document.createElement('td'); level.append(text('span', event.level, `ops-level ${event.level}`)); row.append(level);
        row.append(text('td', `${event.service} / ${event.component}`));
        const description = document.createElement('td'); const details = document.createElement('details');
        details.append(text('summary', event.category_label || event.message));
        const detail = document.createElement('pre');
        detail.textContent = [event.category, event.error_type, event.technical_detail, `Correlation: ${event.correlation_id}`, `HTTP: ${event.http_status || '—'}`, `Release: ${event.release_version}`].filter(Boolean).join('\n');
        details.append(detail); description.append(details); row.append(description);
        row.append(text('td', event.bot_id), text('td', event.http_status), text('td', event.release_version)); rows.append(row);
      }
      if (!rows.children.length) { const row = document.createElement('tr'); const cell = text('td', 'در این بازه رویدادی پیدا نشد.'); cell.colSpan = 7; row.append(cell); rows.append(row); }
      state.textContent = `${Number(data.total || 0).toLocaleString('fa-IR')} رویداد · صفحهٔ ${page} از ${pages}`;
      $('[data-page]').textContent = `صفحهٔ ${page} از ${pages}`;
      $('[data-prev]').disabled = page <= 1; $('[data-next]').disabled = page >= pages;
    } catch (error) { state.textContent = error.message || 'دریافت رویدادها ناموفق بود.'; state.classList.add('is-error'); }
  };
  const refresh = async () => {
    root.setAttribute('aria-busy', 'true');
    try { await loadOverview(); await loadEvents(); }
    catch (error) { $('[data-state]').textContent = error.message || 'بارگذاری داشبورد ناموفق بود.'; $('[data-state]').classList.add('is-error'); }
    finally { root.setAttribute('aria-busy', 'false'); }
  };
  filters.addEventListener('submit', (event) => { event.preventDefault(); page = 1; loadEvents(); });
  $('[data-prev]').addEventListener('click', () => { if (page > 1) { page--; loadEvents(); } });
  $('[data-next]').addEventListener('click', () => { if (page < pages) { page++; loadEvents(); } });
  $('[data-refresh]').addEventListener('click', refresh);
  root.querySelector('[data-window]').addEventListener('change', () => { filters.elements.hours.value = root.querySelector('[data-window]').value; page = 1; refresh(); });
  refresh();
})();
