(() => {
  const escapeHtml = (value) => String(value ?? '').replace(/[&<>'"]/g, (char) => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[char]));
  const formatNumber = (value) => typeof value === 'number' ? new Intl.NumberFormat('fa-IR').format(value) : escapeHtml(value);
  const normalizeDigits = (value) => String(value ?? '').replace(/[۰-۹]/g, (char) => String('۰۱۲۳۴۵۶۷۸۹'.indexOf(char))).replace(/[٠-٩]/g, (char) => String('٠١٢٣٤٥٦٧٨٩'.indexOf(char)));
  const parseNumericInput = (value) => { const digits = normalizeDigits(value).replace(/[^0-9]/g, ''); return digits ? Number(digits) : null; };
  const formatMoney = (value) => value === null || value === undefined || value === '' || Number.isNaN(Number(value)) ? '' : new Intl.NumberFormat('fa-IR').format(Number(value));
  window.Advisor24NumberFormat = Object.freeze({formatMoney, parseNumericInput});
  const persianUnits = ['','یک','دو','سه','چهار','پنج','شش','هفت','هشت','نه','ده','یازده','دوازده','سیزده','چهارده','پانزده','شانزده','هفده','هجده','نوزده'];
  const persianTens = ['','','بیست','سی','چهل','پنجاه','شصت','هفتاد','هشتاد','نود'];
  const persianHundreds = ['','صد','دویست','سیصد','چهارصد','پانصد','ششصد','هفتصد','هشتصد','نهصد'];
  const persianScales = ['','هزار','میلیون','میلیارد','تریلیون','کوادریلیون'];
  const threeDigitWords = (value) => { const parts = [], number = Number(value); const hundreds = Math.floor(number / 100), rest = number % 100; if (hundreds) parts.push(persianHundreds[hundreds]); if (rest) parts.push(rest < 20 ? persianUnits[rest] : [persianTens[Math.floor(rest / 10)], persianUnits[rest % 10]].filter(Boolean).join(' و ')); return parts.join(' و '); };
  const numberToPersianWords = (value) => { const number = parseNumericInput(value); if (number === null) return ''; if (number === 0) return 'صفر تومان'; const parts = []; let remaining = number, scale = 0; while (remaining > 0) { const group = remaining % 1000; if (group) parts.unshift(`${threeDigitWords(group)}${persianScales[scale] ? ` ${persianScales[scale]}` : ''}`); remaining = Math.floor(remaining / 1000); scale += 1; } return `${parts.join(' و ')} تومان`; };
  const normalizeSearch = (value) => String(value ?? '').trim().toLocaleLowerCase('fa-IR').replace(/ي/g, 'ی').replace(/ك/g, 'ک');
  const formatValue = (metric) => {
    if (!metric || !metric.available || metric.value === null || metric.value === undefined) return '<span class="analytics-missing">ثبت نشده</span>';
    if (typeof metric.value === 'object') return Object.entries(metric.value).map(([key, value]) => `<small>${escapeHtml(key)}: ${formatNumber(value)}</small>`).join(' ');
    return formatNumber(metric.value);
  };
  const fetchJson = (path) => fetch(path, {credentials: 'same-origin'}).then((response) => { if (!response.ok) throw new Error('request failed'); return response.json(); });

  if (window.OWNER_PANEL) {
    fetchJson('/api/tenants').then((data) => {
      const root = document.querySelector('#owner-summary');
      if (!root) return;
      if (!data.tenants?.length) { root.innerHTML = '<div class="loading-card">هنوز باتی به این حساب اختصاص داده نشده است.</div>'; return; }
      root.innerHTML = data.tenants.map((tenant) => `<article class="owner-card"><h3>${escapeHtml(tenant.display_name)}</h3><p>${escapeHtml(tenant.bot_id)} · ${escapeHtml(tenant.bot_type === 'advisor' ? 'مشاور' : 'فروش')} · وضعیت: ${escapeHtml(tenant.status)}</p><div class="owner-metrics" data-summary="${escapeHtml(tenant.bot_id)}">در حال دریافت آمار واقعی...</div>${tenant.bot_type === 'advisor' ? `<form method="post" action="/api/tenants/${encodeURIComponent(tenant.bot_id)}/contact" class="owner-contact-form"><input type="hidden" name="csrf_token" value="${escapeHtml(window.CSRF_TOKEN || '')}"><label>نام نمایشی مشاور<input name="advisor_name" required maxlength="200" value="${escapeHtml(tenant.contact_name || '')}"></label><label>شماره تماس<input name="advisor_phone" required inputmode="tel" value="${escapeHtml(tenant.contact_phone || '')}"></label><button class="button secondary" type="submit">ذخیره اطلاعات تماس</button><small>${escapeHtml(tenant.contact_apply_label || '')}</small></form>` : ''}</article>`).join('');
      data.tenants.forEach((tenant) => fetchJson(`/api/tenants/${encodeURIComponent(tenant.bot_id)}/summary`).then((summary) => { const node = document.querySelector(`[data-summary="${CSS.escape(tenant.bot_id)}"]`); if (node) node.textContent = `کاربران ${summary.users} · لیدها ${summary.leads} · رویدادها ${summary.events}`; }).catch(() => {}));
    }).catch(() => { const root = document.querySelector('#owner-summary'); if (root) root.innerHTML = '<div class="loading-card">دریافت اطلاعات ناموفق بود.</div>'; });
  }

  const detail = document.querySelector('[data-bot-id]');
  if (!detail) return;
  const botId = encodeURIComponent(detail.dataset.botId);
  const linkApi = `${detail.dataset.linkBuilder === 'standalone' ? '/api/panel/bots' : '/api/admin/bots'}/${botId}/search-links`;
  const state = {usersPage: 1, buttonsPage: 1, analyticsButtonsPage: 1, relatedPage: 1, relatedMetric: '', relatedButtonId: ''};
  const cachePanel = document.querySelector('#cache');
  const tabList = detail.querySelector('.tab-list');
  if (cachePanel && tabList && !tabList.querySelector('[data-cache-tab]')) {
    const cacheTab = document.createElement('a');
    cacheTab.className = 'tab-button'; cacheTab.href = '#cache'; cacheTab.dataset.cacheTab = '1'; cacheTab.dataset.sectionLink = 'cache'; cacheTab.textContent = 'کش';
    cacheTab.addEventListener('click', () => cachePanel.scrollIntoView({behavior: 'smooth', block: 'start'}));
    tabList.appendChild(cacheTab);
  }

  // Saved-filter deep links are scoped to this bot and use the same search flow
  // as a normal advisor conversation.  The panel is created here so the old
  // users/buttons markup stays compatible with older cached templates.
  const linkTab = document.createElement('button');
  linkTab.type = 'button'; linkTab.className = 'tab-button'; linkTab.dataset.tab = 'links';
  linkTab.textContent = 'لینک‌ساز';
  const analyticsTab = tabList?.querySelector('[data-analytics-tab]');
  if (tabList && !tabList.querySelector('[data-tab="links"]')) tabList.insertBefore(linkTab, analyticsTab || null);
  const linkPanel = document.createElement('div');
  linkPanel.className = 'tab-panel link-builder-v2'; linkPanel.dataset.panel = 'links';
  linkPanel.innerHTML = `
    <div class="panel-heading"><div><span class="eyebrow">فیلترهای ذخیره‌شده برای اشتراک در استوری</span><h3>ساخت لینک جستجو</h3></div><span class="status-pill neutral">لینک اختصاصی بات</span></div>
    <p class="muted-text">لینک‌های اختصاصی این بات را بسازید و با مشتری به اشتراک بگذارید.</p>
    <div class="link-main-tabs" role="tablist" aria-label="مدیریت لینک‌ها"><button type="button" class="tab-button active" data-link-main-tab="create">ساخت لینک جدید</button><button type="button" class="tab-button" data-link-main-tab="mine">لینک‌های من</button></div>
    <div class="link-mode-tabs" role="tablist"><button type="button" class="tab-button active" data-link-mode="filters">لینک با فیلتر</button><button type="button" class="tab-button" data-link-mode="codes">مجموعه آگهی‌ها با کد</button></div>
    <form class="form-grid link-builder-form" data-link-form>
      <label>عنوان داخلی لینک<input data-link-title maxlength="200" required placeholder="مثلاً خرید آپارتمان ولیعصر جنوبی"></label>
      <label class="link-codes-field" data-link-codes-section hidden>کدهای آگهی
        <textarea data-link-codes rows="5" dir="ltr" placeholder="58629, 58630\n58631 58632"></textarea>
        <small class="table-subtext">کدها را با فاصله، ویرگول فارسی/انگلیسی یا خط جدید وارد کن. تکراری‌ها یکی می‌شوند.</small>
        <div class="link-code-preview" data-link-code-preview><span class="muted-text">هنوز کدی وارد نشده است.</span></div>
      </label>
      <label>نوع معامله<div class="link-input-with-clear"><select data-link-trade><option value="">همهٔ انواع معامله</option></select><button type="button" class="button ghost small" data-link-clear="trade">پاک‌کردن</button></div></label>
      <label>نوع ملک<div class="link-input-with-clear"><select data-link-ptype><option value="">همهٔ انواع ملک</option></select><button type="button" class="button ghost small" data-link-clear="ptype">پاک‌کردن</button></div></label>
      <label class="link-area-field">مناطق واقعی منبع
        <div class="link-region-groups" data-link-region-groups><small class="table-subtext">گروه‌های ذخیره‌شده</small><div class="link-group-options" data-link-group-options><span class="muted-text">در حال دریافت گروه‌ها...</span></div></div>
        <div class="link-area-search"><input data-link-area-search type="search" placeholder="جستجوی نام منطقه..." autocomplete="off"><button type="button" class="button ghost small" data-link-clear="area_search">پاک‌کردن جستجو</button></div>
        <div class="link-area-picker" data-link-area-picker aria-live="polite"><span class="muted-text">در حال دریافت مناطق واقعی منبع...</span></div>
        <div class="link-area-chips" data-link-area-chips></div>
        <button type="button" class="button ghost small" data-link-clear="areas">پاک‌کردن همهٔ مناطق</button>
         <small class="table-subtext" data-link-area-status></small>
      </label>
      <label>حداقل قیمت (تومان)<div class="link-input-with-clear"><input data-link-price-min inputmode="numeric" type="text" dir="ltr" placeholder="مثلاً ۳٬۰۰۰٬۰۰۰"><button type="button" class="button ghost small" data-link-clear="price_min">پاک‌کردن</button></div><small class="price-words" data-price-words="min">مبلغ وارد نشده</small></label>
      <label>حداکثر قیمت (تومان)<div class="link-input-with-clear"><input data-link-price-max inputmode="numeric" type="text" dir="ltr" placeholder="مثلاً ۲۰٬۰۰۰٬۰۰۰"><button type="button" class="button ghost small" data-link-clear="price_max">پاک‌کردن</button></div><small class="price-words" data-price-words="max">مبلغ وارد نشده</small></label>
      <label>حداقل متراژ<div class="link-input-with-clear"><input data-link-space-min inputmode="numeric" type="number" min="1"><button type="button" class="button ghost small" data-link-clear="space_min">پاک‌کردن</button></div></label>
      <label>حداکثر متراژ<div class="link-input-with-clear"><input data-link-space-max inputmode="numeric" type="number" min="1"><button type="button" class="button ghost small" data-link-clear="space_max">پاک‌کردن</button></div></label>
      <label>حداقل طبقه<div class="link-input-with-clear"><input data-link-floor-min inputmode="numeric" type="number" min="1"><button type="button" class="button ghost small" data-link-clear="floor_min">پاک‌کردن</button></div></label>
      <label>حداکثر طبقه<div class="link-input-with-clear"><input data-link-floor-max inputmode="numeric" type="number" min="1"><button type="button" class="button ghost small" data-link-clear="floor_max">پاک‌کردن</button></div></label>
      <label>حداقل تعداد اتاق<div class="link-input-with-clear"><input data-link-rooms-min inputmode="numeric" type="number" min="1"><button type="button" class="button ghost small" data-link-clear="rooms_min">پاک‌کردن</button></div></label>
      <label>حداکثر تعداد اتاق<div class="link-input-with-clear"><input data-link-rooms-max inputmode="numeric" type="number" min="1"><button type="button" class="button ghost small" data-link-clear="rooms_max">پاک‌کردن</button></div></label>
      <label>حداقل کل طبقات<div class="link-input-with-clear"><input data-link-total-floors-min inputmode="numeric" type="number" min="1"><button type="button" class="button ghost small" data-link-clear="total_floors_min">پاک‌کردن</button></div></label>
      <label>حداکثر کل طبقات<div class="link-input-with-clear"><input data-link-total-floors-max inputmode="numeric" type="number" min="1"><button type="button" class="button ghost small" data-link-clear="total_floors_max">پاک‌کردن</button></div></label>
      <label>حداقل واحد در طبقه<div class="link-input-with-clear"><input data-link-units-min inputmode="numeric" type="number" min="1"><button type="button" class="button ghost small" data-link-clear="units_min">پاک‌کردن</button></div></label>
      <label>حداکثر واحد در طبقه<div class="link-input-with-clear"><input data-link-units-max inputmode="numeric" type="number" min="1"><button type="button" class="button ghost small" data-link-clear="units_max">پاک‌کردن</button></div></label>
      <label>نوع ساخت
        <select data-link-construct multiple size="3"><option value="complex">مجتمع</option><option value="personal">شخصی‌ساز</option><option value="tower">برج</option></select>
        <button type="button" class="button ghost small" data-link-clear="construct_types">پاک‌کردن</button><small class="table-subtext">انتخاب چند مورد مجاز است.</small>
      </label>
      <label>نوع سند
        <select data-link-deed multiple size="1"><option value="sixdong">شش‌دانگ</option></select>
        <button type="button" class="button ghost small" data-link-clear="deed_types">پاک‌کردن</button>
      </label>
      <fieldset class="link-feature-fieldset" data-link-filter-only><legend>امکانات و ویژگی‌ها</legend><div class="link-feature-grid">
        <label class="check-option"><input type="checkbox" data-link-feature="elevator"> آسانسور</label>
        <label class="check-option"><input type="checkbox" data-link-feature="parking"> پارکینگ</label>
        <label class="check-option"><input type="checkbox" data-link-feature="warehouse"> انباری</label>
        <label class="check-option"><input type="checkbox" data-link-feature="installation"> نصبیات</label>
        <label class="check-option"><input type="checkbox" data-link-feature="luxury"> لوکس</label>
        <label class="check-option"><input type="checkbox" data-link-feature="ocasion"> معاوضه</label>
        <label class="check-option"><input type="checkbox" data-link-feature="urgent"> فوری</label>
      </div><small class="table-subtext">فقط گزینه‌های فعال ارسال می‌شوند؛ گزینهٔ خاموش محدودیت منفی ایجاد نمی‌کند.</small></fieldset>
      <label>انقضای اختیاری<div class="link-input-with-clear"><input data-link-expires type="datetime-local"><button type="button" class="button ghost small" data-link-clear="expires">پاک‌کردن</button></div></label>
      <div class="link-filter-summary" data-link-summary>خلاصهٔ فیلتر پس از انتخاب نمایش داده می‌شود.</div>
      <button class="button primary" type="submit" data-link-submit>ساخت لینک قابل اشتراک</button>
      <button class="button ghost" type="button" data-link-cancel-edit hidden>انصراف از ویرایش</button>
    </form>
    <div class="notice error" data-link-error hidden></div>
    <div class="notice ok" data-link-created hidden></div>
     <div class="panel-heading link-list-heading"><h3>لینک‌های این بات</h3><span class="muted-text">وضعیت آماده‌سازی و آمار ورود مشتری‌ها از لینک را ببینید.</span></div>
     <div class="table-wrap responsive-table"><table><thead><tr><th>عنوان</th><th>شناسه</th><th>فیلترها</th><th>آماده‌سازی</th><th>ورود</th><th>کاربر یکتا</th><th>جستجوی موفق</th><th>بازدید</th><th>وضعیت</th><th>عملیات</th></tr></thead><tbody data-links-body><tr><td colspan="10" class="empty-state">در حال دریافت لینک‌ها...</td></tr></tbody></table></div>`;
  (detail.querySelector('.detail-tabs') || detail.querySelector('.bot-main-sections') || detail).appendChild(linkPanel);

  const linkForm = linkPanel.querySelector('[data-link-form]');
  const builder = document.createElement('section'); builder.className = 'link-create';
  const summary = document.createElement('h3'); summary.textContent = 'ساخت لینک اختصاصی'; builder.append(summary);
  linkPanel.prepend(builder);
  [...linkPanel.children].filter(node => node === linkForm || node.classList.contains('link-mode-tabs')).forEach(node => builder.append(node));
  linkPanel.querySelector('h3').textContent = 'لینک‌های این بات';
  summary.textContent = 'ساخت لینک اختصاصی';
  const results = document.createElement('div'); results.className = 'link-results'; results.dataset.linksBody = '';
  results.innerHTML = '<div class="empty-state">در حال دریافت لینک‌ها…</div>';
  linkPanel.querySelector('.table-wrap').replaceWith(results);
  linkPanel.querySelector('[data-link-error]').setAttribute('role', 'alert');
  linkPanel.querySelector('[data-link-created]').setAttribute('role', 'status');
  const linkListHeading = linkPanel.querySelector('.link-list-heading');
  const setLinkMainTab = (tab) => {
    linkMainTab = tab === 'mine' ? 'mine' : 'create';
    linkPanel.querySelectorAll('[data-link-main-tab]').forEach((button) => button.classList.toggle('active', button.dataset.linkMainTab === linkMainTab));
    builder.hidden = linkMainTab !== 'create';
    linkListHeading?.toggleAttribute('hidden', linkMainTab !== 'mine');
    results.hidden = linkMainTab !== 'mine';
  };
  linkPanel.querySelectorAll('[data-link-main-tab]').forEach((button) => button.addEventListener('click', () => setLinkMainTab(button.dataset.linkMainTab)));
  linkForm.addEventListener('input', () => linkForm.dataset.dirty = '1');

  const linkError = linkPanel.querySelector('[data-link-error]');
  const linkCreated = linkPanel.querySelector('[data-link-created]');
  const linkSummary = linkPanel.querySelector('[data-link-summary]');
  const linkOptions = {trades: [], property_types: [], areas: [], region_groups: []};
  let linkMaxCodes = 5000;
  const linkLabels = {trade: 'نوع معامله', ptype: 'نوع ملک', area_ids: 'مناطق', area_group_ids: 'گروه‌های مناطق', price_min: 'حداقل قیمت', price_max: 'حداکثر قیمت', space_min: 'حداقل متراژ', space_max: 'حداکثر متراژ'};
  let editingShortId = '';
  let editingVersion = 0;
  let linkMainTab = 'create';
  let linkMode = 'filters';
  let linkCodes = [];
  let linkDisplayLimit = 8;
  let selectedAreaIds = new Set();
  let selectedGroupIds = new Set();
  let manualAreaIds = new Set();
  const showLinkError = (message) => { linkError.textContent = message; linkError.hidden = !message; };
  const parseLinkCodes = (value) => {
    const normalized = normalizeDigits(value);
    const seen = new Set();
    return normalized.split(/[\s,،]+/).map((item) => item.trim()).filter((item) => item && !seen.has(item) && (seen.add(item), true));
  };
  const renderCodePreview = (syncInput = false) => {
    const preview = linkPanel.querySelector('[data-link-code-preview]');
    if (!preview) return;
    preview.innerHTML = linkCodes.length ? `<div class="link-code-count">${formatNumber(linkCodes.length)} کد یکتا${linkCodes.length > 100 ? ' · پیش‌نمایش ۱۰۰ کد نخست؛ همهٔ کدها ذخیره می‌شوند' : ''}</div>${linkCodes.slice(0,100).map((code, index) => `<span class="link-code-chip" dir="ltr"><button type="button" data-code-up="${index}" aria-label="بالا بردن">↑</button><button type="button" data-code-down="${index}" aria-label="پایین بردن">↓</button><b>${escapeHtml(code)}</b><button type="button" data-code-remove="${index}" aria-label="حذف">×</button></span>`).join('')}` : '<span class="muted-text">هنوز کدی وارد نشده است.</span>';
    if (syncInput) linkPanel.querySelector('[data-link-codes]').value = linkCodes.join('\n');
    preview.querySelectorAll('[data-code-remove]').forEach((button) => button.addEventListener('click', () => { linkCodes.splice(Number(button.dataset.codeRemove), 1); renderCodePreview(true); renderLinkSummary(); }));
    preview.querySelectorAll('[data-code-up]').forEach((button) => button.addEventListener('click', () => { const index = Number(button.dataset.codeUp); if (index > 0) [linkCodes[index - 1], linkCodes[index]] = [linkCodes[index], linkCodes[index - 1]]; renderCodePreview(true); renderLinkSummary(); }));
    preview.querySelectorAll('[data-code-down]').forEach((button) => button.addEventListener('click', () => { const index = Number(button.dataset.codeDown); if (index < linkCodes.length - 1) [linkCodes[index], linkCodes[index + 1]] = [linkCodes[index + 1], linkCodes[index]]; renderCodePreview(true); renderLinkSummary(); }));
  };
  const setLinkMode = (mode) => {
    linkMode = mode === 'codes' ? 'codes' : 'filters';
    linkPanel.querySelectorAll('[data-link-mode]').forEach((button) => button.classList.toggle('active', button.dataset.linkMode === linkMode));
    linkPanel.querySelector('[data-link-codes-section]')?.toggleAttribute('hidden', linkMode !== 'codes');
    linkPanel.querySelectorAll('[data-link-form] > label').forEach((label) => {
      const isTitle = Boolean(label.querySelector('[data-link-title]'));
      const isExpiry = Boolean(label.querySelector('[data-link-expires]'));
      const isCodes = label.matches('[data-link-codes-section]');
      label.toggleAttribute('hidden', linkMode === 'codes' ? (!isTitle && !isExpiry && !isCodes) : isCodes);
    });
    linkPanel.querySelectorAll('[data-link-filter-only]').forEach((element) => element.toggleAttribute('hidden', linkMode === 'codes'));
    // The title and expiry remain useful in both modes; collection links do not
    // silently retain old filter values when switched.
    if (linkMode === 'codes') {
      ['trade', 'ptype', 'areas', 'price_min', 'price_max', 'space_min', 'space_max', 'floor_min', 'floor_max', 'rooms_min', 'rooms_max', 'total_floors_min', 'total_floors_max', 'units_min', 'units_max'].forEach((key) => {
        if (key === 'areas') { selectedAreaIds.clear(); manualAreaIds.clear(); selectedGroupIds.clear(); }
        else linkPanel.querySelector(`[data-link-${key.replaceAll('_', '-')}]`)?.setAttribute('value', '');
        const field = linkPanel.querySelector(`[data-link-${key.replaceAll('_', '-')}]`);
        if (field && 'value' in field) field.value = '';
      });
      linkPanel.querySelectorAll('[data-link-construct] option, [data-link-deed] option').forEach((option) => { option.selected = false; });
      linkPanel.querySelectorAll('[data-link-feature]').forEach((input) => { input.checked = false; });
      renderRegionGroups(); renderAreaPicker(); renderPriceHelpers();
    }
    renderCodePreview(); renderLinkSummary();
  };
  const areaById = (id) => (linkOptions.areas || []).find((item) => String(item.value) === String(id));
  const groupById = (id) => (linkOptions.region_groups || []).find((item) => String(item.id) === String(id));
  const renderRegionGroups = () => {
    const box = linkPanel.querySelector('[data-link-group-options]');
    if (!box) return;
    box.innerHTML = (linkOptions.region_groups || []).length
      ? linkOptions.region_groups.map((group) => `<button type="button" class="link-group-option${selectedGroupIds.has(String(group.id)) ? ' selected' : ''}" data-region-group="${escapeHtml(group.id)}">${selectedGroupIds.has(String(group.id)) ? '✓ ' : ''}${escapeHtml(group.name)} <small>(${formatNumber(group.region_count || 0)})</small></button>`).join('')
      : '<span class="muted-text">گروه ذخیره‌شده‌ای وجود ندارد.</span>';
    box.querySelectorAll('[data-region-group]').forEach((button) => button.addEventListener('click', () => {
      const id = String(button.dataset.regionGroup); const group = groupById(id); if (!group) return;
      if (selectedGroupIds.has(id)) selectedGroupIds.delete(id); else selectedGroupIds.add(id);
      selectedAreaIds = new Set([...manualAreaIds]);
      selectedGroupIds.forEach((groupId) => (groupById(groupId)?.region_ids || []).forEach((areaId) => selectedAreaIds.add(String(areaId))));
      renderRegionGroups(); renderAreaPicker(); renderLinkSummary();
    }));
  };
  const renderAreaPicker = () => {
    const picker = linkPanel.querySelector('[data-link-area-picker]');
    const chips = linkPanel.querySelector('[data-link-area-chips]');
    if (!picker || !chips) return;
    if (!(linkOptions.areas || []).length) {
      picker.innerHTML = `<span class="muted-text">${escapeHtml(linkOptions.source_error || 'فهرست مناطق از منبع دریافت نشد.')}</span>`;
      chips.innerHTML = '';
      return;
    }
    const query = normalizeSearch(linkPanel.querySelector('[data-link-area-search]')?.value || '');
    const visibleAreas = (linkOptions.areas || []).filter((item) => !query || normalizeSearch(item.label).includes(query) || normalizeSearch(item.value).includes(query));
    picker.innerHTML = visibleAreas.length ? visibleAreas.map((item) => `<button type="button" class="link-area-option${selectedAreaIds.has(String(item.value)) ? ' selected' : ''}" data-area-option="${escapeHtml(item.value)}">${selectedAreaIds.has(String(item.value)) ? '✓ ' : ''}${escapeHtml(item.label)}</button>`).join('') : `<span class="muted-text">منطقه‌ای با این نام پیدا نشد.</span>`;
    chips.innerHTML = [...selectedAreaIds].map((id) => {
      const item = areaById(id);
      return item ? `<button type="button" class="link-area-chip" data-remove-area="${escapeHtml(id)}">${escapeHtml(item.label)} <span aria-hidden="true">×</span></button>` : '';
    }).join('');
    picker.querySelectorAll('[data-area-option]').forEach((button) => button.addEventListener('click', () => {
      const id = String(button.dataset.areaOption || '');
      if (selectedAreaIds.has(id)) { selectedAreaIds.delete(id); manualAreaIds.delete(id); } else { selectedAreaIds.add(id); manualAreaIds.add(id); }
      renderAreaPicker(); renderLinkSummary();
    }));
    chips.querySelectorAll('[data-remove-area]').forEach((button) => button.addEventListener('click', () => {
      selectedAreaIds.delete(String(button.dataset.removeArea || ''));
      manualAreaIds.delete(String(button.dataset.removeArea || ''));
      renderAreaPicker(); renderLinkSummary();
    }));
  };
  const linkFormValues = () => ({
    title: linkPanel.querySelector('[data-link-title]').value.trim(),
    mode: linkMode,
    codes: linkMode === 'codes' ? [...linkCodes] : [],
    trade: linkPanel.querySelector('[data-link-trade]').value || null,
    ptype: linkPanel.querySelector('[data-link-ptype]').value || null,
    area_ids: [...selectedAreaIds],
    area_group_ids: [...selectedGroupIds].map((id) => Number(id)).filter(Number.isInteger),
    area_ids_explicit: true,
    area_all_selected: false,
    price_min: parseNumericInput(linkPanel.querySelector('[data-link-price-min]').value),
    price_max: parseNumericInput(linkPanel.querySelector('[data-link-price-max]').value),
    space_min: parseNumericInput(linkPanel.querySelector('[data-link-space-min]').value),
    space_max: parseNumericInput(linkPanel.querySelector('[data-link-space-max]').value),
    floor_min: parseNumericInput(linkPanel.querySelector('[data-link-floor-min]').value),
    floor_max: parseNumericInput(linkPanel.querySelector('[data-link-floor-max]').value),
    rooms_min: parseNumericInput(linkPanel.querySelector('[data-link-rooms-min]').value),
    rooms_max: parseNumericInput(linkPanel.querySelector('[data-link-rooms-max]').value),
    total_floors_min: parseNumericInput(linkPanel.querySelector('[data-link-total-floors-min]').value),
    total_floors_max: parseNumericInput(linkPanel.querySelector('[data-link-total-floors-max]').value),
    units_min: parseNumericInput(linkPanel.querySelector('[data-link-units-min]').value),
    units_max: parseNumericInput(linkPanel.querySelector('[data-link-units-max]').value),
    construct_types: [...linkPanel.querySelector('[data-link-construct]').selectedOptions].map((option) => option.value),
    deed_types: [...linkPanel.querySelector('[data-link-deed]').selectedOptions].map((option) => option.value),
    ...Object.fromEntries([...linkPanel.querySelectorAll('[data-link-feature]')].map((input) => [input.dataset.linkFeature, input.checked ? true : null])),
    expires_at: linkPanel.querySelector('[data-link-expires]').value || null,
  });
  const renderPriceHelpers = () => ['min', 'max'].forEach((side) => {
    const input = linkPanel.querySelector(`[data-link-price-${side}]`);
    const words = linkPanel.querySelector(`[data-price-words="${side}"]`);
    if (!input || !words) return;
    const amount = parseNumericInput(input.value);
    words.textContent = amount === null ? 'مبلغ وارد نشده' : numberToPersianWords(amount);
  });
  const renderLinkSummary = () => {
    const values = linkFormValues();
    if (values.mode === 'codes') {
      linkSummary.textContent = values.codes.length ? `مجموعهٔ این لینک: ${formatNumber(values.codes.length)} کد · ترتیب ارسال حفظ می‌شود` : 'کدهای آگهی را وارد کن؛ کدهای تکراری فقط یک بار حساب می‌شوند.';
      return;
    }
    const parts = [];
    if (values.trade) parts.push(`${linkLabels.trade}: ${values.trade}`);
    if (values.ptype) parts.push(`${linkLabels.ptype}: ${values.ptype}`);
    if (values.area_ids.length) parts.push(`${linkLabels.area_ids}: ${values.area_ids.map((id) => areaById(id)?.label || id).join('، ')}`);
    if (values.price_min !== null || values.price_max !== null) parts.push(`قیمت: ${formatMoney(values.price_min) || '—'} تا ${formatMoney(values.price_max) || '—'} تومان`);
    if (values.space_min !== null || values.space_max !== null) parts.push(`متراژ: ${formatMoney(values.space_min) || '—'} تا ${formatMoney(values.space_max) || '—'} متر`);
    for (const [key, label] of [['floor', 'طبقه'], ['rooms', 'اتاق'], ['total-floors', 'کل طبقات'], ['units', 'واحد در طبقه']]) {
      const min = parseNumericInput(linkPanel.querySelector(`[data-link-${key}-min]`)?.value);
      const max = parseNumericInput(linkPanel.querySelector(`[data-link-${key}-max]`)?.value);
      if (min !== null || max !== null) parts.push(`${label}: ${formatMoney(min) || '—'} تا ${formatMoney(max) || '—'}`);
    }
    const construct = values.construct_types.join('، ');
    const deeds = values.deed_types.join('، ');
    if (construct) parts.push(`نوع ساخت: ${construct}`);
    if (deeds) parts.push(`سند: ${deeds}`);
    const features = ['elevator', 'parking', 'warehouse', 'installation', 'luxury', 'ocasion', 'urgent'].filter((key) => values[key]);
    if (features.length) parts.push(`ویژگی‌ها: ${features.join('، ')}`);
    linkSummary.textContent = parts.length ? `فیلترهای این لینک: ${parts.join(' · ')}` : 'بدون محدودیت؛ همهٔ آگهی‌های معتبر منبع همان بات نمایش داده می‌شوند.';
  };
  const renderLinks = (links) => {
    const body = linkPanel.querySelector('[data-links-body]');
    body.innerHTML = links.slice(0,linkDisplayLimit).map((link) => {
      const filterText = link.filters?.mode === 'codes'
        ? `مجموعه کد · ${formatNumber(link.filters.codes?.length || 0)} کد${(link.filters.codes || []).length ? ` · ${(link.filters.codes || []).slice(0, 4).join('، ')}${link.filters.codes.length > 4 ? ' …' : ''}` : ''}`
        : Object.entries(link.filters || {})
          .filter(([key, value]) => key !== 'area_all_selected' && key !== 'mode' && value !== null && value !== undefined && value !== '' && (!Array.isArray(value) || value.length))
          .map(([key, value]) => {
            if (key === 'area_ids' && Array.isArray(value)) value = value.map((id) => areaById(id)?.label || id);
            if (['price_min', 'price_max', 'space_min', 'space_max'].includes(key) && value !== null && value !== undefined) value = formatMoney(value);
            return `${linkLabels[key] || key}: ${Array.isArray(value) ? value.join('، ') : value}`;
          }).join(' · ') || 'بدون فیلتر';
      const edit = `<button class="button ghost small" data-edit-link="${escapeHtml(link.short_id)}">ویرایش</button>`;
      const retry = (link.preparation?.status === 'error' || (link.preparation?.temporary_failed_codes || []).length) ? `<button class="button ghost small" data-retry-link="${escapeHtml(link.short_id)}">تلاش دوباره</button>` : '';
      const action = link.is_active ? `${retry}<button class="button ghost small" data-deactivate-link="${escapeHtml(link.short_id)}">غیرفعال‌کردن</button>` : '<span class="status-pill danger">غیرفعال</span>';
      const copy = link.url ? `<button class="button secondary small" data-copy-link="${escapeHtml(link.url)}">کپی لینک</button>` : '';
      const prep = link.preparation || {};
      const prepText = `${prep.status_label || 'وضعیت نامشخص'}${prep.result_count !== null && prep.result_count !== undefined ? ` · ${formatNumber(prep.result_count)} آگهی` : ''}`;
      const prepClass = prep.status === 'ready' || prep.status === 'ready_empty' ? 'success' : (prep.status === 'error' ? 'danger' : 'neutral');
      const missingCodes = (prep.missing_codes || []).join('، ');
      const temporaryCodes = (prep.temporary_failed_codes || []).join('، ');
      const collectionStats = prep.mode === 'codes' ? (prep.status === 'preparing'
        ? `پردازش ${formatNumber(prep.processed_count || 0)} از ${formatNumber(prep.requested_count || 0)}`
        : `آماده ${formatNumber(prep.result_count || 0)} از ${formatNumber(prep.requested_count || 0)} · ناموجود/غیرفعال ${formatNumber(prep.missing_codes?.length || 0)}${missingCodes ? ` (${missingCodes})` : ''} · خطای موقت ${formatNumber(prep.temporary_failed_codes?.length || 0)}${temporaryCodes ? ` (${temporaryCodes})` : ''}`) : '';
      const prepDetail = collectionStats || prep.error || prep.last_successful_update || 'هنوز به‌روزرسانی موفقی ثبت نشده';
      const open = link.url ? `<a class="button ghost small" href="${escapeHtml(link.url)}" target="_blank" rel="noopener">باز کردن در بله</a>` : '';
      return `<article class="link-result-card"><header><h3>${escapeHtml(link.title)}</h3><span class="status-pill ${link.is_active ? 'success' : 'danger'}">${link.is_active ? 'فعال' : 'غیرفعال'}</span></header><p>${escapeHtml(filterText)}</p><a class="link-result-url" href="${escapeHtml(link.url || '#')}" target="_blank" rel="noopener">${escapeHtml(link.url || 'نام کاربری بات ثبت نشده است')}</a><span class="status-pill ${prepClass}">${escapeHtml(prepText)}</span><p>${escapeHtml(prepDetail)}</p><div class="link-result-stats"><span><b>${formatNumber(link.entry_count)}</b>ورود</span><span><b>${formatNumber(link.unique_users)}</b>کاربر یکتا</span><span><b>${formatNumber(link.successful_searches)}</b>جستجوی موفق</span><span><b>${formatNumber(link.visits)}</b>بازدید</span></div><div class="link-actions">${copy}${open}${edit}${action}</div></article>`;
    }).join('') || '<div class="panel empty-state">هنوز لینکی برای این بات ساخته نشده است. کدها یا فیلترها را وارد کنید و نخستین لینک را بسازید.</div>';
    if (links.length > linkDisplayLimit) {
      const more = document.createElement('button'); more.type = 'button'; more.className = 'button secondary'; more.textContent = `نمایش لینک‌های بیشتر (${formatNumber(links.length - linkDisplayLimit)})`;
      more.addEventListener('click', () => { linkDisplayLimit += 8; renderLinks(links); }); body.append(more);
    }
    body.querySelectorAll('[data-copy-link]').forEach((button) => button.addEventListener('click', async () => {
      try { await navigator.clipboard.writeText(button.dataset.copyLink); button.textContent = '✅ کپی شد'; button.classList.add('copy-confirmed'); window.setTimeout(() => { button.textContent = 'کپی لینک'; button.classList.remove('copy-confirmed'); }, 2200); } catch (_) { window.prompt('لینک را کپی کن', button.dataset.copyLink); }
    }));
    body.querySelectorAll('[data-edit-link]').forEach((button) => button.addEventListener('click', () => {
      const link = (window.__advisorSearchLinks || []).find((item) => item.short_id === button.dataset.editLink);
      if (!link) return;
      setLinkMainTab('create');
      builder.open = true;
      editingShortId = link.short_id;
      editingVersion = Number(link.content_version || 1);
      setLinkMode(link.filters?.mode === 'codes' ? 'codes' : 'filters');
      linkCodes = [...(link.filters?.codes || [])];
      linkPanel.querySelector('[data-link-codes]').value = linkCodes.join('\n');
      renderCodePreview();
      linkPanel.querySelector('[data-link-title]').value = link.title || '';
      linkPanel.querySelector('[data-link-trade]').value = link.filters?.trade || '';
      linkPanel.querySelector('[data-link-ptype]').value = link.filters?.ptype || '';
      selectedAreaIds = new Set((link.filters?.area_ids || []).map((id) => String(id)));
      manualAreaIds = new Set(selectedAreaIds);
      selectedGroupIds = new Set((link.filters?.area_group_ids || []).map((id) => String(id)).filter((id) => groupById(id)));
      if (link.filters?.mode !== 'codes') {
        ['price_min', 'price_max', 'space_min', 'space_max', 'floor_min', 'floor_max', 'rooms_min', 'rooms_max', 'total_floors_min', 'total_floors_max', 'units_min', 'units_max'].forEach((key) => { const field = linkPanel.querySelector(`[data-link-${key.replaceAll('_', '-')}]`); const value = link.filters?.[key]; field.value = key.startsWith('price_') ? formatMoney(value) : (value ?? ''); });
      }
      linkPanel.querySelectorAll('[data-link-construct] option').forEach((option) => { option.selected = (link.filters?.construct_types || []).includes(option.value); });
      linkPanel.querySelectorAll('[data-link-deed] option').forEach((option) => { option.selected = (link.filters?.deed_types || []).includes(option.value); });
      linkPanel.querySelectorAll('[data-link-feature]').forEach((input) => { input.checked = link.filters?.[input.dataset.linkFeature] === true; });
      linkPanel.querySelector('[data-link-expires]').value = link.expires_at ? new Date(link.expires_at).toISOString().slice(0, 16) : '';
      linkPanel.querySelector('[data-link-submit]').textContent = 'ذخیرهٔ تغییرات لینک';
      linkPanel.querySelector('[data-link-cancel-edit]').hidden = false;
      renderRegionGroups(); renderAreaPicker(); renderPriceHelpers(); renderLinkSummary(); linkPanel.scrollIntoView({behavior: 'smooth', block: 'start'});
    }));
    body.querySelectorAll('[data-deactivate-link]').forEach((button) => button.addEventListener('click', async () => {
      if (!window.confirm('این لینک غیرفعال شود؟')) return;
      const csrf = document.querySelector('input[name="csrf_token"]')?.value || '';
      try {
      const response = await fetch(`${linkApi}/${encodeURIComponent(button.dataset.deactivateLink)}/deactivate`, {method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({csrf_token: csrf})});
      if (!response.ok) { showLinkError('غیرفعال‌کردن لینک انجام نشد.'); return; }
      loadSearchLinks();
      } catch { showLinkError('ارتباط قطع است؛ غیرفعال‌کردن لینک تأیید نشد.'); }
    }));
    body.querySelectorAll('[data-retry-link]').forEach((button) => button.addEventListener('click', async () => {
      const csrf = document.querySelector('input[name="csrf_token"]')?.value || '';
      try {
      const response = await fetch(`${linkApi}/${encodeURIComponent(button.dataset.retryLink)}/retry`, {method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({csrf_token: csrf})});
      if (!response.ok) { showLinkError('تلاش دوباره برای آماده‌سازی انجام نشد.'); return; }
      loadSearchLinks();
      } catch { showLinkError('ارتباط قطع است؛ درخواست آماده‌سازی تأیید نشد.'); }
    }));
  };
  let linkPollTimer = null;
  let linkLoadInFlight = false;
  const scheduleLinkReload = (delay = 8000) => {
    if (linkPollTimer) window.clearTimeout(linkPollTimer);
    linkPollTimer = window.setTimeout(() => { linkPollTimer = null; loadSearchLinks(); }, delay);
  };
  function loadSearchLinks() {
    if (linkLoadInFlight || !linkPanel.classList.contains('active')) return;
    linkLoadInFlight = true;
    let shouldPoll = false;
    const requestedMode = linkMode;
    fetchJson(`${linkApi}?mode=${requestedMode}`).then((data) => {
      if (requestedMode === 'codes') {
        linkMaxCodes = Number(data.code_links_max_codes || 5000);
        window.__advisorSearchLinks = data.links || [];
        renderLinks(data.links || []);
        shouldPoll = (data.links || []).some((item) => ['preparing', 'stale', 'not_prepared'].includes(item.preparation?.status));
        return;
      }
      Object.assign(linkOptions, data.options || {});
      const tradeSelect = linkPanel.querySelector('[data-link-trade]');
      const ptypeSelect = linkPanel.querySelector('[data-link-ptype]');
      const currentTrade = tradeSelect.value, currentType = ptypeSelect.value;
      tradeSelect.innerHTML = '<option value="">همهٔ انواع معامله</option>' + (linkOptions.trades || []).map((item) => `<option value="${escapeHtml(item.value)}">${escapeHtml(item.label)}</option>`).join('');
      ptypeSelect.innerHTML = '<option value="">همهٔ انواع ملک</option>' + (linkOptions.property_types || []).map((item) => `<option value="${escapeHtml(item.value)}">${escapeHtml(item.label)}</option>`).join('');
      tradeSelect.value = currentTrade; ptypeSelect.value = currentType;
      renderRegionGroups(); renderAreaPicker();
       if (linkOptions.unsupported_note) { const note = linkPanel.querySelector('.muted-text'); if (note) note.textContent = linkOptions.unsupported_note; }
       if (linkMode !== 'codes' && linkOptions.source_error && !linkOptions.area_source_stale) showLinkError(linkOptions.source_error);
       else showLinkError('');
       const areaStatus = linkPanel.querySelector('[data-link-area-status]');
       if (areaStatus) areaStatus.textContent = linkOptions.area_source_stale ? `آخرین فهرست سالم مناطق نمایش داده شد؛ خطای تازه‌سازی: ${linkOptions.area_source_error || 'نامشخص'}` : (linkOptions.area_last_valid_at ? `آخرین پاسخ معتبر: ${linkOptions.area_last_valid_at}` : '');
      window.__advisorSearchLinks = data.links || [];
      renderLinks(data.links || []);
      if ((data.links || []).some((item) => ['preparing', 'stale', 'not_prepared'].includes(item.preparation?.status))) {
        shouldPoll = true;
      }
    }).catch(() => showLinkError('دریافت لینک‌های این بات انجام نشد.')).finally(() => {
      linkLoadInFlight = false;
      if (shouldPoll) scheduleLinkReload();
    });
  }
  linkPanel.querySelectorAll('[data-link-mode]').forEach((button) => button.addEventListener('click', () => { setLinkMode(button.dataset.linkMode); loadSearchLinks(); }));
  linkPanel.querySelector('[data-link-codes]')?.addEventListener('input', (event) => { linkCodes = parseLinkCodes(event.target.value); renderCodePreview(); renderLinkSummary(); });
  linkForm.querySelectorAll('input,select').forEach((input) => input.addEventListener('input', () => {
    if (input.matches('[data-link-price-min], [data-link-price-max]')) {
      const amount = parseNumericInput(input.value);
      input.value = amount === null ? '' : formatMoney(amount);
      renderPriceHelpers();
    }
    renderLinkSummary();
  }));
  linkForm.querySelectorAll('select').forEach((input) => input.addEventListener('change', renderLinkSummary));
  linkPanel.querySelector('[data-link-area-search]')?.addEventListener('input', renderAreaPicker);
  linkPanel.querySelectorAll('[data-link-clear]').forEach((button) => button.addEventListener('click', () => {
    const key = button.dataset.linkClear;
    if (key === 'areas') { selectedAreaIds.clear(); manualAreaIds.clear(); selectedGroupIds.clear(); renderRegionGroups(); renderAreaPicker(); }
    else if (key === 'area_search') { linkPanel.querySelector('[data-link-area-search]').value = ''; renderAreaPicker(); }
    else if (key === 'expires') linkPanel.querySelector('[data-link-expires]').value = '';
    else if (key === 'construct_types' || key === 'deed_types') linkPanel.querySelectorAll(`[data-link-${key === 'construct_types' ? 'construct' : 'deed'}] option`).forEach((option) => { option.selected = false; });
    else { linkPanel.querySelector(`[data-link-${key.replaceAll('_', '-')}]`).value = ''; renderPriceHelpers(); }
    renderLinkSummary();
  }));
  linkPanel.querySelector('[data-link-cancel-edit]')?.addEventListener('click', () => {
    editingShortId = ''; editingVersion = 0; selectedAreaIds.clear(); manualAreaIds.clear(); selectedGroupIds.clear(); linkCodes = []; linkForm.reset(); linkPanel.querySelector('[data-link-codes]').value = ''; linkPanel.querySelector('[data-link-area-search]').value = ''; setLinkMode('filters'); renderRegionGroups(); renderPriceHelpers();
    linkPanel.querySelector('[data-link-submit]').textContent = 'ساخت لینک قابل اشتراک';
    linkPanel.querySelector('[data-link-cancel-edit]').hidden = true;
    renderAreaPicker(); renderLinkSummary();
  });
  linkForm.addEventListener('submit', async (event) => {
    event.preventDefault(); if (linkForm.dataset.saving) return; showLinkError(''); linkCreated.hidden = true;
    const values = linkFormValues();
    if (values.mode === 'codes' && !values.codes.length) return showLinkError('حداقل یک کد آگهی وارد کنید.');
    if (values.mode === 'codes' && values.codes.length > linkMaxCodes) return showLinkError(`حداکثر ${formatNumber(linkMaxCodes)} کد یکتا در هر لینک مجاز است.`);
    const invalidCodes = values.codes.filter(code => !/^[0-9]{1,32}$/.test(code));
    if (invalidCodes.length) return showLinkError(`کدهای نامعتبر: ${invalidCodes.slice(0,20).join('، ')}`);
    if (values.price_min !== null && values.price_max !== null && values.price_min > values.price_max) return showLinkError('بازهٔ قیمت نامعتبر است.');
    for (const [minKey, maxKey, label] of [['price_min', 'price_max', 'قیمت'], ['space_min', 'space_max', 'متراژ'], ['floor_min', 'floor_max', 'طبقه'], ['rooms_min', 'rooms_max', 'تعداد اتاق'], ['total_floors_min', 'total_floors_max', 'کل طبقات'], ['units_min', 'units_max', 'تعداد واحد در طبقه']]) {
      if (values[minKey] !== null && values[maxKey] !== null && values[minKey] > values[maxKey]) return showLinkError(`بازهٔ ${label} نامعتبر است.`);
    }
    const submitButton = linkPanel.querySelector('[data-link-submit]');
    const originalSubmitLabel = submitButton.textContent;
    linkForm.dataset.saving = '1'; linkForm.setAttribute('aria-busy', 'true'); submitButton.disabled = true;
    if (values.mode === 'codes') submitButton.textContent = 'در حال ذخیرهٔ لینک…';
    values.csrf_token = document.querySelector('input[name="csrf_token"]')?.value || '';
    if (editingShortId) values.version = editingVersion;
    try {
      const path = editingShortId ? `${linkApi}/${encodeURIComponent(editingShortId)}` : linkApi;
      const response = await fetch(path, {method: editingShortId ? 'PUT' : 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(values)});
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || 'ذخیرهٔ لینک انجام نشد.');
      // Render the saved link immediately; do not wait for region loading or
      // the worker's property/image enrichment to update the visible table.
      if (values.mode === 'codes') {
        window.__advisorSearchLinks = [data.link, ...(window.__advisorSearchLinks || []).filter((item) => item.short_id !== data.link.short_id)];
        renderLinks(window.__advisorSearchLinks);
      }
      linkCreated.innerHTML = `${editingShortId ? 'تغییرات لینک ذخیره شد' : 'لینک ساخته شد'}<a class="link-result-url" href="${escapeHtml(data.link.url || '#')}" target="_blank" rel="noopener">${escapeHtml(data.link.url || '')}</a><button type="button" class="button secondary small" data-copy-created>کپی لینک</button><span class="copy-feedback" data-copy-feedback aria-live="polite"></span>`; linkCreated.hidden = false;
      linkCreated.querySelector('[data-copy-created]')?.addEventListener('click', async (event) => { const button = event.currentTarget; const feedback = linkCreated.querySelector('[data-copy-feedback]'); try { await navigator.clipboard.writeText(data.link.url); button.textContent = '✅ کپی شد'; if (feedback) feedback.textContent = 'لینک در کلیپ‌بورد ذخیره شد'; window.setTimeout(() => { button.textContent = 'کپی لینک'; if (feedback) feedback.textContent = ''; }, 2200); } catch (_) { if (feedback) feedback.textContent = 'کپی خودکار در این مرورگر در دسترس نیست؛ لینک را از متن بالا بردارید.'; } });
      delete linkForm.dataset.dirty; builder.open = false;
      editingShortId = ''; editingVersion = 0; linkCodes = []; linkForm.reset(); linkPanel.querySelector('[data-link-codes]').value = ''; selectedAreaIds.clear(); manualAreaIds.clear(); selectedGroupIds.clear(); linkPanel.querySelector('[data-link-area-search]').value = ''; setLinkMode(values.mode); renderRegionGroups(); renderPriceHelpers();
      linkPanel.querySelector('[data-link-submit]').textContent = 'ساخت لینک قابل اشتراک';
      linkPanel.querySelector('[data-link-cancel-edit]').hidden = true;
      renderAreaPicker(); renderLinkSummary(); loadSearchLinks();
    } catch (error) { showLinkError(error.message); submitButton.textContent = originalSubmitLabel; } finally { delete linkForm.dataset.saving; linkForm.removeAttribute('aria-busy'); submitButton.disabled = false; }
  });
  if (detail.dataset.linkBuilder === 'standalone') {
    linkPanel.classList.add('active'); setLinkMainTab('create'); setLinkMode('codes'); loadSearchLinks(); return;
  }
  // Loaded on entry to the links section.

  const loadUsers = () => {
    const q = document.querySelector('[data-user-search]')?.value || '';
    fetchJson(`/api/tenants/${botId}/users?page=${state.usersPage}&page_size=25&q=${encodeURIComponent(q)}`).then((data) => {
      document.querySelector('[data-user-source]').textContent = `منبع: ${data.source} · ${formatNumber(data.total)} کاربر · صفحه ${data.page} از ${data.pages}`;
      document.querySelector('[data-users-page]').textContent = `صفحه ${data.page} از ${data.pages}`;
      document.querySelector('[data-users-prev]').disabled = data.page <= 1; document.querySelector('[data-users-next]').disabled = data.page >= data.pages;
      document.querySelector('[data-users-body]').innerHTML = data.users.map((user) => `<tr data-user-id="${escapeHtml(user.bale_user_id)}"><td data-label="نام نمایشی">${escapeHtml(user.display_name)}</td><td data-label="نام کاربری" dir="ltr">${escapeHtml(user.username)}</td><td data-label="user_id" dir="ltr">${escapeHtml(user.bale_user_id)}</td><td data-label="chat_id" dir="ltr">${escapeHtml(user.chat_id || 'ثبت نشده')}</td><td data-label="شماره">${escapeHtml(user.phone)}</td><td data-label="منبع شماره">${escapeHtml(user.phone_source)}</td><td data-label="تعداد تعامل">${formatNumber(user.interactions)}</td><td data-label="اولین تعامل">${escapeHtml(user.first_seen_at)}</td><td data-label="آخرین تعامل">${escapeHtml(user.last_seen_at)}</td></tr>`).join('') || '<tr><td colspan="9" class="empty-state">کاربری ثبت نشده است.</td></tr>';
      document.querySelectorAll('[data-user-id]').forEach((row) => row.addEventListener('click', () => fetchJson(`/api/tenants/${botId}/users/${encodeURIComponent(row.dataset.userId)}/timeline`).then((timeline) => { const box = document.querySelector('[data-user-timeline]'); box.hidden = false; box.innerHTML = `<b>خط زمانی ${escapeHtml(timeline.user.display_name)}</b><p>${formatNumber(timeline.events.length)} رویداد و ${formatNumber(timeline.button_clicks.length)} انتخاب دکمه ثبت شده است.</p>`; })));
    }).catch(() => { document.querySelector('[data-users-body]').innerHTML = '<tr><td colspan="9" class="empty-state">دریافت کاربران ناموفق بود.</td></tr>'; });
  };

  const loadButtons = () => {
    const q = document.querySelector('[data-button-search]')?.value || '', trade = document.querySelector('[data-trade-filter]')?.value || '';
    fetchJson(`/api/tenants/${botId}/button-stats?page=${state.buttonsPage}&page_size=25&q=${encodeURIComponent(q)}&trade_type=${encodeURIComponent(trade)}`).then((data) => {
      document.querySelector('[data-button-source]').textContent = data.coverage_start ? `شروع پوشش کلیک: ${data.coverage_start} · ${data.related_metrics_note}` : 'هنوز کلیک مستندی ثبت نشده است.';
      document.querySelector('[data-buttons-body]').innerHTML = data.button_stats.map((button) => `<tr data-button-id="${escapeHtml(button.button_id)}"><td data-label="شناسهٔ ثابت" dir="ltr">${escapeHtml(button.button_id)}</td><td data-label="عنوان دکمه">${escapeHtml(button.button_label)}</td><td data-label="انتخاب‌ها">${formatNumber(button.selections)}</td><td data-label="کاربران یکتا">${formatNumber(button.unique_users)}</td><td data-label="جستجوی تکمیل‌شده">${button.completed_searches ?? 'ثبت نشده'}</td><td data-label="بازدید مرتبط">${button.related_visits ?? 'ثبت نشده'}</td><td data-label="آخرین انتخاب">${escapeHtml(button.last_at || 'ثبت نشده')}</td></tr>`).join('') || '<tr><td colspan="7" class="empty-state">انتخاب دکمه‌ای ثبت نشده است.</td></tr>';
      document.querySelectorAll('[data-button-id]').forEach((row) => row.addEventListener('click', () => fetchJson(`/api/tenants/${botId}/button-stats/${encodeURIComponent(row.dataset.buttonId)}/users`).then((data) => { const box = document.querySelector('[data-button-users]'); box.hidden = false; box.innerHTML = `<b>کاربران ${escapeHtml(row.dataset.buttonId)}</b><p>${data.users.map((user) => `${escapeHtml(user.user_id)}: ${formatNumber(user.selections)} انتخاب`).join(' · ') || 'موردی ثبت نشده است'}</p>`; })));
    }).catch(() => { document.querySelector('[data-buttons-body]').innerHTML = '<tr><td colspan="7" class="empty-state">دریافت آمار ناموفق بود.</td></tr>'; });
  };

  const analyticsLabels = {
    advisor: {users_new:'کاربران جدید', users_active:'کاربران فعال', interactions:'تعداد تعامل‌ها', code_lookups:'استعلام کد', search_success:'جستجوی موفق', search_empty:'جستجوی بی‌نتیجه', area_selections:'انتخاب مناطق', property_type_selections:'انتخاب نوع ملک', visit_requests:'درخواست بازدید', source_errors:'خطاهای منبع', button_آپارتمان:'آپارتمان', button_مغازه:'مغازه', button_خانه_ویلایی:'خانه ویلایی'},
    sales: {unique_users:'کاربران یکتا', plan_selection:'انتخاب پلن', incomplete_orders:'سفارش نیمه‌تمام', pending_receipts:'رسید در انتظار', approved_purchases:'خرید تأییدشده', approved_amount:'مبلغ تأییدشده', renewals:'تمدیدها', buyer_launch:'راه‌اندازی بات خریدار'}
  };
  let currentBotType = 'advisor';
  const analyticsCard = (key, metric) => `<button type="button" class="analytics-card ${metric.available ? '' : 'is-missing'}" data-analytics-metric="${escapeHtml(key)}"><span>${escapeHtml(analyticsLabels[currentBotType][key] || key)}</span><strong>${formatValue(metric)}</strong><small>${escapeHtml(metric.note || 'برای دیدن فهرست کلیک کنید')}</small></button>`;
  const analyticsRange = () => `start=${encodeURIComponent(document.querySelector('[data-analytics-start]')?.value || '')}&end=${encodeURIComponent(document.querySelector('[data-analytics-end]')?.value || '')}`;
  const tableLabel = (key) => ({user_id:'شناسه کاربر', display_name:'نام نمایشی', username:'نام کاربری', interactions:'تعداد تعامل', last_at:'آخرین فعالیت', first_seen_at:'اولین ورود', last_seen_at:'آخرین ورود', selections:'انتخاب‌ها', unique_users:'کاربران یکتا', last_selected:'آخرین انتخاب', button_id:'شناسه دکمه'}[key] || key);

  const renderRelated = (data) => {
    const box = document.querySelector('[data-analytics-related]'); if (!box) return;
    const headings = data.rows?.length ? Object.keys(data.rows[0]) : ['نتیجه'];
    document.querySelector('[data-analytics-related-head]').innerHTML = headings.map((key) => `<th>${escapeHtml(key)}</th>`).join('');
    document.querySelector('[data-analytics-related-title]').textContent = `فهرست مرتبط · ${escapeHtml(data.metric)}`;
    document.querySelector('[data-analytics-related-note]').textContent = data.total ? `${formatNumber(data.total)} مورد · فقط برای همین بات` : 'داده‌ای برای این معیار ثبت نشده است.';
    document.querySelector('[data-analytics-related-body]').innerHTML = data.rows?.map((row) => `<tr>${headings.map((key) => `<td data-label="${escapeHtml(tableLabel(key))}">${typeof row[key] === 'object' && row[key] !== null ? escapeHtml(JSON.stringify(row[key])) : escapeHtml(row[key] ?? 'ثبت نشده')}</td>`).join('')}</tr>`).join('') || `<tr><td colspan="${headings.length}" class="empty-state">ثبت نشده است.</td></tr>`;
    document.querySelector('[data-analytics-related-page]').textContent = `صفحه ${data.page} از ${data.pages}`;
    document.querySelector('[data-analytics-related-prev]').disabled = data.page <= 1; document.querySelector('[data-analytics-related-next]').disabled = data.page >= data.pages;
    box.hidden = false; box.scrollIntoView({behavior: 'smooth', block: 'nearest'});
  };
  const loadRelated = (metric, buttonId = '') => {
    state.relatedMetric = metric; state.relatedButtonId = buttonId;
    const query = `${analyticsRange()}&metric=${encodeURIComponent(metric)}&button_id=${encodeURIComponent(buttonId)}&page=${state.relatedPage}&page_size=25`;
    fetchJson(`/api/tenants/${botId}/analytics/related?${query}`).then(renderRelated).catch(() => { const note = document.querySelector('[data-analytics-related-note]'); if (note) note.textContent = 'دریافت فهرست مرتبط ناموفق بود.'; });
  };
  const renderAnalytics = (data) => {
    currentBotType = data.bot.bot_type;
    document.querySelector('[data-analytics-scope]').textContent = data.bot.scope;
    document.querySelector('[data-analytics-meta]').innerHTML = `نوع اجرا: <b>${escapeHtml(data.bot.execution_label)}</b> · سلامت بیرونی: <b>${escapeHtml(data.bot.external_health)}</b> · منبع: <b>${escapeHtml(data.bot.source_id)}</b> · نسخه: <b dir="ltr">${escapeHtml(data.bot.source_version)}</b> · شروع پوشش: <b>${escapeHtml(data.bot.coverage_start || 'ثبت نشده')}</b> · آخرین همگام‌سازی: <b>${escapeHtml(data.bot.last_sync_at || 'ثبت نشده')}</b>`;
    const cards = document.querySelector('[data-analytics-cards]');
    cards.innerHTML = Object.entries(data.metrics).filter(([key]) => !key.startsWith('button_')).map(([key, metric]) => analyticsCard(key, metric)).join('');
    cards.querySelectorAll('[data-analytics-metric]').forEach((card) => card.addEventListener('click', () => { state.relatedPage = 1; loadRelated(card.dataset.analyticsMetric); }));
    const buttonPanel = document.querySelector('[data-analytics-buttons]');
    if (data.bot.bot_type === 'advisor' && (data.button_stats?.length || data.button_stats_total)) {
      buttonPanel.hidden = false;
      document.querySelector('[data-analytics-buttons-body]').innerHTML = data.button_stats.map((button) => `<tr data-analytics-button-id="${escapeHtml(button.button_id)}"><td data-label="دسته/شناسهٔ ثابت">${escapeHtml(button.category || button.button_id)}</td><td data-label="عنوان">${escapeHtml(button.button_label || 'ثبت نشده')}</td><td data-label="انتخاب">${formatNumber(button.selections)}</td><td data-label="کاربر یکتا">${formatNumber(button.unique_users)}</td><td data-label="آخرین انتخاب">${escapeHtml(button.last_at || 'ثبت نشده')}</td></tr>`).join('');
      document.querySelector('[data-analytics-buttons-page]').textContent = `صفحه ${data.button_stats_page} از ${data.button_stats_pages} · ${formatNumber(data.button_stats_total)} دکمه`;
      document.querySelector('[data-analytics-buttons-prev]').disabled = data.button_stats_page <= 1;
      document.querySelector('[data-analytics-buttons-next]').disabled = data.button_stats_page >= data.button_stats_pages;
      document.querySelectorAll('[data-analytics-button-id]').forEach((row) => row.addEventListener('click', () => { state.relatedPage = 1; loadRelated('button', row.dataset.analyticsButtonId); }));
    } else buttonPanel.hidden = true;
  };
  const loadAnalytics = () => fetchJson(`/api/tenants/${botId}/analytics?${analyticsRange()}&page=${state.analyticsButtonsPage}&page_size=25`).then(renderAnalytics).catch(() => { document.querySelector('[data-analytics-cards]').innerHTML = '<div class="empty-state">دریافت آنالیز ناموفق بود.</div>'; });

  const filterBackdrop = document.querySelector('[data-filter-backdrop]');
  const closeMobileFilters = () => { document.querySelectorAll('[data-filter-sheet].is-open').forEach((sheet) => sheet.classList.remove('is-open')); filterBackdrop?.setAttribute('hidden', ''); document.body.classList.remove('mobile-filter-open'); };
  const openMobileFilters = (key) => { const sheet = document.querySelector(`[data-filter-sheet="${key}"]`); if (!sheet) return; document.querySelectorAll('[data-filter-sheet]').forEach((item) => item.classList.toggle('is-open', item === sheet)); filterBackdrop?.removeAttribute('hidden'); document.body.classList.add('mobile-filter-open'); };
  const injectFilterTriggers = () => document.querySelectorAll('.bot-detail-page .tab-panel .toolbar, .analytics-toolbar').forEach((toolbar) => {
    if (toolbar.dataset.filterSheet) return;
    const key = toolbar.closest('[data-panel]')?.dataset.panel || (toolbar.classList.contains('analytics-toolbar') ? 'analytics' : 'filter');
    toolbar.dataset.filterSheet = key; toolbar.classList.add('mobile-filter-sheet');
    const trigger = document.createElement('button'); trigger.type = 'button'; trigger.className = 'mobile-filter-trigger'; trigger.dataset.filterTrigger = key; trigger.textContent = 'فیلتر و جستجو';
    toolbar.parentElement.insertBefore(trigger, toolbar);
  });
  injectFilterTriggers();
  document.querySelectorAll('[data-filter-trigger]').forEach((button) => button.addEventListener('click', () => openMobileFilters(button.dataset.filterTrigger)));
  filterBackdrop?.addEventListener('click', closeMobileFilters);
  document.querySelectorAll('.bot-detail-page .table-wrap').forEach((table) => table.classList.add('responsive-table'));

  const sectionIds = {status:'bot-status', analytics:'analytics', contact:'bot-contact', runtime:'bot-runtime', cache:'cache', activity:'bot-activity', logs:'bot-logs'};
  const tabPanelIds = {users:'users', buttons:'buttons', links:'links'};
  const mainSections = () => [...(detail.querySelector('.bot-main-sections')?.children || [])]
    .filter((node) => node.matches?.('.detail-section, .detail-tabs'));
  const showMainSection = (activeNode) => mainSections().forEach((node) => {
    node.hidden = node !== activeNode;
  });
  const setLocalActive = (key) => document.querySelectorAll('.bot-quick-nav a').forEach((item) => {
    const active = item.dataset.tabLink === key || item.dataset.sectionLink === key || item.getAttribute('href') === `#${key}`;
    item.classList.toggle('is-active', active);
    if (active) item.setAttribute('aria-current', 'location'); else item.removeAttribute('aria-current');
  });
  let handledLocation = window.location.href;
  const updateUrl = (key, replace = false) => {
    const url = new URL(window.location.href); url.hash = key;
    if (url.href !== window.location.href) (replace ? window.history.replaceState : window.history.pushState).call(window.history, {}, '', url.href);
    handledLocation = window.location.href;
  };
  const scrollToNode = (node) => node?.scrollIntoView({behavior:matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth', block:'start'});
  const activateTab = (key, shouldScroll = true) => {
    const tab = detail.querySelector(`[data-tab="${key}"]`);
    const panel = detail.querySelector(`[data-panel="${key}"]`);
    if (!tab || !panel) return;
    const dataSection = detail.querySelector('#bot-data');
    if (dataSection) showMainSection(dataSection);
    detail.querySelectorAll('[data-tab]').forEach((item) => item.classList.toggle('active', item === tab));
    detail.querySelectorAll('[data-panel]').forEach((item) => item.classList.toggle('active', item === panel));
    detail.querySelectorAll('details.detail-section').forEach((item) => { item.open = false; });
    setLocalActive(key);
    const heading = detail.querySelector('[data-section-title]');
    if (heading) heading.textContent = {users:'کاربران و تعامل‌ها', buttons:'آمار دکمه‌ها', links:'لینک‌های جستجو'}[key];
    if (key === 'users') loadUsers();
    if (key === 'links') loadSearchLinks();
    if (key === 'buttons') { state.buttonsPage = 1; loadButtons(); }
    if (shouldScroll) scrollToNode(document.querySelector('#bot-data'));
  };
  const activateSection = (key, shouldScroll = true) => {
    let node = document.getElementById(sectionIds[key] || key);
    if (!node) { key = 'status'; node = document.getElementById(sectionIds.status); }
    if (!node) return;
    showMainSection(node);
    const defaultTab = detail.querySelector('[data-tab="users"]');
    const defaultPanel = detail.querySelector('[data-panel="users"]');
    if (defaultTab && defaultPanel) {
      detail.querySelectorAll('[data-tab]').forEach((item) => item.classList.toggle('active', item === defaultTab));
      detail.querySelectorAll('[data-panel]').forEach((item) => item.classList.toggle('active', item === defaultPanel));
    }
    detail.querySelectorAll('details.detail-section').forEach((item) => { item.open = item === node; });
    setLocalActive(key);
    if (shouldScroll) scrollToNode(node);
    if (key === 'analytics') loadAnalytics();
  };
  const activateHash = (hash, shouldScroll = false) => {
    const key = String(hash || '').replace(/^#/, '') || 'status';
    if (Object.hasOwn(tabPanelIds, key)) activateTab(key, shouldScroll);
    else if (Object.hasOwn(sectionIds, key)) activateSection(key, shouldScroll);
    else if (Object.values(sectionIds).includes(key)) activateSection(Object.keys(sectionIds).find(name => sectionIds[name] === key), shouldScroll);
    else activateSection('status', shouldScroll);
  };
  detail.addEventListener('click', (event) => {
    const tab = event.target.closest('[data-tab]');
    if (tab && detail.contains(tab)) { event.preventDefault(); activateTab(tab.dataset.tab); updateUrl(tab.dataset.tab); return; }
    const link = event.target.closest('[data-section-link], [data-tab-link], [data-analytics-tab], .bot-action-menu a[href^="#"]');
    if (!link || !detail.contains(link)) return;
    const key = link.dataset.tabLink || link.dataset.sectionLink || (link.getAttribute('href') || '').slice(1);
    if (!key) return;
    event.preventDefault(); activateHash(key, true); updateUrl(key);
    document.querySelector('.bot-action-menu')?.removeAttribute('open');
  });
  const restoreSection = () => {
    if (handledLocation === window.location.href) return;
    handledLocation = window.location.href;
    activateHash(window.location.hash, true);
  };
  window.addEventListener('popstate', restoreSection);
  window.addEventListener('hashchange', restoreSection);
  document.querySelector('[data-close-analytics-related]')?.addEventListener('click', () => { document.querySelector('[data-analytics-related]').hidden = true; });
  document.querySelector('[data-load-users]')?.addEventListener('click', () => { state.usersPage = 1; loadUsers(); closeMobileFilters(); });
  document.querySelector('[data-users-prev]')?.addEventListener('click', () => { state.usersPage = Math.max(1, state.usersPage - 1); loadUsers(); });
  document.querySelector('[data-users-next]')?.addEventListener('click', () => { state.usersPage += 1; loadUsers(); });
  document.querySelector('[data-load-buttons]')?.addEventListener('click', () => { state.buttonsPage = 1; loadButtons(); closeMobileFilters(); });
  document.querySelector('[data-load-analytics]')?.addEventListener('click', () => { state.analyticsButtonsPage = 1; loadAnalytics(); closeMobileFilters(); });
  document.querySelector('[data-analytics-buttons-prev]')?.addEventListener('click', () => { state.analyticsButtonsPage = Math.max(1, state.analyticsButtonsPage - 1); loadAnalytics(); });
  document.querySelector('[data-analytics-buttons-next]')?.addEventListener('click', () => { state.analyticsButtonsPage += 1; loadAnalytics(); });
  document.querySelector('[data-reset-analytics]')?.addEventListener('click', () => { document.querySelector('[data-analytics-start]').value = ''; document.querySelector('[data-analytics-end]').value = ''; state.analyticsButtonsPage = 1; loadAnalytics(); closeMobileFilters(); });
  document.querySelector('[data-analytics-related-prev]')?.addEventListener('click', () => { state.relatedPage = Math.max(1, state.relatedPage - 1); loadRelated(state.relatedMetric, state.relatedButtonId); });
  document.querySelector('[data-analytics-related-next]')?.addEventListener('click', () => { state.relatedPage += 1; loadRelated(state.relatedMetric, state.relatedButtonId); });
  document.querySelectorAll('form[action*="/runtime/stop"], form[action*="/runtime/restart"]').forEach((form) => form.addEventListener('submit', (event) => { if (!window.confirm(form.action.includes('/stop') ? 'اجرای این بات متوقف شود؟' : 'بات ری‌استارت شود؟')) event.preventDefault(); }));
  document.querySelectorAll('form[data-disable-on-submit]').forEach((form) => form.addEventListener('submit', () => {
    form.setAttribute('aria-busy', 'true');
    form.querySelectorAll('button[type="submit"]').forEach((button) => { button.disabled = true; });
  }));
  const logSection = document.querySelector('[data-log-bot-id]');
  if (logSection) {
    let logPage = 1, logPages = 1;
    const logValue = (selector) => logSection.querySelector(selector)?.value?.trim() || '';
    const loadLogs = () => {
      const params = new URLSearchParams({page: String(logPage), page_size: '50'});
      [['level','[data-log-level]'], ['category','[data-log-category]'], ['q','[data-log-query]'], ['start','[data-log-start]'], ['end','[data-log-end]']].forEach(([key, selector]) => { const value = logValue(selector); if (value) params.set(key, value); });
      logSection.querySelector('[data-logs-body]').innerHTML = '<tr><td colspan="7" class="empty-state">در حال دریافت...</td></tr>';
      fetchJson(`/api/admin/bots/${encodeURIComponent(logSection.dataset.logBotId)}/logs?${params}`).then((data) => {
        logPages = Math.max(1, Math.ceil((data.total || 0) / (data.page_size || 50)));
        logSection.querySelector('[data-log-meta]').textContent = `${formatNumber(data.total || 0)} رویداد فنی · جدیدترین ابتدا`;
        logSection.querySelector('[data-logs-page]').textContent = `صفحه ${data.page} از ${logPages}`;
        logSection.querySelector('[data-logs-prev]').disabled = data.page <= 1; logSection.querySelector('[data-logs-next]').disabled = data.page >= logPages;
        logSection.querySelector('[data-logs-body]').innerHTML = (data.logs || []).map((row) => `<tr><td data-label="زمان" dir="ltr">${escapeHtml(row.timestamp)}</td><td data-label="سطح">${escapeHtml(row.level)}</td><td data-label="دسته">${escapeHtml(row.category)}</td><td data-label="بات" dir="ltr">${escapeHtml(row.bot_id)}</td><td data-label="پیام">${escapeHtml(row.message)}</td><td data-label="جزئیات فنی"><code>${escapeHtml(row.technical_detail || '—')}</code></td><td data-label="شناسه درخواست" dir="ltr">${escapeHtml(row.correlation_id || '—')}</td></tr>`).join('') || '<tr><td colspan="7" class="empty-state">لاگی با این فیلتر پیدا نشد.</td></tr>';
      }).catch(() => { logSection.querySelector('[data-log-meta]').textContent = 'دریافت لاگ‌ها ناموفق بود.'; logSection.querySelector('[data-logs-body]').innerHTML = '<tr><td colspan="7" class="empty-state">خطا در دریافت لاگ‌ها.</td></tr>'; });
    };
    logSection.querySelector('[data-load-logs]')?.addEventListener('click', () => { logPage = 1; loadLogs(); closeMobileFilters(); });
    logSection.querySelector('[data-refresh-logs]')?.addEventListener('click', loadLogs);
    logSection.querySelector('[data-logs-prev]')?.addEventListener('click', () => { logPage = Math.max(1, logPage - 1); loadLogs(); });
    logSection.querySelector('[data-logs-next]')?.addEventListener('click', () => { if (logPage < logPages) { logPage += 1; loadLogs(); } });
    loadLogs();
  }
  const initialHash = window.location.hash || '#bot-status';
  activateHash(initialHash, false);
  if (!window.location.hash) updateUrl('bot-status', true);
})();
