/* Price-distribution page: one report payload drives chart, table and text. */
(() => {
  'use strict';
  const root = document.getElementById('price-analysis');
  if (!root) return;
  const el = id => document.getElementById(id);
  const fa = value => new Intl.NumberFormat('fa-IR').format(Number(value || 0));
  const faPercent = value => `${new Intl.NumberFormat('fa-IR', { maximumFractionDigits: 1 }).format(Number(value || 0))}٪`;
  const faDate = value => { if (!value) return '—'; const date = new Date(value); return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString('fa-IR'); };
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const bands = JSON.parse(el('pa-bands').textContent);
  let bot = root.dataset.bot || '';
  let generation = 0;
  let busy = false;
  let lastFilters = null;
  let areasLoaded = false;

  const status = (message, tone = 'info') => {
    const node = el('pa-status');
    node.textContent = message;
    node.className = `notice ${tone}`;
  };

  function setLoading(loading) {
    el('pa-loading').hidden = !loading;
    el('pa-refresh').disabled = loading;
    el('pa-apply').disabled = loading;
    if (loading) { el('pa-error').hidden = true; }
  }

  function showError(message) {
    el('pa-error-text').textContent = message;
    el('pa-error').hidden = false;
    el('pa-results').hidden = true;
    el('pa-meta').hidden = true;
  }

  function currentFilters() {
    const million = value => {
      if (value === '' || value === null || value === undefined) return '';
      const number = Number(String(value).replace(/[۰-۹]/g, d => '۰۱۲۳۴۵۶۷۸۹'.indexOf(d)));
      return Number.isFinite(number) && number >= 0 ? String(Math.round(number * 1_000_000)) : '';
    };
    const selectedAreas = [...(el('pa-area').selectedOptions || [])].map(option => option.value).filter(Boolean);
    return {
      trade_type: el('pa-trade').value,
      property_type: el('pa-type').value,
      area_ids: selectedAreas.join(','),
      publication: el('pa-publication').value,
      price_min: million(el('pa-price-min').value),
      price_max: million(el('pa-price-max').value),
      date_from: el('pa-date-from').value,
      date_to: el('pa-date-to').value,
    };
  }

  function queryString(filters) {
    const params = new URLSearchParams();
    Object.entries(filters).forEach(([key, value]) => { if (value !== '' && value !== null && value !== undefined) params.set(key, value); });
    return params.toString();
  }

  async function loadAreas() {
    if (!bot || areasLoaded) return;
    try {
      const response = await fetch(`/api/tenants/${encodeURIComponent(bot)}/price-analysis/options`, { credentials: 'same-origin' });
      if (!response.ok) return;
      const data = await response.json();
      const select = el('pa-area');
      select.innerHTML = (data.areas || []).map(area => `<option value="${esc(area.id)}">${esc(area.name)}</option>`).join('');
      areasLoaded = true;
      if (data.area_error) el('pa-area-note').textContent = `فهرست محله‌ها کامل نیست: ${data.area_error}`;
    } catch (error) { /* area list is optional; report still works */ }
  }

  function renderChart(rows) {
    const chart = el('pa-chart');
    const max = Math.max(...rows.map(row => row.count), 1);
    chart.innerHTML = rows.map(row => {
      const height = row.count ? Math.max(3, Math.round(row.count * 100 / max)) : 0;
      return `<div class="pa-bar-col${row.count ? '' : ' is-empty'}" data-key="${esc(row.key)}">
        <span class="pa-bar-value">${fa(row.count)}</span>
        <div class="pa-bar-track"><div class="pa-bar" role="img" tabindex="0" style="--pa-h:0%" data-label="${esc(row.label)}" data-count="${row.count}" data-percent="${row.percent}" data-height="${height}" aria-label="${esc(row.label)} میلیارد تومان، ${fa(row.count)} فایل، ${faPercent(row.percent)}"></div></div>
        <span class="pa-bar-label">${esc(row.label)}</span>
      </div>`;
    }).join('');
    requestAnimationFrame(() => {
      chart.querySelectorAll('.pa-bar').forEach(bar => { bar.style.setProperty('--pa-h', `${bar.dataset.height}%`); });
    });
    chart.setAttribute('aria-label', `نمودار ستونی توزیع قیمت فایل‌ها در ${fa(rows.length)} بازه؛ پرتراکم‌ترین بازه ${rows.reduce((best, row) => row.count > best.count ? row : best, rows[0]).label} میلیارد تومان.`);
    const tooltip = el('pa-tooltip');
    const show = (bar, event) => {
      const card = bar.closest('.pa-card');
      const cardRect = card.getBoundingClientRect();
      const rect = bar.getBoundingClientRect();
      tooltip.innerHTML = `<b>${esc(bar.dataset.label)} میلیارد تومان</b><br>${fa(bar.dataset.count)} فایل · ${faPercent(bar.dataset.percent)}`;
      tooltip.hidden = false;
      let left = rect.left - cardRect.left + rect.width / 2 - 100;
      left = Math.max(8, Math.min(left, cardRect.width - 216));
      tooltip.style.left = `${left}px`;
      tooltip.style.top = `${Math.max(4, rect.top - cardRect.top - 48)}px`;
    };
    const hide = () => { tooltip.hidden = true; };
    chart.querySelectorAll('.pa-bar').forEach(bar => {
      bar.addEventListener('mouseenter', event => show(bar, event));
      bar.addEventListener('mousemove', event => show(bar, event));
      bar.addEventListener('mouseleave', hide);
      bar.addEventListener('focus', () => show(bar));
      bar.addEventListener('blur', hide);
    });
  }

  function renderTable(rows) {
    const maxRow = rows.reduce((best, row) => row.count > best.count ? row : best, rows[0] || { count: 0 });
    el('pa-table-body').innerHTML = rows.map(row => `<tr${row === maxRow && row.count ? ' data-max="1"' : ''}>
      <td>${esc(row.label)} میلیارد تومان</td>
      <td>${fa(row.count)}</td>
      <td>${faPercent(row.percent)}</td>
    </tr>`).join('');
  }

  function renderMeta(data) {
    el('pa-meta').hidden = false;
    el('pa-duration').textContent = `${fa(data.duration_ms)} میلی‌ثانیه`;
    el('pa-computed').textContent = faDate(data.computed_at);
    const badge = el('pa-cache');
    const parts = [];
    if (data.data_mode === 'preview') parts.push('داده نمایشی تست');
    parts.push(data.from_cache ? 'از حافظه موقت' : 'محاسبه تازه');
    if (data.from_cache && data.cache_expires_in_seconds !== undefined) parts.push(`اعتبار کش: ${fa(data.cache_expires_in_seconds)} ثانیه`);
    badge.textContent = parts.join(' · ');
    badge.classList.toggle('fresh', !data.from_cache);
  }

  function render(data) {
    el('pa-error').hidden = true;
    el('pa-results').hidden = false;
    const summary = data.summary;
    const most = summary.most_band;
    el('pa-metrics').innerHTML = [
      ['فایل بررسی‌شده', fa(summary.scanned)],
      ['قیمت معتبر', fa(summary.valid_priced)],
      ['بدون قیمت معتبر', fa(summary.unpriced + summary.invalid_price)],
      ['پرتراکم‌ترین بازه', most ? `${esc(most.label)} · ${fa(most.count)}` : '—'],
    ].map(([label, value]) => `<div class="pa-metric"><span>${label}</span><strong>${value}</strong></div>`).join('');
    renderChart(data.bands);
    renderTable(data.bands);
    el('pa-report').innerHTML = (data.report.paragraphs || []).map(text => `<p>${esc(text)}</p>`).join('') || '<p>گزارشی ثبت نشد.</p>';
    el('pa-warnings').innerHTML = (data.report.warnings || []).map(text => `<li>${esc(text)}</li>`).join('');
    el('pa-warnings').hidden = !(data.report.warnings || []).length;
    renderMeta(data);
    const coverage = data.coverage || {};
    if (data.data_mode === 'preview') {
      status('این گزارش با داده نمونهٔ محلی است و آمار واقعی منبع را نشان نمی‌دهد.', 'warning');
    } else if (coverage.partial) {
      status(coverage.note || 'پوشش کامل نیست؛ اعداد آمار کل بازار نیست.', 'warning');
    } else if (!summary.valid_priced) {
      status('هیچ فایل قیمت معتبری با این فیلتر پیدا نشد.', 'warning');
    } else {
      status(`گزارش آماده است. ${fa(summary.scanned)} فایل یکتا بررسی شد.`, 'info');
    }
  }

  async function load(force) {
    if (!bot) { status('یک بات مشاور انتخاب کنید.', 'warning'); return; }
    if (busy) return;
    busy = true;
    const ticket = ++generation;
    lastFilters = currentFilters();
    setLoading(true);
    status(force ? 'در حال محاسبه دوباره از منبع…' : 'در حال بررسی حافظه موقت و منبع…');
    try {
      let response;
      if (force) {
        response = await fetch(`/api/tenants/${encodeURIComponent(bot)}/price-analysis/refresh`, {
          method: 'POST', credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ csrf_token: root.dataset.csrf, filters: lastFilters }),
        });
      } else {
        response = await fetch(`/api/tenants/${encodeURIComponent(bot)}/price-analysis?${queryString(lastFilters)}`, { credentials: 'same-origin' });
      }
      let data = {};
      try { data = await response.json(); } catch (error) { data = {}; }
      if (ticket !== generation) return;
      if (!response.ok) {
        throw new Error(String(data.detail || 'گزارش دریافت نشد. دوباره تلاش کنید.'));
      }
      render(data);
    } catch (error) {
      if (ticket === generation) {
        const message = error instanceof TypeError
          ? 'ارتباط با سرور برقرار نشد. اتصال شبکه را بررسی کنید و دوباره تلاش کنید.'
          : String(error.message || 'گزارش دریافت نشد.');
        status(message, 'warning');
        showError(message);
      }
    } finally {
      if (ticket === generation) { busy = false; setLoading(false); }
    }
  }

  el('pa-bot').addEventListener('change', event => {
    bot = event.target.value;
    areasLoaded = false;
    el('pa-area').innerHTML = '';
    if (bot) { loadAreas(); load(false); }
  });
  el('pa-apply').addEventListener('click', () => load(false));
  el('pa-reset').addEventListener('click', () => {
    el('pa-trade').value = 'sale';
    el('pa-type').value = '';
    [...(el('pa-area').options || [])].forEach(option => { option.selected = false; });
    el('pa-publication').value = 'published';
    el('pa-price-min').value = '';
    el('pa-price-max').value = '';
    el('pa-date-from').value = '';
    el('pa-date-to').value = '';
    if (bot) load(false);
  });
  el('pa-refresh').addEventListener('click', () => load(true));
  el('pa-retry').addEventListener('click', () => load(false));
  el('pa-table-toggle').addEventListener('click', event => {
    const wrap = el('pa-table-wrap');
    const open = wrap.hidden;
    wrap.hidden = !open;
    event.currentTarget.setAttribute('aria-expanded', String(open));
    event.currentTarget.textContent = open ? 'بستن جدول' : 'نمایش جدول کامل';
  });

  if (bot) { loadAreas(); load(false); }
})();
