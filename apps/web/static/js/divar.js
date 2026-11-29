/* Divar collector admin panel interactions (Phase D).
   Talks to the authenticated /api/admin/divar/* JSON endpoints with CSRF.
   No live Divar calls; all data comes from the collector database. */
(() => {
  const $ = (s, root = document) => root.querySelector(s);
  const $$ = (s, root = document) => [...root.querySelectorAll(s)];
  const csrfEl = $('#divar-csrf');
  const cookieName = document.body.dataset.csrfCookie || 'advisor24_csrf';
  const readCookie = (name) => document.cookie.split('; ').find(x => x.startsWith(name + '='))?.split('=').slice(1).join('=') || '';
  const csrf = () => (csrfEl && csrfEl.value) || decodeURIComponent(readCookie(cookieName));
  const toast = (msg) => { const el = $('.toast'); if (!el) return; el.textContent = msg; el.hidden = false; setTimeout(() => el.hidden = true, 4000); };
  const nf = new Intl.NumberFormat('fa-IR');
  const df = new Intl.DateTimeFormat('fa-IR', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'Asia/Tehran' });
  const fmtDate = (raw) => { if (!raw) return '—'; const d = new Date(raw.includes('Z') || /[+]\d\d:\d\d$/.test(raw) ? raw : raw.replace(' ', 'T') + 'Z'); return isNaN(d) ? raw : df.format(d); };
  const fmtNum = (v) => v === null || v === undefined || v === '' ? '—' : nf.format(Number(v));
  const esc = (s) => String(s === null || s === undefined ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  async function postJSON(url, body) {
    const res = await fetch(url, { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...body, csrf_token: csrf() }) });
    let data = null;
    try { data = await res.json(); } catch { /* no body */ }
    if (!res.ok) throw new Error((data && typeof data.detail === 'string') ? data.detail : 'عملیات انجام نشد؛ دوباره تلاش کنید.');
    return data;
  }
  async function getJSON(url) {
    const res = await fetch(url, { credentials: 'same-origin' });
    let data = null;
    try { data = await res.json(); } catch { /* no body */ }
    if (!res.ok) throw new Error((data && typeof data.detail === 'string') ? data.detail : 'دریافت اطلاعات ناموفق بود.');
    return data;
  }

  /* ---- Searches drawer + URL preview ---------------------------------- */
  const drawer = $('[data-search-drawer]');
  const backdrop = $('[data-drawer-backdrop]');
  const searchForm = $('[data-search-form]');

  function buildUrl(f) {
    const city = (f.city_slug || 'tabriz').trim() || 'tabriz';
    const category = (f.category_slug || 'buy-apartment').trim() || 'buy-apartment';
    const base = 'https://divar.ir/s/' + encodeURIComponent(city) + '/' + encodeURIComponent(category);
    const params = new URLSearchParams();
    const add = (k, v) => { if (v !== null && v !== undefined && String(v).trim() !== '') params.set(k, String(v).trim()); };
    add('q', f.query_text); add('deal', f.deal);
    add('min_area', f.min_area); add('max_area', f.max_area);
    add('min_price', f.min_price); add('max_price', f.max_price);
    add('rooms', f.rooms); add('year', f.build_year);
    const qs = params.toString();
    return qs ? base + '?' + qs : base;
  }
  function formValues(form) {
    const fd = new FormData(form);
    const out = {};
    ['name', 'city_slug', 'category_slug', 'query_text', 'deal', 'min_area', 'max_area', 'min_price', 'max_price', 'rooms', 'build_year'].forEach(k => out[k] = fd.get(k));
    out.id = fd.get('id') || '';
    return out;
  }
  function refreshPreview() { if (!searchForm) return; const p = $('input[name="preview"]', searchForm); if (p) p.value = buildUrl(formValues(searchForm)); }
  function openDrawer(prefill) {
    if (!drawer) return;
    searchForm.reset();
    Object.entries(prefill || {}).forEach(([k, v]) => { const el = searchForm.elements[k]; if (el) el.value = v == null ? '' : v; });
    $('[data-drawer-title]').textContent = prefill && prefill.id ? 'ویرایش جست‌وجو' : 'ایجاد جست‌وجو';
    searchForm.elements.id.value = prefill && prefill.id ? prefill.id : '';
    const err = $('[data-form-error]', searchForm); if (err) err.hidden = true;
    drawer.hidden = false; if (backdrop) backdrop.hidden = false;
    refreshPreview();
    searchForm.elements.name.focus();
  }
  function closeDrawer() { if (drawer) drawer.hidden = true; if (backdrop) backdrop.hidden = true; }

  if (drawer) {
    searchForm.addEventListener('input', refreshPreview);
    searchForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const err = $('[data-form-error]', searchForm);
      const values = formValues(searchForm);
      try {
        const editing = values.id;
        const payload = { ...values };
        delete payload.preview;
        await postJSON(editing ? '/api/admin/divar/searches/' + editing : '/api/admin/divar/searches', payload);
        toast('جست‌وجو ذخیره شد.');
        location.reload();
      } catch (error) { if (err) { err.textContent = error.message; err.hidden = false; } else toast(error.message); }
    });
    $$('[data-search-new]').forEach(b => b.addEventListener('click', () => openDrawer(null)));
    $$('[data-drawer-close]').forEach(b => b.addEventListener('click', closeDrawer));
    if (backdrop) backdrop.addEventListener('click', closeDrawer);
    $$('[data-copy-url]').forEach(b => b.addEventListener('click', async () => {
      const p = $('input[name="preview"]', searchForm);
      try { await navigator.clipboard.writeText(p.value); toast('URL کپی شد.'); } catch { toast('کپی خودکار در دسترس نیست.'); }
    }));
    // Edit buttons carry the row data via the table row.
    $$('[data-search-edit]').forEach(b => b.addEventListener('click', () => {
      const row = b.closest('[data-search-row]');
      const id = b.dataset.searchEdit;
      getJSON('/api/admin/divar/searches').then(d => {
        const s = (d.searches || []).find(x => x.id === id);
        if (s) openDrawer(s); else openDrawer({ id });
      }).catch(e => toast(e.message));
    }));
    $$('[data-search-toggle]').forEach(b => b.addEventListener('click', async () => {
      if (!confirm('وضعیت این جست‌وجو تغییر کند؟')) return;
      try { await postJSON('/api/admin/divar/searches/' + b.dataset.searchToggle + '/toggle', { is_active: b.dataset.active !== '1' }); toast('وضعیت به‌روز شد.'); location.reload(); }
      catch (e) { toast(e.message); }
    }));
    $$('[data-search-job]').forEach(b => b.addEventListener('click', async () => {
      if (!confirm('برای این جست‌وجو Job جدید ایجاد شود؟')) return;
      try { await postJSON('/api/admin/divar/jobs', { search_id: b.dataset.searchJob }); toast('Job ایجاد شد.'); location.assign('/admin/divar/jobs'); }
      catch (e) { toast(e.message); }
    }));
  }

  /* ---- Jobs: create + actions ----------------------------------------- */
  $$('[data-job-action]').forEach(b => b.addEventListener('click', async () => {
    const action = b.dataset.jobAction;
    const label = { pause: 'توقف', resume: 'ادامه', cancel: 'لغو' }[action] || action;
    if (!confirm('عملیات «' + label + '» روی این Job انجام شود؟')) return;
    b.disabled = true;
    try { await postJSON('/api/admin/divar/jobs/' + b.dataset.id + '/' + action, {}); toast('انجام شد.'); location.reload(); }
    catch (e) { toast(e.message); b.disabled = false; }
  }));
  const createBtn = $('#job-create-btn');
  if (createBtn) createBtn.addEventListener('click', async () => {
    const sel = $('#job-search-select');
    const searchId = sel ? sel.value : '';
    if (!searchId) { toast('ابتدا یک جست‌وجو انتخاب کنید.'); return; }
    createBtn.disabled = true;
    try { await postJSON('/api/admin/divar/jobs', { search_id: searchId, detail_fetch_enabled: !!($('#job-detail-toggle') && $('#job-detail-toggle').checked) }); toast('Job ایجاد شد.'); location.reload(); }
    catch (e) { toast(e.message); createBtn.disabled = false; }
  });

  /* ---- Settings ------------------------------------------------------- */
  const settingsForm = $('#settings-form');
  if (settingsForm) settingsForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    const err = $('[data-form-error]', settingsForm);
    const fd = new FormData(settingsForm);
    const payload = { feature_enabled: fd.has('feature_enabled') };
    ['max_concurrent_jobs', 'max_pages_per_job', 'max_posts_per_job', 'request_interval_seconds', 'max_runtime_seconds', 'max_attempts'].forEach(k => { if (fd.has(k)) payload[k] = fd.get(k); });
    try { await postJSON('/api/admin/divar/settings', payload); toast('تنظیمات ذخیره شد.'); location.reload(); }
    catch (error) { if (err) { err.textContent = error.message; err.hidden = false; } else toast(error.message); }
  });

  /* ---- Posts: filters, pagination, table/card views ------------------ */
  const postsTbody = $('#posts-tbody');
  if (postsTbody) {
    let state = { page: 1, view: 'table' };
    const filters = () => {
      const f = $('#posts-filters');
      const fd = new FormData(f);
      const q = {};
      ['q', 'region', 'min_area', 'max_area', 'min_price', 'max_price', 'rooms', 'sort'].forEach(k => { const v = fd.get(k); if (v) q[k] = v; });
      if (fd.has('only_new')) q.only_new = '1';
      if (fd.has('only_price_changed')) q.only_price_changed = '1';
      return q;
    };
    const qs = () => { const p = new URLSearchParams({ page: state.page, page_size: '24' }); Object.entries(filters()).forEach(([k, v]) => p.set(k, v)); return p.toString(); };
    const postRow = (p) => `<tr>
      <td data-label="عنوان"><a href="/admin/divar/posts/${p.id}">${esc(p.title)}</a></td>
      <td data-label="منطقه">${esc(p.region)}</td>
      <td data-label="متراژ">${p.area ? fmtNum(p.area) : '—'}</td>
      <td data-label="اتاق">${p.rooms != null ? fmtNum(p.rooms) : '—'}</td>
      <td data-label="طبقه">${p.floor != null ? fmtNum(p.floor) : '—'}</td>
      <td data-label="سال ساخت">${p.build_year || '—'}</td>
      <td data-label="قیمت">${esc(p.price_text || (p.price ? fmtNum(p.price) : '—'))}</td>
      <td data-label="قیمت هر متر">${p.price_per_sqm ? fmtNum(Math.round(p.price_per_sqm)) : '—'}</td>
      <td data-label="اولین مشاهده">${fmtDate(p.first_seen_at)}</td>
      <td data-label="آخرین مشاهده">${fmtDate(p.last_seen_at)}</td>
      <td data-label="اعتبار"><span class="status-pill tone-${p.validation_status === 'usable' ? 'ok' : (p.validation_status === 'invalid' ? 'danger' : 'neutral')}">${esc(p.validation_status)}</span></td>
      <td data-label="جزئیات"><a class="button ghost small" href="/admin/divar/posts/${p.id}">مشاهده</a></td>
    </tr>`;
    const postCard = (p) => `<div class="post-card">
      <div class="post-thumb" aria-hidden="true">بدون تصویر</div>
      <h3><a href="/admin/divar/posts/${p.id}">${esc(p.title)}</a></h3>
      <div class="post-meta">${esc(p.region)} · ${p.area ? fmtNum(p.area) + ' متر' : '—'}</div>
      <div class="post-price">${esc(p.price_text || (p.price ? fmtNum(p.price) : '—'))}</div>
      <div class="post-meta">آخرین مشاهده: ${fmtDate(p.last_seen_at)}</div>
    </div>`;
    const render = async () => {
      postsTbody.innerHTML = '<tr><td colspan="12" class="empty-state">در حال بارگذاری…</td></tr>';
      try {
        const d = await getJSON('/api/admin/divar/posts?' + qs());
        state.page = d.page;
        if (state.view === 'cards') {
          postsTbody.closest('[data-posts-table-view]').hidden = true;
          $('[data-posts-cards-view]').hidden = false;
          $('#posts-cards').innerHTML = d.items.length ? d.items.map(postCard).join('') : '<div class="empty-state">آگهی‌ای با این فیلتر یافت نشد.</div>';
        } else {
          postsTbody.closest('[data-posts-table-view]').hidden = false;
          $('[data-posts-cards-view]').hidden = true;
          postsTbody.innerHTML = d.items.length ? d.items.map(postRow).join('') : '<tr><td colspan="12" class="empty-state">آگهی‌ای با این فیلتر یافت نشد.</td></tr>';
        }
        $('#posts-pageinfo').textContent = `صفحه ${d.page} از ${d.pages} · ${fmtNum(d.total)} آگهی`;
        $('#posts-prev').disabled = d.page <= 1;
        $('#posts-next').disabled = d.page >= d.pages;
      } catch (e) { postsTbody.innerHTML = `<tr><td colspan="12" class="empty-state">${esc(e.message)}</td></tr>`; }
    };
    $('#posts-filters').addEventListener('submit', () => { state.page = 1; render(); });
    $('#posts-prev').addEventListener('click', () => { if (state.page > 1) { state.page -= 1; render(); } });
    $('#posts-next').addEventListener('click', () => { state.page += 1; render(); });
    $$('.view-toggle [data-view]').forEach(b => b.addEventListener('click', () => {
      state.view = b.dataset.view;
      $$('.view-toggle [data-view]').forEach(x => x.classList.toggle('is-active', x === b));
      render();
    }));
    render();
  }

  /* ---- Observations --------------------------------------------------- */
  const obsTbody = $('#obs-tbody');
  if (obsTbody) {
    let page = 1;
    const render = async () => {
      obsTbody.innerHTML = '<tr><td colspan="6" class="empty-state">در حال بارگذاری…</td></tr>';
      try {
        const d = await getJSON('/api/admin/divar/observations?page=' + page + '&page_size=30');
        page = d.page;
        obsTbody.innerHTML = d.items.length ? d.items.map(o => `<tr>
          <td data-label="آگهی"><a href="/admin/divar/posts/${o.post_id}">${esc(o.title)}</a></td>
          <td data-label="منطقه">${esc(o.region)}</td>
          <td data-label="قیمت">${o.price ? fmtNum(o.price) : esc(o.price_raw || '—')}</td>
          <td data-label="وضعیت">${esc(o.availability)}</td>
          <td data-label="زمان">${fmtDate(o.at)}</td>
          <td data-label="تاریخچه"><a class="button ghost small" href="/admin/divar/posts/${o.post_id}">نمودار قیمت</a></td>
        </tr>`).join('') : '<tr><td colspan="6" class="empty-state">تغییری ثبت نشده است.</td></tr>';
        $('#obs-pageinfo').textContent = `صفحه ${d.page} از ${d.pages} · ${fmtNum(d.total)}`;
        $('#obs-prev').disabled = d.page <= 1; $('#obs-next').disabled = d.page >= d.pages;
      } catch (e) { obsTbody.innerHTML = `<tr><td colspan="6" class="empty-state">${esc(e.message)}</td></tr>`; }
    };
    $('#obs-prev').addEventListener('click', () => { if (page > 1) { page -= 1; render(); } });
    $('#obs-next').addEventListener('click', () => { page += 1; render(); });
    render();
  }

  /* ---- Errors --------------------------------------------------------- */
  const errorsTbody = $('#errors-tbody');
  if (errorsTbody) {
    let page = 1, bucket = 'all';
    const render = async () => {
      errorsTbody.innerHTML = '<tr><td colspan="7" class="empty-state">در حال بارگذاری…</td></tr>';
      try {
        const d = await getJSON('/api/admin/divar/errors?page=' + page + '&page_size=30&bucket=' + bucket);
        page = d.page;
        errorsTbody.innerHTML = d.items.length ? d.items.map(e => `<tr>
          <td data-label="Job">${e.job_id ? '<a href="/admin/divar/jobs/' + e.job_id + '"><bdi class="small">' + esc(e.job_id.slice(0, 8)) + '</bdi></a>' : '—'}</td>
          <td data-label="نوع خطا">${esc(e.code)}</td>
          <td data-label="HTTP">${e.http_status || '—'}</td>
          <td data-label="زمان">${fmtDate(e.at)}</td>
          <td data-label="صفحه">${e.post_id ? esc(e.post_id) : '—'}</td>
          <td data-label="توضیح">${esc(e.message || e.stage)}</td>
          <td data-label="وضعیت">${e.blocked ? '<span class="status-pill tone-danger">توقف منبع</span>' : '<span class="status-pill tone-neutral">ثبت‌شده</span>'}</td>
        </tr>`).join('') : '<tr><td colspan="7" class="empty-state">خطایی با این فیلتر موجود نیست.</td></tr>';
        $('#errors-pageinfo').textContent = `صفحه ${d.page} از ${d.pages} · ${fmtNum(d.total)}`;
        $('#errors-prev').disabled = d.page <= 1; $('#errors-next').disabled = d.page >= d.pages;
      } catch (e) { errorsTbody.innerHTML = `<tr><td colspan="7" class="empty-state">${esc(e.message)}</td></tr>`; }
    };
    $$('[data-error-bucket]').forEach(b => b.addEventListener('click', () => {
      bucket = b.dataset.errorBucket; page = 1;
      $$('[data-error-bucket]').forEach(x => x.classList.toggle('primary', x === b));
      render();
    }));
    $('#errors-prev').addEventListener('click', () => { if (page > 1) { page -= 1; render(); } });
    $('#errors-next').addEventListener('click', () => { page += 1; render(); });
    render();
  }

  /* ---- Price history (post detail) ----------------------------------- */
  const ph = $('[data-price-history]');
  if (ph) {
    let series = [];
    try { series = JSON.parse(ph.dataset.priceHistory || '[]'); } catch { series = []; }
    const points = series.filter(p => p.price != null);
    if (!points.length) { ph.innerHTML = '<div class="empty-state">تاریخچه قیمتی ثبت نشده است.</div>'; }
    else {
      const max = Math.max(...points.map(p => Number(p.price)));
      ph.innerHTML = points.map(p => `<div class="ph-col" title="${fmtDate(p.at)}: ${fmtNum(p.price)}"><div class="ph-bar" style="height:${Math.max(4, (Number(p.price) / max * 100)).toFixed(1)}%"></div></div>`).join('');
    }
  }
})();