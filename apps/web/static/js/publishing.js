(() => {
  const root = document.querySelector('#publishing-app');
  if (!root) return;
  const $ = id => document.getElementById(id);
  const csrf = root.dataset.csrf;
  const capabilities = JSON.parse(document.getElementById('publishing-capabilities')?.textContent || '{}');
  const capability = () => capabilities[bot()] || {permissions: [], enabled: false, access_reason: ''};
  const can = permission => capability().permissions.includes(permission);
  let selectionMode = 'codes';
  let resolvedSelection = null;
  let selectionConfirmation = null;
  let editingJobId = null;
  const fmt = value => new Intl.NumberFormat('fa-IR').format(Number(value || 0));
  const show = (el, value) => { el.hidden = !value; };
  const bot = () => $('publishing-bot').value;
  const api = (path, options = {}) => fetch(path, {credentials: 'same-origin', headers: {'Content-Type': 'application/json', ...(options.headers || {})}, ...options}).then(async response => {
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || 'درخواست ناموفق بود');
    return data;
  });
  const fail = (error, target = $('selection-status')) => { target.textContent = error.message || String(error); target.className = 'notice error'; };

  function selectionRequest() {
    if (selectionMode === 'codes') return {mode: 'codes', codes: $('property-codes').value};
    if (selectionMode === 'saved') return {mode: 'saved', saved_link: $('saved-link').value.trim(), limit:Number($('link-limit').value)};
    const filters = {};
    document.querySelectorAll('[data-publishing-filter]').forEach(field => {
      const key = field.dataset.publishingFilter;
      if (field.multiple) { const values = [...field.selectedOptions].map(option => option.value); if (values.length) filters[key] = values; }
      else if (field.value) filters[key] = field.value === 'true' ? true : field.type === 'number' ? Number(field.value) : field.value;
    });
    return {mode:'filters', filters, limit:Number($('filter-limit').value)};
  }
  async function loadFilterOptions() {
    const data = await api(`/api/publishing/${encodeURIComponent(bot())}/filter-options`);
    for (const [key, list] of [['area_ids', data.areas || []], ['deed_types', data.deed_types || []]]) {
      const field = document.querySelector(`[data-publishing-filter="${key}"]`);
      const old = new Set([...field.selectedOptions].map(option => option.value));
      field.replaceChildren(...list.map(item => { const option=document.createElement('option'); option.value=String(item.value); option.textContent=item.label; option.selected=old.has(option.value); return option; }));
    }
    $('filter-options-status').textContent = data.area_source_error || data.unsupported_note || '';
  }
  function renderSequence(items) {
    $('sequence-count').textContent = `${fmt(items.length)} پیام`;
    const target = $('sequence-preview'); target.replaceChildren();
    if (!items.length) { target.innerHTML = '<div class="empty-state">ترتیب پیامی وجود ندارد.</div>'; return; }
    items.forEach(item => {
      const card = document.createElement('article'); card.className = 'sequence-item'; card.dataset.kind = item.kind;
      const meta = document.createElement('div'); meta.className = 'sequence-meta'; meta.textContent = `${fmt(item.position)} · ${item.kind === 'property' ? `آگهی ${item.code}` : item.kind === 'intro' ? 'پیام آغازین' : 'پیام پایانی'}`;
      const body = document.createElement('div'); body.textContent = item.text; card.append(meta, body); target.append(card);
    });
  }
  function renderDestinations(rows) {
    const target = $('destination-list'); target.replaceChildren();
    if (!rows.length) { target.innerHTML = '<div class="empty-state">هنوز مقصد عمومی تأییدشده‌ای ثبت نشده است.</div>'; return; }
    rows.forEach(row => {
      const card = document.createElement('label'); card.className = 'destination-card';
      const checked = row.eligible === true;
      const escape = text => String(text || '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
      card.innerHTML = `<span><input type="checkbox" value="${row.id}" ${checked ? 'checked' : ''} ${checked ? '' : 'disabled'}><b>${escape(row.display_name)}</b><small>${escape(row.username)} · ${row.type === 'channel' ? 'کانال' : 'گروه'}</small></span><span class="status-pill ${checked ? 'success' : 'danger'}">${checked ? 'مجاز' : escape(row.status_label)}</span>`;
      target.append(card);
    });
  }
  function applyAccess(enabled) {
    show(document.querySelector('.publishing-destinations'), can('destinations.view') || can('destinations.create'));
    show($('destination-form'), can('destinations.create'));
    show(document.querySelector('.publishing-jobs'), can('publishing.view'));
    for (const section of document.querySelectorAll('.publishing-compose,.publishing-preview,.publishing-schedule')) {
      show(section, enabled && can('publishing.create'));
    }
  }
  async function loadDestinations() {
    if (!can('destinations.view')) {
      $('publishing-access').textContent = capability().access_reason || 'دسترسی مدیریت مقصد برای این حساب فعال نیست.';
      $('publishing-access').className = 'notice warning';
      $('publishing-workspace').hidden = false;
      applyAccess(capability().enabled);
      return;
    }
    const data = await api(`/api/publishing/${encodeURIComponent(bot())}/destinations`);
    $('publishing-access').textContent = data.access_reason || 'انتشار برای این بات آماده است.';
    $('publishing-access').className = data.enabled ? 'notice ok' : 'notice warning';
    renderDestinations(data.destinations || []); show($('publishing-lock'), !data.enabled);
    $('publishing-lock').textContent = data.access_reason || '';
    // Destination registration remains available without a publishing subscription.
    $('publishing-workspace').hidden = false;
    applyAccess(data.enabled);
  }
  function renderJobs(rows) {
    const target = $('jobs-body'); target.replaceChildren();
    if (!rows.length) { target.innerHTML = '<tr><td colspan="6" class="empty-state">برنامه‌ای ثبت نشده است.</td></tr>'; return; }
    const labels = {draft:'پیش‌نویس', scheduled:'زمان‌بندی‌شده', paused:'متوقف', running:'در حال اجرا', completed:'تکمیل‌شده', partial_failure:'تکمیل ناقص', cancelled:'لغوشده'};
    rows.forEach(row => {
      const tr = document.createElement('tr');
      const action = row.status === 'scheduled' ? `<button class="button ghost small" data-action="pause" data-id="${row.id}" data-version="${row.version}">توقف</button>` : (row.status === 'paused' || row.status === 'partial_failure' ? `<button class="button ghost small" data-action="resume" data-id="${row.id}" data-version="${row.version}">ادامه</button>` : '');
      const cancel = !['completed','cancelled'].includes(row.status) ? `<button class="button ghost small" data-action="cancel" data-id="${row.id}" data-version="${row.version}">لغو</button>` : '';
      tr.innerHTML = `<td dir="ltr">${row.bot_id}</td><td dir="ltr">${row.next_run_at || '—'}</td><td>${row.schedule_type === 'one_time' ? 'یک‌بار' : row.schedule_type === 'daily' ? 'روزانه' : 'هفتگی'}</td><td>${fmt(row.property_count)} / ${fmt(row.destination_count)}${row.missing_codes?.length ? ` <small class="danger-text">(${fmt(row.missing_codes.length)} ناموجود)</small>` : ''}</td><td><span class="status-pill ${row.status === 'completed' ? 'success' : row.status === 'partial_failure' ? 'danger' : 'neutral'}">${labels[row.status] || row.status}</span>${row.last_run_status && row.last_run_status !== 'completed' ? `<small class="danger-text">آخرین اجرا: ${labels[row.last_run_status] || row.last_run_status}</small>` : ''}</td><td>${action}${cancel}<button class="button ghost small" data-edit="${row.id}">ویرایش</button></td>`;
      const reportButton = document.createElement('button'); reportButton.className = 'button ghost small'; reportButton.dataset.report = row.id; reportButton.textContent = 'گزارش تحویل';
      tr.lastElementChild.prepend(reportButton);
      if (row.status === 'partial_failure' || row.status === 'paused') { const retry = document.createElement('button'); retry.className = 'button ghost small'; retry.dataset.action = 'retry_failed'; retry.dataset.id = row.id; retry.dataset.version = row.version; retry.textContent = 'تلاش مجدد خطاهای قطعی'; tr.lastElementChild.prepend(retry); }
      target.append(tr);
      if (!can('publishing.edit')) tr.querySelectorAll('[data-edit],[data-action="pause"],[data-action="resume"],[data-action="retry_failed"]').forEach(button => button.remove());
      if (!can('publishing.cancel')) tr.querySelectorAll('[data-action="cancel"]').forEach(button => button.remove());
    });
  }
  async function loadJobs() { if (!can('publishing.view')) return; renderJobs((await api(`/api/publishing/${encodeURIComponent(bot())}/jobs`)).jobs || []); }
  async function refresh() { if (!bot()) return; try { await Promise.all([loadDestinations(), can('publishing.view') ? loadJobs() : Promise.resolve()]); } catch (error) { fail(error, $('publishing-access')); } }
  function setMode(mode) {
    selectionMode = mode;
    selectionConfirmation = null; resolvedSelection = null;
    document.querySelectorAll('[data-selection-mode]').forEach(button => button.classList.toggle('active', button.dataset.selectionMode === mode));
    show($('selection-codes'), mode === 'codes'); show($('selection-filters'), mode === 'filters'); show($('selection-saved'), mode === 'saved');
  }
  $('publishing-bot').addEventListener('change', () => { editingJobId = null; resolvedSelection = null; selectionConfirmation = null; refresh(); if (can('publishing.create')) loadFilterOptions().catch(error => fail(error, $('filter-options-status'))); });
  root.addEventListener('input', event => {
    if (event.target.closest('#selection-codes,#selection-filters,#selection-saved,#intro-text,#conclusion-text')) {
      resolvedSelection = null; selectionConfirmation = null; show($('selection-summary'), false);
    }
  });
  root.addEventListener('change', event => {
    if (event.target.closest('#selection-codes,#selection-filters,#selection-saved,#intro-text,#conclusion-text')) {
      resolvedSelection = null; selectionConfirmation = null; show($('selection-summary'), false);
    }
  });
  let intervalEdited = false;
  function campaignInterval() { if (editingJobId && !intervalEdited) return null; return $('interval-seconds').value === 'custom' ? Number($('custom-interval-minutes').value) * 60 : Number($('interval-seconds').value); }
  $('interval-seconds').addEventListener('change', () => { intervalEdited = true; show($('custom-interval-field'), $('interval-seconds').value === 'custom'); });
  $('custom-interval-minutes').addEventListener('input', () => { intervalEdited = true; });
  document.querySelectorAll('[data-selection-mode]').forEach(button => button.addEventListener('click', () => setMode(button.dataset.selectionMode)));
  $('schedule-type').addEventListener('change', () => { const recurring = $('schedule-type').value !== 'one_time'; show($('one-time-field'), !recurring); show($('local-time-field'), recurring); show($('weekdays-field'), $('schedule-type').value === 'weekly'); });
  $('preview-button').addEventListener('click', async () => {
    try {
      const data = await api(`/api/publishing/${encodeURIComponent(bot())}/select`, {method:'POST', body: JSON.stringify({csrf_token: csrf, selection: selectionRequest(), intro_text: $('intro-text').value, conclusion_text: $('conclusion-text').value})});
      resolvedSelection = data.selection; selectionConfirmation = data.confirmation; renderSequence(data.sequence || []); $('selection-status').textContent = `${fmt(data.selection.properties.length)} آگهی آمادهٔ انتشار`;
      $('selection-summary').textContent = `روش: ${selectionMode === 'codes' ? 'کد آگهی' : selectionMode === 'filters' ? 'فیلتر' : 'لینک بله'} · تعداد: ${fmt(data.selection.selected_count)} · ترتیب: ${(data.selection.ordered_property_codes || []).slice(0, 20).join('، ')}${data.selection.more_matches ? '\nنتایج بیشتری وجود دارد؛ فقط تعداد انتخاب‌شده در برنامهٔ ثابت ذخیره می‌شود.' : ''}`;
      show($('selection-summary'), true);
      const missing = [...(data.selection.missing_codes || []), ...(data.selection.invalid_codes || [])]; show($('missing-codes'), missing.length); $('missing-codes').textContent = `کدهای ناموجود یا نامعتبر در صف انتشار قرار نمی‌گیرند: ${missing.join('، ')}`;
    } catch (error) { fail(error); }
  });
  $('destination-form').addEventListener('submit', async event => { event.preventDefault(); const form = new FormData(event.currentTarget); try { const result = await api(`/api/publishing/${encodeURIComponent(bot())}/destinations`, {method:'POST', body: JSON.stringify({csrf_token:csrf, identifier:form.get('identifier')})}); await refresh(); $('publishing-access').textContent = `${result.status_label || result.message}؛ برای تأیید و ذخیره از مدیریت امن مقصدها استفاده کنید.`; } catch (error) { fail(error, $('publishing-access')); } });
  $('schedule-button').addEventListener('click', async () => {
    try {
      if (!resolvedSelection) throw new Error('ابتدا پیش‌نمایش کامل را بسازید');
      const ids = [...document.querySelectorAll('#destination-list input[type=checkbox]:checked')].map(input => Number(input.value));
      const type = $('schedule-type').value;
      const payload = {csrf_token:csrf, bot_id:bot(), selection_confirmation:selectionConfirmation, selection:selectionRequest(), destination_ids:ids, intro_text:$('intro-text').value, conclusion_text:$('conclusion-text').value, interval_seconds:campaignInterval(), schedule_type:type, scheduled_at:$('scheduled-at').value, local_time:$('local-time').value, weekdays:[...document.querySelectorAll('input[name=weekday]:checked')].map(input => Number(input.value))};
      const path = editingJobId ? `/api/publishing/jobs/${editingJobId.id}/action` : `/api/publishing/${encodeURIComponent(bot())}/jobs`;
      if (editingJobId) { payload.action = 'edit'; payload.version = editingJobId.version; }
      const data = await api(path, {method:'POST', body:JSON.stringify(payload)}); editingJobId = null; selectionConfirmation = null; $('schedule-status').textContent = 'برنامه با موفقیت ذخیره شد.'; await loadJobs(); if (data.job) $('schedule-status').textContent = `برنامهٔ ${data.job.id} ذخیره شد.`;
    } catch (error) { fail(error, $('schedule-status')); }
  });
  $('refresh-jobs').addEventListener('click', loadJobs);
  $('jobs-body').addEventListener('click', async event => {
    const actionButton = event.target.closest('[data-action]');
    const editButton = event.target.closest('[data-edit]');
    const reportButton = event.target.closest('[data-report]');
    try {
      if (actionButton) { await api(`/api/publishing/jobs/${actionButton.dataset.id}/action`, {method:'POST', body:JSON.stringify({csrf_token:csrf, action:actionButton.dataset.action, version:Number(actionButton.dataset.version)})}); await loadJobs(); }
      if (reportButton) { const data = await api(`/api/publishing/jobs/${reportButton.dataset.report}`); const rows = data.deliveries || []; $('schedule-status').textContent = rows.length ? rows.map(row => `${row.property_code || row.kind} · مقصد ${fmt(row.destination_id)} · ${row.status}${row.uncertain ? ' · نتیجه نامشخص؛ ارسال خودکار تکرار نمی‌شود' : ''}${row.media_message_ids?.length ? ` · شناسه آلبوم: ${row.media_message_ids.join(', ')}` : ''}${row.message_ids?.length ? ` · شناسه پیام: ${row.message_ids.join(', ')}` : ''}${row.error_type ? ` · ${row.error_type}` : ''}`).join('\n') : 'گزارش تحویلی ثبت نشده است.'; }
      if (editButton) { const data = await api(`/api/publishing/jobs/${editButton.dataset.edit}`); const job = data.job; if (['running','completed','cancelled'].includes(job.status)) throw new Error('این برنامه در وضعیت فعلی قابل ویرایش نیست'); editingJobId = {id:job.id, version:job.version}; const request = data.selection?.request || {}; setMode(request.mode || 'codes'); if (request.mode === 'codes') $('property-codes').value = Array.isArray(request.codes) ? request.codes.join(', ') : (request.codes || ''); if (request.mode === 'filters') { Object.entries(request.filters || {}).forEach(([key,value]) => { const field=document.querySelector(`[data-publishing-filter="${key}"]`); if (!field) return; if (field.multiple) [...field.options].forEach(option => option.selected=(value || []).map(String).includes(option.value)); else field.value=String(value === true ? 'true' : value); }); $('filter-limit').value=request.limit || 20; } if (request.mode === 'saved') { $('saved-link').value = request.saved_link || ''; $('link-limit').value=request.limit || 20; } if (job.intro_text) $('intro-text').value=job.intro_text; if (job.conclusion_text) $('conclusion-text').value=job.conclusion_text; $('schedule-type').value=job.schedule_type; $('schedule-type').dispatchEvent(new Event('change')); if (job.scheduled_at_local) $('scheduled-at').value=job.scheduled_at_local; $('local-time').value=job.local_time || '09:00'; document.querySelectorAll('input[name=weekday]').forEach(input => { input.checked=(job.weekdays || []).includes(Number(input.value)); }); resolvedSelection = data.selection; renderSequence(data.sequence || []); $('schedule-status').textContent = `در حال ویرایش برنامهٔ ${job.id}`; }
    } catch (error) { fail(error, $('schedule-status')); }
  });
  refresh(); if (can('publishing.create')) loadFilterOptions().catch(error => fail(error, $('filter-options-status')));
})();
