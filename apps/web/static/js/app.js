/* =========================================================
   مشاور ۲۴ — app.js
   منطق اختصاصی صفحات پنل:
   پنل مالک، جزئیات بات، لینک‌ساز، کاربران، آمار دکمه‌ها،
   آنالیتیکس، لاگ‌ها و ناوبری محلی جزئیات بات.

   وابستگی خارجی ندارد.
   interface.js تعاملات عمومی مثل سایدبار، toast، آیکن‌ها،
   جدول واکنش‌گرا و فرم‌های API را مدیریت می‌کند.
   ========================================================= */

(() => {
  'use strict';

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const fa = new Intl.NumberFormat('fa-IR');
  const NA = 'ناموجود';

  const escapeHtml = value => String(value ?? '').replace(/[&<>'"]/g, char => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    "'": '&#39;',
    '"': '&quot;'
  }[char]));

  const hasValue = value => value !== null && value !== undefined && value !== '';

  const displayValue = value => hasValue(value) ? escapeHtml(value) : NA;

  const formatNumber = value => {
    if (!hasValue(value)) return NA;
    const number = Number(value);
    return Number.isFinite(number) ? fa.format(number) : escapeHtml(value);
  };

  const formatMetricNumber = value => {
    if (!hasValue(value)) return NA;
    const number = Number(value);
    return Number.isFinite(number) ? fa.format(number) : escapeHtml(value);
  };

  const normalizeDigits = value => String(value ?? '')
    .replace(/[۰-۹]/g, char => String('۰۱۲۳۴۵۶۷۸۹'.indexOf(char)))
    .replace(/[٠-٩]/g, char => String('٠١٢٣٤٥٦٧٨٩'.indexOf(char)));

  const parseNumericInput = value => {
    const digits = normalizeDigits(value).replace(/[^0-9]/g, '');
    return digits ? Number(digits) : null;
  };

  const formatMoney = value => {
    if (!hasValue(value) || Number.isNaN(Number(value))) return '';
    return fa.format(Number(value));
  };

  window.Advisor24NumberFormat = Object.freeze({
    formatMoney,
    parseNumericInput
  });

  const persianUnits = ['', 'یک', 'دو', 'سه', 'چهار', 'پنج', 'شش', 'هفت', 'هشت', 'نه', 'ده', 'یازده', 'دوازده', 'سیزده', 'چهارده', 'پانزده', 'شانزده', 'هفده', 'هجده', 'نوزده'];
  const persianTens = ['', '', 'بیست', 'سی', 'چهل', 'پنجاه', 'شصت', 'هفتاد', 'هشتاد', 'نود'];
  const persianHundreds = ['', 'صد', 'دویست', 'سیصد', 'چهارصد', 'پانصد', 'ششصد', 'هفتصد', 'هشتصد', 'نهصد'];
  const persianScales = ['', 'هزار', 'میلیون', 'میلیارد', 'تریلیون', 'کوادریلیون'];

  const threeDigitWords = value => {
    const parts = [];
    const number = Number(value);
    const hundreds = Math.floor(number / 100);
    const rest = number % 100;

    if (hundreds) parts.push(persianHundreds[hundreds]);

    if (rest) {
      parts.push(rest < 20
        ? persianUnits[rest]
        : [persianTens[Math.floor(rest / 10)], persianUnits[rest % 10]].filter(Boolean).join(' و '));
    }

    return parts.join(' و ');
  };

  const numberToPersianWords = value => {
    const number = parseNumericInput(value);
    if (number === null) return '';
    if (number === 0) return 'صفر تومان';

    const parts = [];
    let remaining = number;
    let scale = 0;

    while (remaining > 0) {
      const group = remaining % 1000;

      if (group) {
        parts.unshift(`${threeDigitWords(group)}${persianScales[scale] ? ` ${persianScales[scale]}` : ''}`);
      }

      remaining = Math.floor(remaining / 1000);
      scale += 1;
    }

    return `${parts.join(' و ')} تومان`;
  };

  const normalizeSearch = value => String(value ?? '')
    .trim()
    .toLocaleLowerCase('fa-IR')
    .replace(/ي/g, 'ی')
    .replace(/ك/g, 'ک');

  const fetchJson = path => fetch(path, {
    credentials: 'same-origin'
  }).then(response => {
    if (!response.ok) throw new Error('request failed');
    return response.json();
  });

  const csrfToken = () => $('input[name="csrf_token"]')?.value || window.CSRF_TOKEN || '';

  const reduceMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

  const safeScroll = node => {
    if (!node) return;
    node.scrollIntoView({
      behavior: reduceMotion() ? 'auto' : 'smooth',
      block: 'start'
    });
  };

  const formatValue = metric => {
    if (!metric || !metric.available || !hasValue(metric.value)) {
      return '<span class="analytics-missing">ناموجود</span>';
    }

    if (typeof metric.value === 'object') {
      return Object.entries(metric.value)
        .map(([key, value]) => `<small>${escapeHtml(key)}: ${formatMetricNumber(value)}</small>`)
        .join(' ');
    }

    return formatMetricNumber(metric.value);
  };

  const tableLabel = key => ({
    user_id: 'شناسه کاربر',
    display_name: 'نام نمایشی',
    username: 'نام کاربری',
    interactions: 'تعداد تعامل',
    last_at: 'آخرین فعالیت',
    first_seen_at: 'اولین ورود',
    last_seen_at: 'آخرین ورود',
    selections: 'انتخاب‌ها',
    unique_users: 'کاربران یکتا',
    last_selected: 'آخرین انتخاب',
    button_id: 'شناسه دکمه'
  }[key] || key);

  /* ---------------------------------------------------------
     پنل مالک
     --------------------------------------------------------- */

  if (window.OWNER_PANEL) {
    fetchJson('/api/tenants').then(data => {
      const root = $('#owner-summary');
      if (!root) return;

      if (!data.tenants?.length) {
        root.innerHTML = '<div class="loading-card">هنوز باتی به این حساب اختصاص داده نشده است.</div>';
        return;
      }

      root.innerHTML = data.tenants.map(tenant => `
        <article class="owner-card">
          <h3>${escapeHtml(tenant.display_name || NA)}</h3>
          <p>${escapeHtml(tenant.bot_id || NA)} · ${escapeHtml(tenant.bot_type === 'advisor' ? 'مشاور' : tenant.bot_type === 'sales' ? 'فروش' : NA)} · وضعیت: ${escapeHtml(tenant.status || NA)}</p>
          <div class="owner-metrics" data-summary="${escapeHtml(tenant.bot_id || '')}">در حال دریافت آمار واقعی...</div>
          ${tenant.bot_type === 'advisor' ? `
            <form method="post" action="/api/tenants/${encodeURIComponent(tenant.bot_id)}/contact" class="owner-contact-form">
              <input type="hidden" name="csrf_token" value="${escapeHtml(csrfToken())}">
              <label>نام نمایشی مشاور<input name="advisor_name" required maxlength="200" value="${escapeHtml(tenant.contact_name || '')}"></label>
              <label>شماره تماس<input name="advisor_phone" required inputmode="tel" value="${escapeHtml(tenant.contact_phone || '')}"></label>
              <button class="button secondary" type="submit">ذخیره اطلاعات تماس</button>
              <small>${escapeHtml(tenant.contact_apply_label || '')}</small>
            </form>
          ` : ''}
        </article>
      `).join('');

      data.tenants.forEach(tenant => {
        fetchJson(`/api/tenants/${encodeURIComponent(tenant.bot_id)}/summary`).then(summary => {
          const node = $(`[data-summary="${CSS.escape(tenant.bot_id)}"]`);
          if (node) {
            node.textContent = `کاربران ${formatNumber(summary.users)} · لیدها ${formatNumber(summary.leads)} · رویدادها ${formatNumber(summary.events)}`;
          }
        }).catch(() => {});
      });
    }).catch(() => {
      const root = $('#owner-summary');
      if (root) root.innerHTML = '<div class="loading-card">دریافت اطلاعات ناموفق بود.</div>';
    });
  }

  /* ---------------------------------------------------------
     خروج اگر صفحهٔ جزئیات بات نیست
     --------------------------------------------------------- */

  const detail = $('[data-bot-id]');
  if (!detail) return;

  const botId = encodeURIComponent(detail.dataset.botId || '');
  const apiBase = detail.dataset.linkBuilder === 'standalone' ? '/api/panel/bots' : '/api/admin/bots';
  const linkApi = `${apiBase}/${botId}/search-links`;

  const state = {
    usersPage: 1,
    buttonsPage: 1,
    analyticsButtonsPage: 1,
    relatedPage: 1,
    relatedMetric: '',
    relatedButtonId: ''
  };

  /* ---------------------------------------------------------
     افزودن تب کش در قالب‌های قدیمی
     --------------------------------------------------------- */

  const cachePanel = $('#cache');
  const tabList = $('.tab-list', detail);

  if (cachePanel && tabList && !tabList.querySelector('[data-cache-tab]')) {
    const cacheTab = document.createElement('a');
    cacheTab.className = 'tab-button';
    cacheTab.href = '#cache';
    cacheTab.dataset.cacheTab = '1';
    cacheTab.dataset.sectionLink = 'cache';
    cacheTab.textContent = 'کش';
    cacheTab.addEventListener('click', event => {
      event.preventDefault();
      activateHash('cache', true);
      updateUrl('cache');
    });
    tabList.append(cacheTab);
  }

  /* ---------------------------------------------------------
     لینک‌ساز
     --------------------------------------------------------- */

  const ensureLinksTab = () => {
    if (!tabList || tabList.querySelector('[data-tab="links"]')) return;

    const linkTab = document.createElement('button');
    linkTab.type = 'button';
    linkTab.className = 'tab-button';
    linkTab.dataset.tab = 'links';
    linkTab.textContent = 'لینک‌ساز';

    const analyticsTab = tabList.querySelector('[data-analytics-tab]');
    tabList.insertBefore(linkTab, analyticsTab || null);
  };

  ensureLinksTab();

  const linkPanel = document.createElement('div');
  linkPanel.className = 'tab-panel link-builder-v2';
  linkPanel.dataset.panel = 'links';
  linkPanel.innerHTML = `
    <div class="panel-heading">
      <div>
        <span class="eyebrow">فیلترهای ذخیره‌شده برای اشتراک</span>
        <h3>لینک‌های این بات</h3>
      </div>
      <span class="status-pill neutral">لینک اختصاصی بات</span>
    </div>
    <p class="muted-text">لینک‌های اختصاصی این بات را بسازید و با مشتری به اشتراک بگذارید.</p>

    <div class="link-main-tabs tab-list" role="tablist" aria-label="مدیریت لینک‌ها">
      <button type="button" class="tab-button active" data-link-main-tab="create" aria-selected="true">ساخت لینک جدید</button>
      <button type="button" class="tab-button" data-link-main-tab="mine" aria-selected="false">لینک‌های من</button>
    </div>

    <section class="link-create">
      <h3>ساخت لینک اختصاصی</h3>

      <div class="link-mode-tabs" role="tablist" aria-label="نوع لینک">
        <button type="button" class="tab-button active" data-link-mode="filters" aria-selected="true">لینک با فیلتر</button>
        <button type="button" class="tab-button" data-link-mode="codes" aria-selected="false">مجموعه آگهی‌ها با کد</button>
      </div>

      <form class="form-grid link-builder-form" data-link-form>
        <label>عنوان داخلی لینک
          <input data-link-title maxlength="200" required placeholder="مثلاً خرید آپارتمان ولیعصر جنوبی">
        </label>

        <label class="link-codes-field" data-link-codes-section hidden>کدهای آگهی
          <textarea data-link-codes rows="5" dir="ltr" placeholder="58629, 58630&#10;58631 58632"></textarea>
          <small class="table-subtext">کدها را با فاصله، ویرگول فارسی/انگلیسی یا خط جدید وارد کن. تکراری‌ها یکی می‌شوند.</small>
          <div class="link-code-preview" data-link-code-preview><span class="muted-text">هنوز کدی وارد نشده است.</span></div>
        </label>

        <label>نوع معامله
          <div class="link-input-with-clear">
            <select data-link-trade><option value="">همهٔ انواع معامله</option></select>
            <button type="button" class="button ghost small" data-link-clear="trade">پاک‌کردن</button>
          </div>
        </label>

        <label>نوع ملک
          <div class="link-input-with-clear">
            <select data-link-ptype><option value="">همهٔ انواع ملک</option></select>
            <button type="button" class="button ghost small" data-link-clear="ptype">پاک‌کردن</button>
          </div>
        </label>

        <label class="link-area-field">مناطق واقعی منبع
          <div class="link-region-groups" data-link-region-groups>
            <small class="table-subtext">گروه‌های ذخیره‌شده</small>
            <div class="link-group-options" data-link-group-options><span class="muted-text">در حال دریافت گروه‌ها...</span></div>
          </div>
          <div class="link-area-search">
            <input data-link-area-search type="search" placeholder="جستجوی نام منطقه..." autocomplete="off">
            <button type="button" class="button ghost small" data-link-clear="area_search">پاک‌کردن جستجو</button>
          </div>
          <div class="link-area-picker" data-link-area-picker aria-live="polite"><span class="muted-text">در حال دریافت مناطق واقعی منبع...</span></div>
          <div class="link-area-chips" data-link-area-chips></div>
          <button type="button" class="button ghost small" data-link-clear="areas">پاک‌کردن همهٔ مناطق</button>
          <small class="table-subtext" data-link-area-status></small>
        </label>

        <label>حداقل قیمت (تومان)
          <div class="link-input-with-clear">
            <input data-link-price-min inputmode="numeric" type="text" dir="ltr" placeholder="مثلاً ۳٬۰۰۰٬۰۰۰">
            <button type="button" class="button ghost small" data-link-clear="price_min">پاک‌کردن</button>
          </div>
          <small class="price-words" data-price-words="min">مبلغ وارد نشده</small>
        </label>

        <label>حداکثر قیمت (تومان)
          <div class="link-input-with-clear">
            <input data-link-price-max inputmode="numeric" type="text" dir="ltr" placeholder="مثلاً ۲۰٬۰۰۰٬۰۰۰">
            <button type="button" class="button ghost small" data-link-clear="price_max">پاک‌کردن</button>
          </div>
          <small class="price-words" data-price-words="max">مبلغ وارد نشده</small>
        </label>

        ${[
          ['space-min', 'حداقل متراژ'],
          ['space-max', 'حداکثر متراژ'],
          ['floor-min', 'حداقل طبقه'],
          ['floor-max', 'حداکثر طبقه'],
          ['rooms-min', 'حداقل تعداد اتاق'],
          ['rooms-max', 'حداکثر تعداد اتاق'],
          ['total-floors-min', 'حداقل کل طبقات'],
          ['total-floors-max', 'حداکثر کل طبقات'],
          ['units-min', 'حداقل واحد در طبقه'],
          ['units-max', 'حداکثر واحد در طبقه']
        ].map(([key, label]) => `
          <label>${label}
            <div class="link-input-with-clear">
              <input data-link-${key} inputmode="numeric" type="number" min="1">
              <button type="button" class="button ghost small" data-link-clear="${key.replaceAll('-', '_')}">پاک‌کردن</button>
            </div>
          </label>
        `).join('')}

        <label>نوع ساخت
          <select data-link-construct multiple size="3">
            <option value="complex">مجتمع</option>
            <option value="personal">شخصی‌ساز</option>
            <option value="tower">برج</option>
          </select>
          <button type="button" class="button ghost small" data-link-clear="construct_types">پاک‌کردن</button>
          <small class="table-subtext">انتخاب چند مورد مجاز است.</small>
        </label>

        <label>نوع سند
          <select data-link-deed multiple size="1">
            <option value="sixdong">شش‌دانگ</option>
          </select>
          <button type="button" class="button ghost small" data-link-clear="deed_types">پاک‌کردن</button>
        </label>

        <fieldset class="link-feature-fieldset" data-link-filter-only>
          <legend>امکانات و ویژگی‌ها</legend>
          <div class="link-feature-grid">
            <label class="check-option"><input type="checkbox" data-link-feature="elevator"> آسانسور</label>
            <label class="check-option"><input type="checkbox" data-link-feature="parking"> پارکینگ</label>
            <label class="check-option"><input type="checkbox" data-link-feature="warehouse"> انباری</label>
            <label class="check-option"><input type="checkbox" data-link-feature="installation"> نصبیات</label>
            <label class="check-option"><input type="checkbox" data-link-feature="luxury"> لوکس</label>
            <label class="check-option"><input type="checkbox" data-link-feature="ocasion"> معاوضه</label>
            <label class="check-option"><input type="checkbox" data-link-feature="urgent"> فوری</label>
          </div>
          <small class="table-subtext">فقط گزینه‌های فعال ارسال می‌شوند؛ گزینهٔ خاموش محدودیت منفی ایجاد نمی‌کند.</small>
        </fieldset>

        <label>انقضای اختیاری
          <div class="link-input-with-clear">
            <input data-link-expires type="datetime-local">
            <button type="button" class="button ghost small" data-link-clear="expires">پاک‌کردن</button>
          </div>
        </label>

        <div class="link-filter-summary" data-link-summary>خلاصهٔ فیلتر پس از انتخاب نمایش داده می‌شود.</div>
        <button class="button primary" type="submit" data-link-submit>ساخت لینک قابل اشتراک</button>
        <button class="button ghost" type="button" data-link-cancel-edit hidden>انصراف از ویرایش</button>
      </form>
    </section>

    <div class="notice error" data-link-error role="alert" hidden></div>
    <div class="notice ok" data-link-created role="status" hidden></div>

    <div class="panel-heading link-list-heading" hidden>
      <h3>لینک‌های این بات</h3>
      <span class="muted-text">وضعیت آماده‌سازی و آمار ورود مشتری‌ها از لینک را ببینید.</span>
    </div>

    <div class="link-results" data-links-body hidden>
      <div class="empty-state">در حال دریافت لینک‌ها…</div>
    </div>
  `;

  (detail.querySelector('.detail-tabs') || detail.querySelector('.bot-main-sections') || detail).appendChild(linkPanel);

  const linkForm = $('[data-link-form]', linkPanel);
  const linkBuilder = $('.link-create', linkPanel);
  const linkListHeading = $('.link-list-heading', linkPanel);
  const linkResults = $('[data-links-body]', linkPanel);
  const linkError = $('[data-link-error]', linkPanel);
  const linkCreated = $('[data-link-created]', linkPanel);
  const linkSummary = $('[data-link-summary]', linkPanel);

  const linkOptions = {
    trades: [],
    property_types: [],
    areas: [],
    region_groups: []
  };

  const linkLabels = {
    trade: 'نوع معامله',
    ptype: 'نوع ملک',
    area_ids: 'مناطق',
    area_group_ids: 'گروه‌های مناطق',
    price_min: 'حداقل قیمت',
    price_max: 'حداکثر قیمت',
    space_min: 'حداقل متراژ',
    space_max: 'حداکثر متراژ'
  };

  const featureLabels = {
    elevator: 'آسانسور',
    parking: 'پارکینگ',
    warehouse: 'انباری',
    installation: 'نصبیات',
    luxury: 'لوکس',
    ocasion: 'معاوضه',
    urgent: 'فوری'
  };

  let linkMaxCodes = 5000;
  let editingShortId = '';
  let editingVersion = 0;
  let linkMainTab = 'create';
  let linkMode = 'filters';
  let linkCodes = [];
  let linkDisplayLimit = 8;
  let selectedAreaIds = new Set();
  let selectedGroupIds = new Set();
  let manualAreaIds = new Set();
  let linkPollTimer = null;
  let linkLoadInFlight = false;

  const showLinkError = message => {
    linkError.textContent = message || '';
    linkError.hidden = !message;
  };

  const areaById = id => (linkOptions.areas || []).find(item => String(item.value) === String(id));
  const groupById = id => (linkOptions.region_groups || []).find(item => String(item.id) === String(id));

  const setLinkMainTab = tab => {
    linkMainTab = tab === 'mine' ? 'mine' : 'create';

    $$('[data-link-main-tab]', linkPanel).forEach(button => {
      const active = button.dataset.linkMainTab === linkMainTab;
      button.classList.toggle('active', active);
      button.setAttribute('aria-selected', String(active));
    });

    linkBuilder.hidden = linkMainTab !== 'create';
    linkListHeading.hidden = linkMainTab !== 'mine';
    linkResults.hidden = linkMainTab !== 'mine';

    if (linkMainTab === 'mine') loadSearchLinks(true);
  };

  const parseLinkCodes = value => {
    const seen = new Set();
    return normalizeDigits(value)
      .split(/[\s,،]+/)
      .map(item => item.trim())
      .filter(item => item && !seen.has(item) && (seen.add(item), true));
  };

  const renderCodePreview = (syncInput = false) => {
    const preview = $('[data-link-code-preview]', linkPanel);
    if (!preview) return;

    preview.innerHTML = linkCodes.length
      ? `
        <div class="link-code-count">${formatNumber(linkCodes.length)} کد یکتا${linkCodes.length > 100 ? ' · پیش‌نمایش ۱۰۰ کد نخست؛ همهٔ کدها ذخیره می‌شوند' : ''}</div>
        ${linkCodes.slice(0, 100).map((code, index) => `
          <span class="link-code-chip tag" dir="ltr">
            <button type="button" data-code-up="${index}" aria-label="بالا بردن">↑</button>
            <button type="button" data-code-down="${index}" aria-label="پایین بردن">↓</button>
            <b>${escapeHtml(code)}</b>
            <button type="button" data-code-remove="${index}" aria-label="حذف">×</button>
          </span>
        `).join('')}
      `
      : '<span class="muted-text">هنوز کدی وارد نشده است.</span>';

    if (syncInput) $('[data-link-codes]', linkPanel).value = linkCodes.join('\n');

    $$('[data-code-remove]', preview).forEach(button => {
      button.addEventListener('click', () => {
        linkCodes.splice(Number(button.dataset.codeRemove), 1);
        renderCodePreview(true);
        renderLinkSummary();
      });
    });

    $$('[data-code-up]', preview).forEach(button => {
      button.addEventListener('click', () => {
        const index = Number(button.dataset.codeUp);
        if (index > 0) [linkCodes[index - 1], linkCodes[index]] = [linkCodes[index], linkCodes[index - 1]];
        renderCodePreview(true);
        renderLinkSummary();
      });
    });

    $$('[data-code-down]', preview).forEach(button => {
      button.addEventListener('click', () => {
        const index = Number(button.dataset.codeDown);
        if (index < linkCodes.length - 1) [linkCodes[index], linkCodes[index + 1]] = [linkCodes[index + 1], linkCodes[index]];
        renderCodePreview(true);
        renderLinkSummary();
      });
    });
  };

  const clearFilterValuesForCodesMode = () => {
    [
      'trade',
      'ptype',
      'price-min',
      'price-max',
      'space-min',
      'space-max',
      'floor-min',
      'floor-max',
      'rooms-min',
      'rooms-max',
      'total-floors-min',
      'total-floors-max',
      'units-min',
      'units-max'
    ].forEach(key => {
      const field = $(`[data-link-${key}]`, linkPanel);
      if (field && 'value' in field) field.value = '';
    });

    selectedAreaIds.clear();
    manualAreaIds.clear();
    selectedGroupIds.clear();

    $$('[data-link-construct] option, [data-link-deed] option', linkPanel).forEach(option => {
      option.selected = false;
    });

    $$('[data-link-feature]', linkPanel).forEach(input => {
      input.checked = false;
    });

    renderRegionGroups();
    renderAreaPicker();
    renderPriceHelpers();
  };

  const setLinkMode = mode => {
    linkMode = mode === 'codes' ? 'codes' : 'filters';

    $$('[data-link-mode]', linkPanel).forEach(button => {
      const active = button.dataset.linkMode === linkMode;
      button.classList.toggle('active', active);
      button.setAttribute('aria-selected', String(active));
    });

    $('[data-link-codes-section]', linkPanel)?.toggleAttribute('hidden', linkMode !== 'codes');

    $$('[data-link-form] > label', linkPanel).forEach(label => {
      const isTitle = Boolean($('[data-link-title]', label));
      const isExpiry = Boolean($('[data-link-expires]', label));
      const isCodes = label.matches('[data-link-codes-section]');
      label.toggleAttribute('hidden', linkMode === 'codes' ? (!isTitle && !isExpiry && !isCodes) : isCodes);
    });

    $$('[data-link-filter-only]', linkPanel).forEach(element => {
      element.toggleAttribute('hidden', linkMode === 'codes');
    });

    if (linkMode === 'codes') clearFilterValuesForCodesMode();

    renderCodePreview();
    renderLinkSummary();
  };

  const renderRegionGroups = () => {
    const box = $('[data-link-group-options]', linkPanel);
    if (!box) return;

    box.innerHTML = (linkOptions.region_groups || []).length
      ? linkOptions.region_groups.map(group => `
        <button type="button" class="link-group-option${selectedGroupIds.has(String(group.id)) ? ' selected' : ''}" data-region-group="${escapeHtml(group.id)}">
          ${selectedGroupIds.has(String(group.id)) ? '✓ ' : ''}${escapeHtml(group.name || NA)}
          <small>(${formatNumber(group.region_count)})</small>
        </button>
      `).join('')
      : '<span class="muted-text">گروه ذخیره‌شده‌ای وجود ندارد.</span>';

    $$('[data-region-group]', box).forEach(button => {
      button.addEventListener('click', () => {
        const id = String(button.dataset.regionGroup);
        const group = groupById(id);
        if (!group) return;

        if (selectedGroupIds.has(id)) selectedGroupIds.delete(id);
        else selectedGroupIds.add(id);

        selectedAreaIds = new Set([...manualAreaIds]);

        selectedGroupIds.forEach(groupId => {
          (groupById(groupId)?.region_ids || []).forEach(areaId => selectedAreaIds.add(String(areaId)));
        });

        renderRegionGroups();
        renderAreaPicker();
        renderLinkSummary();
      });
    });
  };

  const renderAreaPicker = () => {
    const picker = $('[data-link-area-picker]', linkPanel);
    const chips = $('[data-link-area-chips]', linkPanel);
    if (!picker || !chips) return;

    if (!(linkOptions.areas || []).length) {
      picker.innerHTML = `<span class="muted-text">${escapeHtml(linkOptions.source_error || 'فهرست مناطق از منبع دریافت نشد.')}</span>`;
      chips.innerHTML = '';
      return;
    }

    const query = normalizeSearch($('[data-link-area-search]', linkPanel)?.value || '');
    const visibleAreas = (linkOptions.areas || []).filter(item => (
      !query ||
      normalizeSearch(item.label).includes(query) ||
      normalizeSearch(item.value).includes(query)
    ));

    picker.innerHTML = visibleAreas.length
      ? visibleAreas.map(item => `
        <button type="button" class="link-area-option${selectedAreaIds.has(String(item.value)) ? ' selected' : ''}" data-area-option="${escapeHtml(item.value)}">
          ${selectedAreaIds.has(String(item.value)) ? '✓ ' : ''}${escapeHtml(item.label || item.value || NA)}
        </button>
      `).join('')
      : '<span class="muted-text">منطقه‌ای با این نام پیدا نشد.</span>';

    chips.innerHTML = [...selectedAreaIds].map(id => {
      const item = areaById(id);
      return item ? `<button type="button" class="link-area-chip" data-remove-area="${escapeHtml(id)}">${escapeHtml(item.label || id)} <span aria-hidden="true">×</span></button>` : '';
    }).join('');

    $$('[data-area-option]', picker).forEach(button => {
      button.addEventListener('click', () => {
        const id = String(button.dataset.areaOption || '');

        if (selectedAreaIds.has(id)) {
          selectedAreaIds.delete(id);
          manualAreaIds.delete(id);
        } else {
          selectedAreaIds.add(id);
          manualAreaIds.add(id);
        }

        renderAreaPicker();
        renderLinkSummary();
      });
    });

    $$('[data-remove-area]', chips).forEach(button => {
      button.addEventListener('click', () => {
        selectedAreaIds.delete(String(button.dataset.removeArea || ''));
        manualAreaIds.delete(String(button.dataset.removeArea || ''));
        renderAreaPicker();
        renderLinkSummary();
      });
    });
  };

  const linkFormValues = () => ({
    title: $('[data-link-title]', linkPanel).value.trim(),
    mode: linkMode,
    codes: linkMode === 'codes' ? [...linkCodes] : [],
    trade: $('[data-link-trade]', linkPanel).value || null,
    ptype: $('[data-link-ptype]', linkPanel).value || null,
    area_ids: [...selectedAreaIds],
    area_group_ids: [...selectedGroupIds].map(id => Number(id)).filter(Number.isInteger),
    area_ids_explicit: true,
    area_all_selected: false,
    price_min: parseNumericInput($('[data-link-price-min]', linkPanel).value),
    price_max: parseNumericInput($('[data-link-price-max]', linkPanel).value),
    space_min: parseNumericInput($('[data-link-space-min]', linkPanel).value),
    space_max: parseNumericInput($('[data-link-space-max]', linkPanel).value),
    floor_min: parseNumericInput($('[data-link-floor-min]', linkPanel).value),
    floor_max: parseNumericInput($('[data-link-floor-max]', linkPanel).value),
    rooms_min: parseNumericInput($('[data-link-rooms-min]', linkPanel).value),
    rooms_max: parseNumericInput($('[data-link-rooms-max]', linkPanel).value),
    total_floors_min: parseNumericInput($('[data-link-total-floors-min]', linkPanel).value),
    total_floors_max: parseNumericInput($('[data-link-total-floors-max]', linkPanel).value),
    units_min: parseNumericInput($('[data-link-units-min]', linkPanel).value),
    units_max: parseNumericInput($('[data-link-units-max]', linkPanel).value),
    construct_types: [...$('[data-link-construct]', linkPanel).selectedOptions].map(option => option.value),
    deed_types: [...$('[data-link-deed]', linkPanel).selectedOptions].map(option => option.value),
    ...Object.fromEntries($$('[data-link-feature]', linkPanel).map(input => [input.dataset.linkFeature, input.checked ? true : null])),
    expires_at: $('[data-link-expires]', linkPanel).value || null
  });

  const renderPriceHelpers = () => {
    ['min', 'max'].forEach(side => {
      const input = $(`[data-link-price-${side}]`, linkPanel);
      const words = $(`[data-price-words="${side}"]`, linkPanel);
      if (!input || !words) return;

      const amount = parseNumericInput(input.value);
      words.textContent = amount === null ? 'مبلغ وارد نشده' : numberToPersianWords(amount);
    });
  };

  const renderLinkSummary = () => {
    const values = linkFormValues();

    if (values.mode === 'codes') {
      linkSummary.textContent = values.codes.length
        ? `مجموعهٔ این لینک: ${formatNumber(values.codes.length)} کد · ترتیب ارسال حفظ می‌شود`
        : 'کدهای آگهی را وارد کن؛ کدهای تکراری فقط یک بار حساب می‌شوند.';
      return;
    }

    const parts = [];

    if (values.trade) parts.push(`${linkLabels.trade}: ${values.trade}`);
    if (values.ptype) parts.push(`${linkLabels.ptype}: ${values.ptype}`);
    if (values.area_ids.length) parts.push(`${linkLabels.area_ids}: ${values.area_ids.map(id => areaById(id)?.label || id).join('، ')}`);
    if (values.price_min !== null || values.price_max !== null) parts.push(`قیمت: ${formatMoney(values.price_min) || '—'} تا ${formatMoney(values.price_max) || '—'} تومان`);
    if (values.space_min !== null || values.space_max !== null) parts.push(`متراژ: ${formatMoney(values.space_min) || '—'} تا ${formatMoney(values.space_max) || '—'} متر`);

    [
      ['floor', 'طبقه'],
      ['rooms', 'اتاق'],
      ['total-floors', 'کل طبقات'],
      ['units', 'واحد در طبقه']
    ].forEach(([key, label]) => {
      const min = parseNumericInput($(`[data-link-${key}-min]`, linkPanel)?.value);
      const max = parseNumericInput($(`[data-link-${key}-max]`, linkPanel)?.value);
      if (min !== null || max !== null) parts.push(`${label}: ${formatMoney(min) || '—'} تا ${formatMoney(max) || '—'}`);
    });

    if (values.construct_types.length) parts.push(`نوع ساخت: ${values.construct_types.join('، ')}`);
    if (values.deed_types.length) parts.push(`سند: ${values.deed_types.join('، ')}`);

    const features = Object.keys(featureLabels).filter(key => values[key]).map(key => featureLabels[key]);
    if (features.length) parts.push(`ویژگی‌ها: ${features.join('، ')}`);

    linkSummary.textContent = parts.length
      ? `فیلترهای این لینک: ${parts.join(' · ')}`
      : 'بدون محدودیت؛ همهٔ آگهی‌های معتبر منبع همان بات نمایش داده می‌شوند.';
  };

  const renderLinks = links => {
    const body = $('[data-links-body]', linkPanel);
    if (!body) return;

    body.innerHTML = links.slice(0, linkDisplayLimit).map(link => {
      const filters = link.filters || {};
      const prep = link.preparation || {};

      const filterText = filters.mode === 'codes'
        ? `مجموعه کد · ${formatNumber(filters.codes?.length)} کد${(filters.codes || []).length ? ` · ${(filters.codes || []).slice(0, 4).join('، ')}${filters.codes.length > 4 ? ' …' : ''}` : ''}`
        : Object.entries(filters)
          .filter(([key, value]) => key !== 'area_all_selected' && key !== 'mode' && hasValue(value) && (!Array.isArray(value) || value.length))
          .map(([key, value]) => {
            let nextValue = value;

            if (key === 'area_ids' && Array.isArray(nextValue)) nextValue = nextValue.map(id => areaById(id)?.label || id);
            if (['price_min', 'price_max', 'space_min', 'space_max'].includes(key) && hasValue(nextValue)) nextValue = formatMoney(nextValue);

            return `${linkLabels[key] || key}: ${Array.isArray(nextValue) ? nextValue.join('، ') : nextValue}`;
          }).join(' · ') || 'بدون فیلتر';

      const retry = (prep.status === 'error' || (prep.temporary_failed_codes || []).length)
        ? `<button class="button ghost small" data-retry-link="${escapeHtml(link.short_id)}">تلاش دوباره</button>`
        : '';

      const action = link.is_active
        ? `${retry}<button class="button ghost small" data-deactivate-link="${escapeHtml(link.short_id)}">غیرفعال‌کردن</button>`
        : '<span class="status-pill danger">غیرفعال</span>';

      const copy = link.url ? `<button class="button secondary small" data-copy-link="${escapeHtml(link.url)}">کپی لینک</button>` : '';
      const open = link.url ? `<a class="button ghost small" href="${escapeHtml(link.url)}" target="_blank" rel="noopener">باز کردن</a>` : '';
      const edit = `<button class="button ghost small" data-edit-link="${escapeHtml(link.short_id)}">ویرایش</button>`;

      const prepText = `${prep.status_label || 'وضعیت نامشخص'}${hasValue(prep.result_count) ? ` · ${formatNumber(prep.result_count)} آگهی` : ''}`;
      const prepClass = prep.status === 'ready' || prep.status === 'ready_empty' ? 'success' : prep.status === 'error' ? 'danger' : 'neutral';
      const missingCodes = (prep.missing_codes || []).join('، ');
      const temporaryCodes = (prep.temporary_failed_codes || []).join('، ');

      const collectionStats = prep.mode === 'codes'
        ? prep.status === 'preparing'
          ? `پردازش ${formatNumber(prep.processed_count)} از ${formatNumber(prep.requested_count)}`
          : `آماده ${formatNumber(prep.result_count)} از ${formatNumber(prep.requested_count)} · ناموجود/غیرفعال ${formatNumber(prep.missing_codes?.length)}${missingCodes ? ` (${missingCodes})` : ''} · خطای موقت ${formatNumber(prep.temporary_failed_codes?.length)}${temporaryCodes ? ` (${temporaryCodes})` : ''}`
        : '';

      const prepDetail = collectionStats || prep.error || prep.last_successful_update || 'هنوز به‌روزرسانی موفقی ثبت نشده';

      return `
        <article class="link-result-card">
          <header>
            <h3>${escapeHtml(link.title || NA)}</h3>
            <span class="status-pill ${link.is_active ? 'success' : 'danger'}">${link.is_active ? 'فعال' : 'غیرفعال'}</span>
          </header>
          <p>${escapeHtml(filterText)}</p>
          <a class="link-result-url" href="${escapeHtml(link.url || '#')}" target="_blank" rel="noopener">${escapeHtml(link.url || 'نام کاربری بات ثبت نشده است')}</a>
          <span class="status-pill ${prepClass}">${escapeHtml(prepText)}</span>
          <p>${escapeHtml(prepDetail)}</p>
          <div class="link-result-stats">
            <span><b>${formatNumber(link.entry_count)}</b>ورود</span>
            <span><b>${formatNumber(link.unique_users)}</b>کاربر یکتا</span>
            <span><b>${formatNumber(link.successful_searches)}</b>جستجوی موفق</span>
            <span><b>${formatNumber(link.visits)}</b>بازدید</span>
          </div>
          <div class="link-actions">${copy}${open}${edit}${action}</div>
        </article>
      `;
    }).join('') || '<div class="panel empty-state">هنوز لینکی برای این بات ساخته نشده است. کدها یا فیلترها را وارد کنید و نخستین لینک را بسازید.</div>';

    if (links.length > linkDisplayLimit) {
      const more = document.createElement('button');
      more.type = 'button';
      more.className = 'button secondary';
      more.textContent = `نمایش لینک‌های بیشتر (${formatNumber(links.length - linkDisplayLimit)})`;
      more.addEventListener('click', () => {
        linkDisplayLimit += 8;
        renderLinks(links);
      });
      body.append(more);
    }

    $$('[data-copy-link]', body).forEach(button => {
      button.addEventListener('click', async () => {
        try {
          await navigator.clipboard.writeText(button.dataset.copyLink || '');
          button.textContent = 'کپی شد';
          button.classList.add('copy-confirmed');

          setTimeout(() => {
            button.textContent = 'کپی لینک';
            button.classList.remove('copy-confirmed');
          }, 2200);
        } catch {
          window.prompt('لینک را کپی کن', button.dataset.copyLink || '');
        }
      });
    });

    $$('[data-edit-link]', body).forEach(button => {
      button.addEventListener('click', () => {
        const link = (window.__advisorSearchLinks || []).find(item => item.short_id === button.dataset.editLink);
        if (!link) return;

        setLinkMainTab('create');
        editingShortId = link.short_id;
        editingVersion = Number(link.content_version || 1);

        setLinkMode(link.filters?.mode === 'codes' ? 'codes' : 'filters');

        linkCodes = [...(link.filters?.codes || [])];
        $('[data-link-codes]', linkPanel).value = linkCodes.join('\n');
        renderCodePreview();

        $('[data-link-title]', linkPanel).value = link.title || '';
        $('[data-link-trade]', linkPanel).value = link.filters?.trade || '';
        $('[data-link-ptype]', linkPanel).value = link.filters?.ptype || '';

        selectedAreaIds = new Set((link.filters?.area_ids || []).map(id => String(id)));
        manualAreaIds = new Set(selectedAreaIds);
        selectedGroupIds = new Set((link.filters?.area_group_ids || []).map(id => String(id)).filter(id => groupById(id)));

        if (link.filters?.mode !== 'codes') {
          [
            'price_min',
            'price_max',
            'space_min',
            'space_max',
            'floor_min',
            'floor_max',
            'rooms_min',
            'rooms_max',
            'total_floors_min',
            'total_floors_max',
            'units_min',
            'units_max'
          ].forEach(key => {
            const field = $(`[data-link-${key.replaceAll('_', '-')}]`, linkPanel);
            const value = link.filters?.[key];
            if (field) field.value = key.startsWith('price_') ? formatMoney(value) : (value ?? '');
          });
        }

        $$('[data-link-construct] option', linkPanel).forEach(option => {
          option.selected = (link.filters?.construct_types || []).includes(option.value);
        });

        $$('[data-link-deed] option', linkPanel).forEach(option => {
          option.selected = (link.filters?.deed_types || []).includes(option.value);
        });

        $$('[data-link-feature]', linkPanel).forEach(input => {
          input.checked = link.filters?.[input.dataset.linkFeature] === true;
        });

        $('[data-link-expires]', linkPanel).value = link.expires_at ? new Date(link.expires_at).toISOString().slice(0, 16) : '';
        $('[data-link-submit]', linkPanel).textContent = 'ذخیرهٔ تغییرات لینک';
        $('[data-link-cancel-edit]', linkPanel).hidden = false;

        renderRegionGroups();
        renderAreaPicker();
        renderPriceHelpers();
        renderLinkSummary();
        safeScroll(linkPanel);
      });
    });

    $$('[data-deactivate-link]', body).forEach(button => {
      button.addEventListener('click', async () => {
        if (!window.confirm('این لینک غیرفعال شود؟')) return;

        try {
          const response = await fetch(`${linkApi}/${encodeURIComponent(button.dataset.deactivateLink)}/deactivate`, {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ csrf_token: csrfToken() })
          });

          if (!response.ok) {
            showLinkError('غیرفعال‌کردن لینک انجام نشد.');
            return;
          }

          loadSearchLinks(true);
        } catch {
          showLinkError('ارتباط قطع است؛ غیرفعال‌کردن لینک تأیید نشد.');
        }
      });
    });

    $$('[data-retry-link]', body).forEach(button => {
      button.addEventListener('click', async () => {
        try {
          const response = await fetch(`${linkApi}/${encodeURIComponent(button.dataset.retryLink)}/retry`, {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ csrf_token: csrfToken() })
          });

          if (!response.ok) {
            showLinkError('تلاش دوباره برای آماده‌سازی انجام نشد.');
            return;
          }

          loadSearchLinks(true);
        } catch {
          showLinkError('ارتباط قطع است؛ درخواست آماده‌سازی تأیید نشد.');
        }
      });
    });
  };

  const scheduleLinkReload = (delay = 8000) => {
    if (linkPollTimer) clearTimeout(linkPollTimer);
    linkPollTimer = setTimeout(() => {
      linkPollTimer = null;
      loadSearchLinks(true);
    }, delay);
  };

  function loadSearchLinks(force = false) {
    if (linkLoadInFlight) return;
    if (!force && !linkPanel.classList.contains('active')) return;

    linkLoadInFlight = true;
    let shouldPoll = false;
    const requestedMode = linkMode;

    fetchJson(`${linkApi}?mode=${encodeURIComponent(requestedMode)}`).then(data => {
      if (requestedMode === 'codes') {
        linkMaxCodes = Number(data.code_links_max_codes || 5000);
        window.__advisorSearchLinks = data.links || [];
        renderLinks(data.links || []);
        shouldPoll = (data.links || []).some(item => ['preparing', 'stale', 'not_prepared'].includes(item.preparation?.status));
        return;
      }

      Object.assign(linkOptions, data.options || {});

      const tradeSelect = $('[data-link-trade]', linkPanel);
      const ptypeSelect = $('[data-link-ptype]', linkPanel);
      const currentTrade = tradeSelect.value;
      const currentType = ptypeSelect.value;

      tradeSelect.innerHTML = '<option value="">همهٔ انواع معامله</option>' + (linkOptions.trades || []).map(item => `<option value="${escapeHtml(item.value)}">${escapeHtml(item.label || item.value || NA)}</option>`).join('');
      ptypeSelect.innerHTML = '<option value="">همهٔ انواع ملک</option>' + (linkOptions.property_types || []).map(item => `<option value="${escapeHtml(item.value)}">${escapeHtml(item.label || item.value || NA)}</option>`).join('');

      tradeSelect.value = currentTrade;
      ptypeSelect.value = currentType;

      renderRegionGroups();
      renderAreaPicker();

      if (linkOptions.unsupported_note) {
        const note = $('.muted-text', linkPanel);
        if (note) note.textContent = linkOptions.unsupported_note;
      }

      if (linkMode !== 'codes' && linkOptions.source_error && !linkOptions.area_source_stale) {
        showLinkError(linkOptions.source_error);
      } else {
        showLinkError('');
      }

      const areaStatus = $('[data-link-area-status]', linkPanel);
      if (areaStatus) {
        areaStatus.textContent = linkOptions.area_source_stale
          ? `آخرین فهرست سالم مناطق نمایش داده شد؛ خطای تازه‌سازی: ${linkOptions.area_source_error || 'نامشخص'}`
          : linkOptions.area_last_valid_at
            ? `آخرین پاسخ معتبر: ${linkOptions.area_last_valid_at}`
            : '';
      }

      window.__advisorSearchLinks = data.links || [];
      renderLinks(data.links || []);
      shouldPoll = (data.links || []).some(item => ['preparing', 'stale', 'not_prepared'].includes(item.preparation?.status));
    }).catch(() => {
      showLinkError('دریافت لینک‌های این بات انجام نشد.');
    }).finally(() => {
      linkLoadInFlight = false;
      if (shouldPoll) scheduleLinkReload();
    });
  }

  $$('[data-link-main-tab]', linkPanel).forEach(button => {
    button.addEventListener('click', () => setLinkMainTab(button.dataset.linkMainTab));
  });

  $$('[data-link-mode]', linkPanel).forEach(button => {
    button.addEventListener('click', () => {
      setLinkMode(button.dataset.linkMode);
      loadSearchLinks(true);
    });
  });

  $('[data-link-codes]', linkPanel)?.addEventListener('input', event => {
    linkCodes = parseLinkCodes(event.target.value);
    renderCodePreview();
    renderLinkSummary();
  });

  linkForm.addEventListener('input', event => {
    linkForm.dataset.dirty = '1';

    if (event.target.matches('[data-link-price-min], [data-link-price-max]')) {
      const amount = parseNumericInput(event.target.value);
      event.target.value = amount === null ? '' : formatMoney(amount);
      renderPriceHelpers();
    }

    renderLinkSummary();
  });

  linkForm.addEventListener('change', renderLinkSummary);

  $('[data-link-area-search]', linkPanel)?.addEventListener('input', renderAreaPicker);

  $$('[data-link-clear]', linkPanel).forEach(button => {
    button.addEventListener('click', () => {
      const key = button.dataset.linkClear;

      if (key === 'areas') {
        selectedAreaIds.clear();
        manualAreaIds.clear();
        selectedGroupIds.clear();
        renderRegionGroups();
        renderAreaPicker();
      } else if (key === 'area_search') {
        $('[data-link-area-search]', linkPanel).value = '';
        renderAreaPicker();
      } else if (key === 'expires') {
        $('[data-link-expires]', linkPanel).value = '';
      } else if (key === 'construct_types' || key === 'deed_types') {
        $$(`[data-link-${key === 'construct_types' ? 'construct' : 'deed'}] option`, linkPanel).forEach(option => {
          option.selected = false;
        });
      } else {
        const field = $(`[data-link-${key.replaceAll('_', '-')}]`, linkPanel);
        if (field) field.value = '';
        renderPriceHelpers();
      }

      renderLinkSummary();
    });
  });

  $('[data-link-cancel-edit]', linkPanel)?.addEventListener('click', () => {
    editingShortId = '';
    editingVersion = 0;
    selectedAreaIds.clear();
    manualAreaIds.clear();
    selectedGroupIds.clear();
    linkCodes = [];
    linkForm.reset();
    $('[data-link-codes]', linkPanel).value = '';
    $('[data-link-area-search]', linkPanel).value = '';

    setLinkMode('filters');
    renderRegionGroups();
    renderPriceHelpers();
    $('[data-link-submit]', linkPanel).textContent = 'ساخت لینک قابل اشتراک';
    $('[data-link-cancel-edit]', linkPanel).hidden = true;
    renderAreaPicker();
    renderLinkSummary();
  });

  linkForm.addEventListener('submit', async event => {
    event.preventDefault();

    if (linkForm.dataset.saving) return;

    showLinkError('');
    linkCreated.hidden = true;

    const values = linkFormValues();

    if (!values.title) return showLinkError('عنوان داخلی لینک را وارد کنید.');
    if (values.mode === 'codes' && !values.codes.length) return showLinkError('حداقل یک کد آگهی وارد کنید.');
    if (values.mode === 'codes' && values.codes.length > linkMaxCodes) return showLinkError(`حداکثر ${formatNumber(linkMaxCodes)} کد یکتا در هر لینک مجاز است.`);

    const invalidCodes = values.codes.filter(code => !/^[0-9]{1,32}$/.test(code));
    if (invalidCodes.length) return showLinkError(`کدهای نامعتبر: ${invalidCodes.slice(0, 20).join('، ')}`);

    for (const [minKey, maxKey, label] of [
      ['price_min', 'price_max', 'قیمت'],
      ['space_min', 'space_max', 'متراژ'],
      ['floor_min', 'floor_max', 'طبقه'],
      ['rooms_min', 'rooms_max', 'تعداد اتاق'],
      ['total_floors_min', 'total_floors_max', 'کل طبقات'],
      ['units_min', 'units_max', 'تعداد واحد در طبقه']
    ]) {
      if (values[minKey] !== null && values[maxKey] !== null && values[minKey] > values[maxKey]) {
        return showLinkError(`بازهٔ ${label} نامعتبر است.`);
      }
    }

    const submitButton = $('[data-link-submit]', linkPanel);
    const originalSubmitLabel = submitButton.textContent;

    linkForm.dataset.saving = '1';
    linkForm.setAttribute('aria-busy', 'true');
    submitButton.disabled = true;
    submitButton.textContent = editingShortId ? 'در حال ذخیرهٔ تغییرات…' : 'در حال ساخت لینک…';

    values.csrf_token = csrfToken();
    if (editingShortId) values.version = editingVersion;

    try {
      const path = editingShortId ? `${linkApi}/${encodeURIComponent(editingShortId)}` : linkApi;
      const response = await fetch(path, {
        method: editingShortId ? 'PUT' : 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(values)
      });

      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || 'ذخیرهٔ لینک انجام نشد.');

      if (data.link) {
        window.__advisorSearchLinks = [
          data.link,
          ...(window.__advisorSearchLinks || []).filter(item => item.short_id !== data.link.short_id)
        ];
        renderLinks(window.__advisorSearchLinks);
      }

      linkCreated.innerHTML = `
        ${editingShortId ? 'تغییرات لینک ذخیره شد' : 'لینک ساخته شد'}
        <a class="link-result-url" href="${escapeHtml(data.link?.url || '#')}" target="_blank" rel="noopener">${escapeHtml(data.link?.url || '')}</a>
        <button type="button" class="button secondary small" data-copy-created>کپی لینک</button>
        <span class="copy-feedback" data-copy-feedback aria-live="polite"></span>
      `;
      linkCreated.hidden = false;

      $('[data-copy-created]', linkCreated)?.addEventListener('click', async clickEvent => {
        const button = clickEvent.currentTarget;
        const feedback = $('[data-copy-feedback]', linkCreated);

        try {
          await navigator.clipboard.writeText(data.link?.url || '');
          button.textContent = 'کپی شد';
          if (feedback) feedback.textContent = 'لینک در کلیپ‌بورد ذخیره شد';

          setTimeout(() => {
            button.textContent = 'کپی لینک';
            if (feedback) feedback.textContent = '';
          }, 2200);
        } catch {
          if (feedback) feedback.textContent = 'کپی خودکار در این مرورگر در دسترس نیست؛ لینک را از متن بالا بردارید.';
        }
      });

      delete linkForm.dataset.dirty;

      editingShortId = '';
      editingVersion = 0;
      linkCodes = [];
      linkForm.reset();
      $('[data-link-codes]', linkPanel).value = '';
      selectedAreaIds.clear();
      manualAreaIds.clear();
      selectedGroupIds.clear();
      $('[data-link-area-search]', linkPanel).value = '';

      setLinkMode(values.mode);
      renderRegionGroups();
      renderPriceHelpers();
      $('[data-link-submit]', linkPanel).textContent = 'ساخت لینک قابل اشتراک';
      $('[data-link-cancel-edit]', linkPanel).hidden = true;
      renderAreaPicker();
      renderLinkSummary();
      loadSearchLinks(true);
    } catch (error) {
      showLinkError(error.message || 'ذخیرهٔ لینک انجام نشد.');
      submitButton.textContent = originalSubmitLabel;
    } finally {
      delete linkForm.dataset.saving;
      linkForm.removeAttribute('aria-busy');
      submitButton.disabled = false;
    }
  });

  /* ---------------------------------------------------------
     حالت standalone لینک‌ساز
     --------------------------------------------------------- */

  if (detail.dataset.linkBuilder === 'standalone') {
    linkPanel.classList.add('active');
    setLinkMainTab('create');
    setLinkMode('codes');
    loadSearchLinks(true);
    return;
  }

  /* ---------------------------------------------------------
     کاربران و آمار دکمه‌ها
     --------------------------------------------------------- */

  const loadUsers = () => {
    const q = $('[data-user-search]')?.value || '';

    fetchJson(`/api/tenants/${botId}/users?page=${state.usersPage}&page_size=25&q=${encodeURIComponent(q)}`).then(data => {
      $('[data-user-source]').textContent = `منبع: ${displayValue(data.source)} · ${formatNumber(data.total)} کاربر · صفحه ${formatNumber(data.page)} از ${formatNumber(data.pages)}`;
      $('[data-users-page]').textContent = `صفحه ${formatNumber(data.page)} از ${formatNumber(data.pages)}`;
      $('[data-users-prev]').disabled = data.page <= 1;
      $('[data-users-next]').disabled = data.page >= data.pages;

      $('[data-users-body]').innerHTML = (data.users || []).map(user => `
        <tr data-user-id="${escapeHtml(user.bale_user_id)}">
          <td data-label="نام نمایشی">${displayValue(user.display_name)}</td>
          <td data-label="نام کاربری" dir="ltr">${displayValue(user.username)}</td>
          <td data-label="user_id" dir="ltr">${displayValue(user.bale_user_id)}</td>
          <td data-label="chat_id" dir="ltr">${displayValue(user.chat_id)}</td>
          <td data-label="شماره">${displayValue(user.phone)}</td>
          <td data-label="منبع شماره">${displayValue(user.phone_source)}</td>
          <td data-label="تعداد تعامل">${formatNumber(user.interactions)}</td>
          <td data-label="اولین تعامل">${displayValue(user.first_seen_at)}</td>
          <td data-label="آخرین تعامل">${displayValue(user.last_seen_at)}</td>
        </tr>
      `).join('') || '<tr><td colspan="9" class="empty-state">کاربری ثبت نشده است.</td></tr>';

      $$('[data-user-id]').forEach(row => {
        row.addEventListener('click', () => {
          fetchJson(`/api/tenants/${botId}/users/${encodeURIComponent(row.dataset.userId)}/timeline`).then(timeline => {
            const box = $('[data-user-timeline]');
            if (!box) return;

            box.hidden = false;
            box.innerHTML = `
              <b>خط زمانی ${displayValue(timeline.user?.display_name)}</b>
              <p>${formatNumber(timeline.events?.length)} رویداد و ${formatNumber(timeline.button_clicks?.length)} انتخاب دکمه ثبت شده است.</p>
            `;
          });
        });
      });
    }).catch(() => {
      $('[data-users-body]').innerHTML = '<tr><td colspan="9" class="empty-state">دریافت کاربران ناموفق بود.</td></tr>';
    });
  };

  const loadButtons = () => {
    const q = $('[data-button-search]')?.value || '';
    const trade = $('[data-trade-filter]')?.value || '';

    fetchJson(`/api/tenants/${botId}/button-stats?page=${state.buttonsPage}&page_size=25&q=${encodeURIComponent(q)}&trade_type=${encodeURIComponent(trade)}`).then(data => {
      $('[data-button-source]').textContent = data.coverage_start
        ? `شروع پوشش کلیک: ${data.coverage_start} · ${data.related_metrics_note || ''}`
        : 'هنوز کلیک مستندی ثبت نشده است.';

      $('[data-buttons-body]').innerHTML = (data.button_stats || []).map(button => `
        <tr data-button-id="${escapeHtml(button.button_id)}">
          <td data-label="شناسهٔ ثابت" dir="ltr">${displayValue(button.button_id)}</td>
          <td data-label="عنوان دکمه">${displayValue(button.button_label)}</td>
          <td data-label="انتخاب‌ها">${formatNumber(button.selections)}</td>
          <td data-label="کاربران یکتا">${formatNumber(button.unique_users)}</td>
          <td data-label="جستجوی تکمیل‌شده">${formatNumber(button.completed_searches)}</td>
          <td data-label="بازدید مرتبط">${formatNumber(button.related_visits)}</td>
          <td data-label="آخرین انتخاب">${displayValue(button.last_at)}</td>
        </tr>
      `).join('') || '<tr><td colspan="7" class="empty-state">انتخاب دکمه‌ای ثبت نشده است.</td></tr>';

      $$('[data-button-id]').forEach(row => {
        row.addEventListener('click', () => {
          fetchJson(`/api/tenants/${botId}/button-stats/${encodeURIComponent(row.dataset.buttonId)}/users`).then(data => {
            const box = $('[data-button-users]');
            if (!box) return;

            box.hidden = false;
            box.innerHTML = `
              <b>کاربران ${escapeHtml(row.dataset.buttonId)}</b>
              <p>${(data.users || []).map(user => `${displayValue(user.user_id)}: ${formatNumber(user.selections)} انتخاب`).join(' · ') || 'موردی ثبت نشده است'}</p>
            `;
          });
        });
      });
    }).catch(() => {
      $('[data-buttons-body]').innerHTML = '<tr><td colspan="7" class="empty-state">دریافت آمار ناموفق بود.</td></tr>';
    });
  };

  /* ---------------------------------------------------------
     آنالیتیکس
     --------------------------------------------------------- */

  const analyticsLabels = {
    advisor: {
      users_new: 'کاربران جدید',
      users_active: 'کاربران فعال',
      interactions: 'تعداد تعامل‌ها',
      code_lookups: 'استعلام کد',
      search_success: 'جستجوی موفق',
      search_empty: 'جستجوی بی‌نتیجه',
      area_selections: 'انتخاب مناطق',
      property_type_selections: 'انتخاب نوع ملک',
      visit_requests: 'درخواست بازدید',
      source_errors: 'خطاهای منبع',
      button_آپارتمان: 'آپارتمان',
      button_مغازه: 'مغازه',
      button_خانه_ویلایی: 'خانه ویلایی'
    },
    sales: {
      unique_users: 'کاربران یکتا',
      plan_selection: 'انتخاب پلن',
      incomplete_orders: 'سفارش نیمه‌تمام',
      pending_receipts: 'رسید در انتظار',
      approved_purchases: 'خرید تأییدشده',
      approved_amount: 'مبلغ تأییدشده',
      renewals: 'تمدیدها',
      buyer_launch: 'راه‌اندازی بات خریدار'
    }
  };

  let currentBotType = 'advisor';

  const analyticsCard = (key, metric) => `
    <button type="button" class="analytics-card ${metric.available ? '' : 'is-missing'}" data-analytics-metric="${escapeHtml(key)}">
      <span>${escapeHtml(analyticsLabels[currentBotType]?.[key] || key)}</span>
      <strong>${formatValue(metric)}</strong>
      <small>${escapeHtml(metric.note || 'برای دیدن فهرست کلیک کنید')}</small>
    </button>
  `;

  const analyticsRange = () => `start=${encodeURIComponent($('[data-analytics-start]')?.value || '')}&end=${encodeURIComponent($('[data-analytics-end]')?.value || '')}`;

  const renderRelated = data => {
    const box = $('[data-analytics-related]');
    if (!box) return;

    const headings = data.rows?.length ? Object.keys(data.rows[0]) : ['نتیجه'];

    $('[data-analytics-related-head]').innerHTML = headings.map(key => `<th>${escapeHtml(tableLabel(key))}</th>`).join('');
    $('[data-analytics-related-title]').textContent = `فهرست مرتبط · ${escapeHtml(data.metric || NA)}`;
    $('[data-analytics-related-note]').textContent = data.total ? `${formatNumber(data.total)} مورد · فقط برای همین بات` : 'داده‌ای برای این معیار ثبت نشده است.';

    $('[data-analytics-related-body]').innerHTML = (data.rows || []).map(row => `
      <tr>
        ${headings.map(key => `<td data-label="${escapeHtml(tableLabel(key))}">${typeof row[key] === 'object' && row[key] !== null ? escapeHtml(JSON.stringify(row[key])) : displayValue(row[key])}</td>`).join('')}
      </tr>
    `).join('') || `<tr><td colspan="${headings.length}" class="empty-state">ناموجود</td></tr>`;

    $('[data-analytics-related-page]').textContent = `صفحه ${formatNumber(data.page)} از ${formatNumber(data.pages)}`;
    $('[data-analytics-related-prev]').disabled = data.page <= 1;
    $('[data-analytics-related-next]').disabled = data.page >= data.pages;

    box.hidden = false;
    safeScroll(box);
  };

  const loadRelated = (metric, buttonId = '') => {
    state.relatedMetric = metric;
    state.relatedButtonId = buttonId;

    const query = `${analyticsRange()}&metric=${encodeURIComponent(metric)}&button_id=${encodeURIComponent(buttonId)}&page=${state.relatedPage}&page_size=25`;

    fetchJson(`/api/tenants/${botId}/analytics/related?${query}`)
      .then(renderRelated)
      .catch(() => {
        const note = $('[data-analytics-related-note]');
        if (note) note.textContent = 'دریافت فهرست مرتبط ناموفق بود.';
      });
  };

  const renderAnalytics = data => {
    currentBotType = data.bot?.bot_type || 'advisor';

    $('[data-analytics-scope]').textContent = data.bot?.scope || NA;
    $('[data-analytics-meta]').innerHTML = `
      نوع اجرا: <b>${displayValue(data.bot?.execution_label)}</b> ·
      سلامت بیرونی: <b>${displayValue(data.bot?.external_health)}</b> ·
      منبع: <b>${displayValue(data.bot?.source_id)}</b> ·
      نسخه: <b dir="ltr">${displayValue(data.bot?.source_version)}</b> ·
      شروع پوشش: <b>${displayValue(data.bot?.coverage_start)}</b> ·
      آخرین همگام‌سازی: <b>${displayValue(data.bot?.last_sync_at)}</b>
    `;

    const cards = $('[data-analytics-cards]');
    cards.innerHTML = Object.entries(data.metrics || {})
      .filter(([key]) => !key.startsWith('button_'))
      .map(([key, metric]) => analyticsCard(key, metric))
      .join('');

    $$('[data-analytics-metric]', cards).forEach(card => {
      card.addEventListener('click', () => {
        state.relatedPage = 1;
        loadRelated(card.dataset.analyticsMetric);
      });
    });

    const buttonPanel = $('[data-analytics-buttons]');

    if (data.bot?.bot_type === 'advisor' && (data.button_stats?.length || data.button_stats_total)) {
      buttonPanel.hidden = false;

      $('[data-analytics-buttons-body]').innerHTML = (data.button_stats || []).map(button => `
        <tr data-analytics-button-id="${escapeHtml(button.button_id)}">
          <td data-label="دسته/شناسهٔ ثابت">${displayValue(button.category || button.button_id)}</td>
          <td data-label="عنوان">${displayValue(button.button_label)}</td>
          <td data-label="انتخاب">${formatNumber(button.selections)}</td>
          <td data-label="کاربر یکتا">${formatNumber(button.unique_users)}</td>
          <td data-label="آخرین انتخاب">${displayValue(button.last_at)}</td>
        </tr>
      `).join('');

      $('[data-analytics-buttons-page]').textContent = `صفحه ${formatNumber(data.button_stats_page)} از ${formatNumber(data.button_stats_pages)} · ${formatNumber(data.button_stats_total)} دکمه`;
      $('[data-analytics-buttons-prev]').disabled = data.button_stats_page <= 1;
      $('[data-analytics-buttons-next]').disabled = data.button_stats_page >= data.button_stats_pages;

      $$('[data-analytics-button-id]').forEach(row => {
        row.addEventListener('click', () => {
          state.relatedPage = 1;
          loadRelated('button', row.dataset.analyticsButtonId);
        });
      });
    } else {
      buttonPanel.hidden = true;
    }
  };

  const loadAnalytics = () => {
    fetchJson(`/api/tenants/${botId}/analytics?${analyticsRange()}&page=${state.analyticsButtonsPage}&page_size=25`)
      .then(renderAnalytics)
      .catch(() => {
        $('[data-analytics-cards]').innerHTML = '<div class="empty-state">دریافت آنالیز ناموفق بود.</div>';
      });
  };

  /* ---------------------------------------------------------
     فیلتر موبایل هماهنگ با interface.js
     --------------------------------------------------------- */

  const filterBackdrop = $('[data-filter-backdrop]');

  const closeMobileFilters = () => {
    $$('.mobile-filter-sheet.is-open, [data-filter-sheet].is-open').forEach(sheet => {
      sheet.classList.remove('is-open');
      sheet.setAttribute('aria-hidden', 'true');
    });

    filterBackdrop?.setAttribute('hidden', '');
    document.body.classList.remove('mobile-filter-open');
  };

  const openMobileFilters = key => {
    const sheet = $(`[data-filter-sheet="${CSS.escape(key)}"]`);
    if (!sheet) return;

    $$('[data-filter-sheet]').forEach(item => {
      const active = item === sheet;
      item.classList.toggle('is-open', active);
      item.setAttribute('aria-hidden', String(!active));
    });

    filterBackdrop?.removeAttribute('hidden');
    document.body.classList.add('mobile-filter-open');
    $('button, input, select, textarea, a[href]', sheet)?.focus();
  };

  const injectFilterTriggers = () => {
    $$('.bot-detail-page .tab-panel .toolbar, .analytics-toolbar').forEach(toolbar => {
      if (toolbar.dataset.filterSheet) return;

      const key = toolbar.closest('[data-panel]')?.dataset.panel || (toolbar.classList.contains('analytics-toolbar') ? 'analytics' : 'filter');

      toolbar.dataset.filterSheet = key;
      toolbar.classList.add('mobile-filter-sheet');
      toolbar.setAttribute('aria-hidden', 'true');

      const trigger = document.createElement('button');
      trigger.type = 'button';
      trigger.className = 'mobile-filter-trigger';
      trigger.dataset.filterTrigger = key;
      trigger.dataset.filterOpen = '1';
      trigger.textContent = 'فیلتر و جستجو';

      toolbar.parentElement.insertBefore(trigger, toolbar);
    });
  };

  injectFilterTriggers();

  $$('[data-filter-trigger]').forEach(button => {
    button.addEventListener('click', () => openMobileFilters(button.dataset.filterTrigger));
  });

  filterBackdrop?.addEventListener('click', closeMobileFilters);

  $$('.bot-detail-page .table-wrap').forEach(table => {
    table.classList.add('responsive-table');
  });

  /* ---------------------------------------------------------
     ناوبری محلی جزئیات بات
     --------------------------------------------------------- */

  const sectionIds = {
    status: 'bot-status',
    analytics: 'analytics',
    contact: 'bot-contact',
    runtime: 'bot-runtime',
    cache: 'cache',
    activity: 'bot-activity',
    logs: 'bot-logs'
  };

  const tabPanelIds = {
    users: 'users',
    buttons: 'buttons',
    links: 'links'
  };

  const mainSections = () => [...(detail.querySelector('.bot-main-sections')?.children || [])]
    .filter(node => node.matches?.('.detail-section, .detail-tabs'));

  const showMainSection = activeNode => {
    mainSections().forEach(node => {
      node.hidden = node !== activeNode;
    });
  };

  const setLocalActive = key => {
    $$('.bot-quick-nav a').forEach(item => {
      const active = item.dataset.tabLink === key || item.dataset.sectionLink === key || item.getAttribute('href') === `#${key}`;
      item.classList.toggle('is-active', active);
      if (active) item.setAttribute('aria-current', 'location');
      else item.removeAttribute('aria-current');
    });
  };

  let handledLocation = window.location.href;

  const updateUrl = (key, replace = false) => {
    const url = new URL(window.location.href);
    url.hash = key;

    if (url.href !== window.location.href) {
      (replace ? window.history.replaceState : window.history.pushState).call(window.history, {}, '', url.href);
    }

    handledLocation = window.location.href;
  };

  const activateTab = (key, shouldScroll = true) => {
    const tab = detail.querySelector(`[data-tab="${CSS.escape(key)}"]`);
    const panel = detail.querySelector(`[data-panel="${CSS.escape(key)}"]`);
    if (!tab || !panel) return;

    const dataSection = $('#bot-data');
    if (dataSection) showMainSection(dataSection);

    $$('[data-tab]', detail).forEach(item => {
      const active = item === tab;
      item.classList.toggle('active', active);
      item.setAttribute('aria-selected', String(active));
    });

    $$('[data-panel]', detail).forEach(item => {
      item.classList.toggle('active', item === panel);
    });

    $$('details.detail-section', detail).forEach(item => {
      item.open = false;
    });

    setLocalActive(key);

    const heading = $('[data-section-title]', detail);
    if (heading) {
      heading.textContent = {
        users: 'کاربران و تعامل‌ها',
        buttons: 'آمار دکمه‌ها',
        links: 'لینک‌های جستجو'
      }[key] || heading.textContent;
    }

    if (key === 'users') loadUsers();
    if (key === 'links') loadSearchLinks();
    if (key === 'buttons') {
      state.buttonsPage = 1;
      loadButtons();
    }

    if (shouldScroll) safeScroll($('#bot-data'));
  };

  const activateSection = (key, shouldScroll = true) => {
    let node = document.getElementById(sectionIds[key] || key);

    if (!node) {
      key = 'status';
      node = document.getElementById(sectionIds.status);
    }

    if (!node) return;

    showMainSection(node);

    const defaultTab = detail.querySelector('[data-tab="users"]');
    const defaultPanel = detail.querySelector('[data-panel="users"]');

    if (defaultTab && defaultPanel) {
      $$('[data-tab]', detail).forEach(item => {
        const active = item === defaultTab;
        item.classList.toggle('active', active);
        item.setAttribute('aria-selected', String(active));
      });

      $$('[data-panel]', detail).forEach(item => {
        item.classList.toggle('active', item === defaultPanel);
      });
    }

    $$('details.detail-section', detail).forEach(item => {
      item.open = item === node;
    });

    setLocalActive(key);
    if (shouldScroll) safeScroll(node);
    if (key === 'analytics') loadAnalytics();
  };

  function activateHash(hash, shouldScroll = false) {
    const key = String(hash || '').replace(/^#/, '') || 'status';

    if (Object.hasOwn(tabPanelIds, key)) {
      activateTab(key, shouldScroll);
    } else if (Object.hasOwn(sectionIds, key)) {
      activateSection(key, shouldScroll);
    } else if (Object.values(sectionIds).includes(key)) {
      activateSection(Object.keys(sectionIds).find(name => sectionIds[name] === key), shouldScroll);
    } else {
      activateSection('status', shouldScroll);
    }
  }

  detail.addEventListener('click', event => {
    const tab = event.target.closest('[data-tab]');

    if (tab && detail.contains(tab)) {
      event.preventDefault();
      activateTab(tab.dataset.tab);
      updateUrl(tab.dataset.tab);
      return;
    }

    const link = event.target.closest('[data-section-link], [data-tab-link], [data-analytics-tab], .bot-action-menu a[href^="#"]');
    if (!link || !detail.contains(link)) return;

    const key = link.dataset.tabLink || link.dataset.sectionLink || (link.getAttribute('href') || '').slice(1);
    if (!key) return;

    event.preventDefault();
    activateHash(key, true);
    updateUrl(key);
    $('.bot-action-menu')?.removeAttribute('open');
  });

  const restoreSection = () => {
    if (handledLocation === window.location.href) return;
    handledLocation = window.location.href;
    activateHash(window.location.hash, true);
  };

  window.addEventListener('popstate', restoreSection);
  window.addEventListener('hashchange', restoreSection);

  /* ---------------------------------------------------------
     دکمه‌های صفحه
     --------------------------------------------------------- */

  $('[data-close-analytics-related]')?.addEventListener('click', () => {
    $('[data-analytics-related]').hidden = true;
  });

  $('[data-load-users]')?.addEventListener('click', () => {
    state.usersPage = 1;
    loadUsers();
    closeMobileFilters();
  });

  $('[data-users-prev]')?.addEventListener('click', () => {
    state.usersPage = Math.max(1, state.usersPage - 1);
    loadUsers();
  });

  $('[data-users-next]')?.addEventListener('click', () => {
    state.usersPage += 1;
    loadUsers();
  });

  $('[data-load-buttons]')?.addEventListener('click', () => {
    state.buttonsPage = 1;
    loadButtons();
    closeMobileFilters();
  });

  $('[data-load-analytics]')?.addEventListener('click', () => {
    state.analyticsButtonsPage = 1;
    loadAnalytics();
    closeMobileFilters();
  });

  $('[data-analytics-buttons-prev]')?.addEventListener('click', () => {
    state.analyticsButtonsPage = Math.max(1, state.analyticsButtonsPage - 1);
    loadAnalytics();
  });

  $('[data-analytics-buttons-next]')?.addEventListener('click', () => {
    state.analyticsButtonsPage += 1;
    loadAnalytics();
  });

  $('[data-reset-analytics]')?.addEventListener('click', () => {
    $('[data-analytics-start]').value = '';
    $('[data-analytics-end]').value = '';
    state.analyticsButtonsPage = 1;
    loadAnalytics();
    closeMobileFilters();
  });

  $('[data-analytics-related-prev]')?.addEventListener('click', () => {
    state.relatedPage = Math.max(1, state.relatedPage - 1);
    loadRelated(state.relatedMetric, state.relatedButtonId);
  });

  $('[data-analytics-related-next]')?.addEventListener('click', () => {
    state.relatedPage += 1;
    loadRelated(state.relatedMetric, state.relatedButtonId);
  });

  $$('form[action*="/runtime/stop"], form[action*="/runtime/restart"]').forEach(form => {
    form.addEventListener('submit', event => {
      if (!window.confirm(form.action.includes('/stop') ? 'اجرای این بات متوقف شود؟' : 'بات ری‌استارت شود؟')) {
        event.preventDefault();
      }
    });
  });

  $$('form[data-disable-on-submit]').forEach(form => {
    form.addEventListener('submit', () => {
      form.setAttribute('aria-busy', 'true');
      $$('button[type="submit"]', form).forEach(button => {
        button.disabled = true;
      });
    });
  });

  /* ---------------------------------------------------------
     لاگ‌ها
     --------------------------------------------------------- */

  const logSection = $('[data-log-bot-id]');

  if (logSection) {
    let logPage = 1;
    let logPages = 1;

    const logValue = selector => logSection.querySelector(selector)?.value?.trim() || '';

    const loadLogs = () => {
      const params = new URLSearchParams({
        page: String(logPage),
        page_size: '50'
      });

      [
        ['level', '[data-log-level]'],
        ['category', '[data-log-category]'],
        ['q', '[data-log-query]'],
        ['start', '[data-log-start]'],
        ['end', '[data-log-end]']
      ].forEach(([key, selector]) => {
        const value = logValue(selector);
        if (value) params.set(key, value);
      });

      $('[data-logs-body]', logSection).innerHTML = '<tr><td colspan="7" class="empty-state">در حال دریافت...</td></tr>';

      fetchJson(`/api/admin/bots/${encodeURIComponent(logSection.dataset.logBotId)}/logs?${params}`).then(data => {
        logPages = Math.max(1, Math.ceil((data.total || 0) / (data.page_size || 50)));

        $('[data-log-meta]', logSection).textContent = `${formatNumber(data.total)} رویداد فنی · جدیدترین ابتدا`;
        $('[data-logs-page]', logSection).textContent = `صفحه ${formatNumber(data.page)} از ${formatNumber(logPages)}`;
        $('[data-logs-prev]', logSection).disabled = data.page <= 1;
        $('[data-logs-next]', logSection).disabled = data.page >= logPages;

        $('[data-logs-body]', logSection).innerHTML = (data.logs || []).map(row => `
          <tr>
            <td data-label="زمان" dir="ltr">${displayValue(row.timestamp)}</td>
            <td data-label="سطح">${displayValue(row.level)}</td>
            <td data-label="دسته">${displayValue(row.category)}</td>
            <td data-label="بات" dir="ltr">${displayValue(row.bot_id)}</td>
            <td data-label="پیام">${displayValue(row.message)}</td>
            <td data-label="جزئیات فنی"><code>${displayValue(row.technical_detail)}</code></td>
            <td data-label="شناسه درخواست" dir="ltr">${displayValue(row.correlation_id)}</td>
          </tr>
        `).join('') || '<tr><td colspan="7" class="empty-state">لاگی با این فیلتر پیدا نشد.</td></tr>';
      }).catch(() => {
        $('[data-log-meta]', logSection).textContent = 'دریافت لاگ‌ها ناموفق بود.';
        $('[data-logs-body]', logSection).innerHTML = '<tr><td colspan="7" class="empty-state">خطا در دریافت لاگ‌ها.</td></tr>';
      });
    };

    $('[data-load-logs]', logSection)?.addEventListener('click', () => {
      logPage = 1;
      loadLogs();
      closeMobileFilters();
    });

    $('[data-refresh-logs]', logSection)?.addEventListener('click', loadLogs);

    $('[data-logs-prev]', logSection)?.addEventListener('click', () => {
      logPage = Math.max(1, logPage - 1);
      loadLogs();
    });

    $('[data-logs-next]', logSection)?.addEventListener('click', () => {
      if (logPage < logPages) {
        logPage += 1;
        loadLogs();
      }
    });

    loadLogs();
  }

  /* ---------------------------------------------------------
     شروع صفحه
     --------------------------------------------------------- */

  const initialHash = window.location.hash || '#bot-status';
  activateHash(initialHash, false);

  if (!window.location.hash) {
    updateUrl('bot-status', true);
  }
})();