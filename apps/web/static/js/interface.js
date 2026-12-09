/* =========================================================
   مشاور ۲۴ — interface.js
   تعاملات مشترک پنل مدیریت:
   آیکن‌ها، منوی کناری، toast، نمودارها، جدول موبایل،
   فرم‌های API، logout، فیلتر موبایل، پیش‌نمایش‌ها و قالب‌بندی اعداد.

   وابستگی: بدون کتابخانهٔ خارجی.
   ========================================================= */

(() => {
  'use strict';

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const fa = new Intl.NumberFormat('fa-IR');
  const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;

  const csrfCookieName = () => document.body.dataset.csrfCookie || 'advisor24_csrf';

  const getCookie = name => {
    const item = document.cookie
      .split('; ')
      .find(value => value.startsWith(`${name}=`));

    if (!item) return '';

    return item
      .split('=')
      .slice(1)
      .join('=');
  };

  const escapeHtml = value => String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');

  const cssVar = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

  const color = name => cssVar(name) || '#10b981';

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

  const parseDate = raw => {
    if (!raw) return null;

    const normalized = String(raw).includes('Z') || /[+-]\d\d:\d\d$/.test(String(raw))
      ? String(raw)
      : String(raw).replace(' ', 'T') + 'Z';

    const date = new Date(normalized);
    return Number.isNaN(date.getTime()) ? null : date;
  };

  const formatDateTime = raw => {
    const date = parseDate(raw);
    if (!date) return '';

    return new Intl.DateTimeFormat('fa-IR', {
      dateStyle: 'medium',
      timeStyle: 'short',
      timeZone: 'Asia/Tehran'
    }).format(date);
  };

  const toast = message => {
    const node = $('.toast');
    if (!node) return;

    node.textContent = message;
    node.hidden = false;

    clearTimeout(node._timer);
    node._timer = setTimeout(() => {
      node.hidden = true;
    }, 4000);
  };

  /* ---------------------------------------------------------
     آیکن‌های مشترک
     --------------------------------------------------------- */

  const icons = {
    home: 'M3 10 12 3l9 7v10H3Z M9 20v-7h6v7',
    bot: 'M5 7h14v13H5Z M12 3v4 M8 12h1 M15 12h1 M9 16h6 M2 11v5 M22 11v5',
    users: 'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2 M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8 M22 21v-2a4 4 0 0 0-3-3.87 M16 3.13a4 4 0 0 1 0 7.75',
    receipt: 'M5 3h14v18l-3-2-4 2-4-2-3 2Z M8 8h8 M8 12h8',
    calendar: 'M4 5h16v16H4Z M8 2v6 M16 2v6 M4 11h16',
    tag: 'M3 3h8l10 10-8 8L3 11Z M7 7h.01',
    chart: 'M4 3v18h17 M8 16v-5 M13 16V7 M18 16v-9',
    message: 'M3 4h18v13H8l-5 4Z M7 8h10 M7 12h7',
    layers: 'm12 3 10 5-10 5L2 8Z M2 12l10 5 10-5 M2 16l10 5 10-5',
    settings: 'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8 M12 2v3 M12 19v3 M2 12h3 M19 12h3 M5 5l2 2 M17 17l2 2 M5 19l2-2 M17 7l2-2',
    help: 'M9 8a3 3 0 1 1 5 2c-2 1-2 2-2 4 M12 17h.01 M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20',
    activity: 'M2 12h5l3-8 4 16 3-8h5',
    menu: 'M4 6h16 M4 12h16 M4 18h16',
    logout: 'M10 4H4v16h6 M9 12h12 M17 8l4 4-4 4',
    map: 'M9 18l-6 3V6l6-3 6 3 6-3v15l-6 3-6-3Z M9 3v15 M15 6v15',
    search: 'M11 19a8 8 0 1 1 0-16 8 8 0 0 1 0 16 M21 21l-4.35-4.35',
    link: 'M10 13a5 5 0 0 0 7.07 0l2-2a5 5 0 0 0-7.07-7.07l-1.15 1.15 M14 11a5 5 0 0 0-7.07 0l-2 2A5 5 0 0 0 12 20.07l1.15-1.15',
    plus: 'M12 5v14 M5 12h14',
    check: 'M20 6 9 17l-5-5',
    alert: 'M12 9v4 M12 17h.01 M10.3 3.9 1.8 18h19.8Z',
    ai: 'M12 3v3 M12 18v3 M3 12h3 M18 12h3 M6.5 6.5l2.1 2.1 M15.4 15.4l2.1 2.1 M17.5 6.5l-2.1 2.1 M8.6 15.4l-2.1 2.1 M9 12a3 3 0 1 0 6 0 3 3 0 0 0-6 0'
  };

  $$('[data-icon]').forEach(node => {
    const name = node.dataset.icon || 'bot';
    node.innerHTML = `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${icons[name] || icons.bot}"></path></svg>`;
  });

  /* ---------------------------------------------------------
     کپی سریع
     --------------------------------------------------------- */

  $$('[data-copy-username]').forEach(button => {
    button.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(button.dataset.copyUsername || '');
        toast('نام کاربری کپی شد.');
      } catch {
        toast('کپی خودکار در دسترس نیست.');
      }
    });
  });

  $$('[data-copy]').forEach(button => {
    button.addEventListener('click', async () => {
      const value = button.dataset.copy || '';
      try {
        await navigator.clipboard.writeText(value);
        button.classList.add('copy-confirmed');
        toast('کپی شد.');
        setTimeout(() => button.classList.remove('copy-confirmed'), 1400);
      } catch {
        toast('کپی خودکار در دسترس نیست.');
      }
    });
  });

  /* ---------------------------------------------------------
     نمودار خطی فعالیت
     --------------------------------------------------------- */

  const buildActivityChart = chart => {
    const points = chartData(chart.dataset.points, 'activity');
    chart.innerHTML = '';

    const legend = document.createElement('div');
    legend.className = 'chart-legend';
    legend.innerHTML = '<span><i></i>تعامل روزانه</span>';
    chart.append(legend);

    const summary = $('[data-chart-summary]');

    if (!points.length) {
      chart.classList.add('is-empty');
      chart.insertAdjacentHTML(
        'beforeend',
        '<div class="dashboard-empty chart-empty"><span aria-hidden="true">◷</span><b>داده‌ای برای بازه انتخاب‌شده وجود ندارد.</b><small>نمودار پس از ثبت تعامل جدید به‌روز می‌شود.</small></div>'
      );
      if (summary) summary.textContent = 'در بازه انتخاب‌شده هیچ تعاملی ثبت نشده است.';
      return;
    }

    const width = 760;
    const height = 320;
    const left = 58;
    const right = 24;
    const top = 24;
    const bottom = 54;
    const plotWidth = width - left - right;
    const plotHeight = height - top - bottom;
    const counts = points.map(point => Number(point.count) || 0);
    const maxValue = Math.max(1, ...counts);
    const step = maxValue > 20 ? Math.ceil(maxValue / 4 / 10) * 10 : maxValue > 5 ? Math.ceil(maxValue / 4) : 1;
    const axisMax = Math.max(step * 4, Math.ceil(maxValue / step) * step);
    const green = color('--green') || '#10b981';

    const coords = points.map((point, index) => ({
      x: points.length === 1 ? left + plotWidth / 2 : left + (index * plotWidth / (points.length - 1)),
      y: top + plotHeight - ((Number(point.count) || 0) / axisMax * plotHeight),
      count: Number(point.count) || 0,
      date: point.date
    }));

    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
    svg.setAttribute('preserveAspectRatio', 'none');
    svg.setAttribute('class', 'activity-line-chart');
    svg.setAttribute('role', 'img');
    svg.setAttribute('aria-label', `نمودار روزانه؛ ${fa.format(counts.reduce((sum, value) => sum + value, 0))} تعامل در بازه انتخاب‌شده`);

    const defs = document.createElementNS('http://www.w3.org/2000/svg', 'defs');
    const gradientId = `activityArea-${Math.random().toString(36).slice(2)}`;
    defs.innerHTML = `<linearGradient id="${gradientId}" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="${green}" stop-opacity=".32"></stop><stop offset="100%" stop-color="${green}" stop-opacity=".02"></stop></linearGradient>`;
    svg.append(defs);

    for (let index = 0; index <= 4; index += 1) {
      const y = top + (plotHeight * index / 4);
      const value = axisMax - (axisMax * index / 4);

      const grid = document.createElementNS('http://www.w3.org/2000/svg', 'line');
      grid.setAttribute('x1', left);
      grid.setAttribute('x2', width - right);
      grid.setAttribute('y1', y);
      grid.setAttribute('y2', y);
      grid.setAttribute('class', 'chart-grid-line');
      svg.append(grid);

      const label = document.createElementNS('http://www.w3.org/2000/svg', 'text');
      label.setAttribute('x', left - 12);
      label.setAttribute('y', y + 4);
      label.setAttribute('text-anchor', 'end');
      label.setAttribute('class', 'chart-axis-label');
      label.textContent = fa.format(Math.round(value));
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
    area.setAttribute('d', areaPath);
    area.setAttribute('fill', `url(#${gradientId})`);
    area.setAttribute('class', 'activity-area');
    svg.append(area);

    const line = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    line.setAttribute('d', linePath);
    line.setAttribute('fill', 'none');
    line.setAttribute('stroke', green);
    line.setAttribute('class', 'activity-line');
    if (reduceMotion) line.style.strokeDashoffset = '0';
    svg.append(line);

    const labelCount = Math.min(5, points.length);
    const labelIndexes = new Set(Array.from({ length: labelCount }, (_, index) => (
      labelCount === 1 ? 0 : Math.round(index * (points.length - 1) / (labelCount - 1))
    )));

    coords.forEach((point, index) => {
      const pointDate = new Date(`${point.date}T12:00:00`);

      if (labelIndexes.has(index)) {
        const dateLabel = document.createElementNS('http://www.w3.org/2000/svg', 'text');
        dateLabel.setAttribute('x', point.x);
        dateLabel.setAttribute('y', height - 18);
        dateLabel.setAttribute('text-anchor', 'middle');
        dateLabel.setAttribute('class', 'chart-axis-label');
        dateLabel.textContent = pointDate.toLocaleDateString('fa-IR', {
          month: 'short',
          day: 'numeric',
          timeZone: 'Asia/Tehran'
        });
        svg.append(dateLabel);
      }

      const dot = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
      dot.setAttribute('cx', point.x);
      dot.setAttribute('cy', point.y);
      dot.setAttribute('r', '5');
      dot.setAttribute('class', 'activity-dot-chart');
      dot.setAttribute('tabindex', '0');
      dot.setAttribute('aria-label', `${pointDate.toLocaleDateString('fa-IR')}، ${fa.format(point.count)} تعامل`);
      dot.dataset.tooltipDate = pointDate.toLocaleDateString('fa-IR', {
        year: 'numeric',
        month: 'long',
        day: 'numeric'
      });
      dot.dataset.tooltipValue = fa.format(point.count);
      svg.append(dot);
    });

    chart.append(svg);

    const tooltip = document.createElement('div');
    tooltip.className = 'chart-tooltip';
    tooltip.setAttribute('aria-hidden', 'true');
    chart.append(tooltip);

    const showTooltip = dot => {
      const chartRect = chart.getBoundingClientRect();
      const dotRect = dot.getBoundingClientRect();

      tooltip.innerHTML = `<small>${escapeHtml(dot.dataset.tooltipDate)}</small><b>${escapeHtml(dot.dataset.tooltipValue)} تعامل</b>`;
      tooltip.style.left = `${Math.max(8, Math.min(chartRect.width - 132, dotRect.left - chartRect.left - 62))}px`;
      tooltip.style.top = `${Math.max(38, dotRect.top - chartRect.top - 68)}px`;
      tooltip.classList.add('is-visible');
      tooltip.setAttribute('aria-hidden', 'false');
    };

    $$('.activity-dot-chart', chart).forEach(dot => {
      dot.addEventListener('mouseenter', () => showTooltip(dot));
      dot.addEventListener('focus', () => showTooltip(dot));
      dot.addEventListener('mouseleave', () => tooltip.classList.remove('is-visible'));
      dot.addEventListener('blur', () => tooltip.classList.remove('is-visible'));
    });

    if (summary) {
      const total = counts.reduce((sum, value) => sum + value, 0);
      summary.textContent = `جمع تعامل‌های ثبت‌شده در بازه: ${fa.format(total)}؛ بیشترین روز دارای ${fa.format(maxValue)} تعامل بوده است.`;
    }
  };

  $$('[data-activity-chart]').forEach(buildActivityChart);

  /* ---------------------------------------------------------
     نمودار دونات وضعیت بات‌ها
     --------------------------------------------------------- */

  const buildDonut = donut => {
    const values = chartData(donut.dataset.values, 'bot status');
    const total = values.reduce((sum, item) => sum + (Number(item.count) || 0), 0);
    const palette = [
      color('--green') || '#10b981',
      color('--blue') || '#2563eb',
      color('--brand') || '#059669',
      color('--amber') || '#d97706',
      '#ec4899',
      '#8b5cf6'
    ];

    const legend = $('[data-donut-legend]');

    if (!total) {
      donut.innerHTML = '<div class="dashboard-empty donut-empty"><span aria-hidden="true">◌</span><b>باتی در این محیط وجود ندارد.</b></div>';
      if (legend) legend.innerHTML = '<span class="donut-empty-label">دادهٔ وضعیتی ثبت نشده است.</span>';
      return;
    }

    let offset = 0;
    const segments = values.map((item, index) => {
      const count = Number(item.count) || 0;
      const percent = count / total * 100;
      const stroke = palette[index % palette.length];

      const segment = `<circle cx="110" cy="110" r="72" fill="none" stroke="${escapeHtml(stroke)}" stroke-width="18" pathLength="100" stroke-dasharray="${percent} ${100 - percent}" stroke-dashoffset="${-offset}" class="donut-segment"><title>${escapeHtml(item.label)}: ${fa.format(count)}</title></circle>`;
      offset += percent;
      return segment;
    }).join('');

    donut.innerHTML = `<svg viewBox="0 0 220 220" aria-label="مجموع ${fa.format(total)} بات"><g transform="rotate(-90 110 110)">${segments}</g><text x="110" y="104" text-anchor="middle" class="donut-total">${fa.format(total)}</text><text x="110" y="128" text-anchor="middle" class="donut-caption">بات</text></svg>`;

    if (legend) {
      legend.innerHTML = '';
      values.forEach((item, index) => {
        const row = document.createElement('div');
        row.className = 'donut-legend-row';

        const label = document.createElement('span');
        const marker = document.createElement('i');
        marker.style.background = palette[index % palette.length];
        label.append(marker, document.createTextNode(item.label || 'ناموجود'));

        const count = document.createElement('b');
        count.textContent = fa.format(Number(item.count) || 0);

        row.append(label, count);
        legend.append(row);
      });
    }
  };

  $$('[data-donut-chart]').forEach(buildDonut);

  /* ---------------------------------------------------------
     نمودار میله‌ای
     --------------------------------------------------------- */

  const buildBarChart = barChart => {
    const values = chartData(barChart.dataset.values, 'request categories');

    if (!values.length) {
      barChart.innerHTML = '<div class="dashboard-empty chart-empty"><span aria-hidden="true">▥</span><b>فعالیتی در این بازه ثبت نشده است.</b><small>دادهٔ دسته‌بندی پس از دریافت رویداد نمایش می‌گیرد.</small></div>';
      return;
    }

    const width = 640;
    const height = Math.max(280, 48 + values.length * 42);
    const labelX = 610;
    const barStart = 76;
    const barWidth = 500;
    const rowHeight = 42;
    const top = 24;
    const maxValue = Math.max(1, ...values.map(item => Number(item.count) || 0));
    const palette = [
      color('--green') || '#10b981',
      color('--blue') || '#2563eb',
      color('--brand') || '#059669',
      color('--amber') || '#d97706',
      '#ec4899',
      '#8b5cf6'
    ];

    let svg = `<svg class="bar-chart-svg" viewBox="0 0 ${width} ${height}" aria-label="توزیع نوع فعالیت‌ها">`;

    values.forEach((item, index) => {
      const count = Number(item.count) || 0;
      const y = top + index * rowHeight;
      const barLength = count / maxValue * barWidth;
      const safeLabel = escapeHtml(item.label || 'ناموجود');
      const safeCount = fa.format(count);
      const fill = escapeHtml(palette[index % palette.length]);

      svg += `<g class="bar-chart-row"><rect x="${barStart}" y="${y}" width="${barWidth}" height="24" rx="8" class="bar-chart-track"></rect><rect x="${barStart}" y="${y}" width="${barLength}" height="24" rx="8" fill="${fill}" class="bar-chart-bar"><title>${safeLabel}: ${safeCount}</title></rect><text x="${labelX}" y="${y + 17}" text-anchor="end" class="bar-chart-label">${safeLabel}</text><text x="${Math.min(barStart + barLength + 12, labelX - 90)}" y="${y + 17}" class="bar-chart-value">${safeCount}</text></g>`;
    });

    svg += '</svg>';
    barChart.innerHTML = svg;
  };

  $$('[data-bar-chart]').forEach(buildBarChart);

  /* ---------------------------------------------------------
     منوی کناری
     --------------------------------------------------------- */

  const sidebar = $('#sidebar');
  let sidebarOpener = null;
  let savedOverflow = null;

  const sidebarMode = () => {
    if (window.innerWidth < 768) return 'mobile';
    if (window.innerWidth < 1200) return 'tablet';
    return 'desktop';
  };

  let menuMode = sidebarMode();

  const setBodyLocked = locked => {
    document.body.classList.toggle('menu-open', locked);
    document.body.classList.toggle('sidebar-open', locked);

    if (locked) {
      if (savedOverflow === null) savedOverflow = document.body.style.overflow;
      document.body.style.overflow = 'hidden';
    } else if (savedOverflow !== null) {
      document.body.style.overflow = savedOverflow;
      savedOverflow = null;
    }
  };

  const syncMenu = () => {
    if (!sidebar) return;

    const open = sidebar.classList.contains('open');
    const modalMode = menuMode !== 'desktop' && open;

    $('.mobile-backdrop')?.classList.toggle('open', modalMode);
    $$('[data-sidebar-open]').forEach(button => {
      button.setAttribute('aria-expanded', String(modalMode));
    });

    sidebar.inert = menuMode === 'mobile' && !open;

    [$('#main-content'), $('.bottom-nav')].forEach(node => {
      if (node) node.inert = modalMode;
    });

    if (modalMode) {
      sidebar.setAttribute('role', 'dialog');
      sidebar.setAttribute('aria-modal', 'true');
      setBodyLocked(true);
    } else {
      sidebar.removeAttribute('role');
      sidebar.removeAttribute('aria-modal');
      setBodyLocked(false);
    }
  };

  const setMenu = (open, restoreFocus = true) => {
    if (!sidebar) return;

    const nextOpen = Boolean(open && menuMode !== 'desktop');
    const wasOpen = sidebar.classList.contains('open');

    if (nextOpen && !wasOpen) sidebarOpener = document.activeElement;

    sidebar.classList.toggle('open', nextOpen);
    syncMenu();

    if (nextOpen && !wasOpen) {
      ($('.nav-link[href]', sidebar) || $('.brand', sidebar) || sidebar)?.focus();
    } else if (wasOpen && !nextOpen && restoreFocus && sidebarOpener?.getClientRects().length) {
      sidebarOpener.focus();
    }
  };

  $$('[data-sidebar-open]').forEach(button => {
    button.addEventListener('click', () => setMenu(true));
  });

  $$('[data-sidebar-close]').forEach(button => {
    button.addEventListener('click', () => setMenu(false));
  });

  $$('.sidebar .nav-link[href], .sidebar .brand').forEach(link => {
    link.addEventListener('click', () => {
      if (menuMode === 'mobile') setMenu(false, false);
    });
  });

  if (sidebar) syncMenu();

  addEventListener('resize', () => {
    const nextMode = sidebarMode();
    if (nextMode === menuMode) return;

    const focusWasInSidebar = sidebar?.contains(document.activeElement);
    menuMode = nextMode;
    setMenu(false, false);

    if (nextMode === 'mobile' && focusWasInSidebar) {
      $('[data-sidebar-open]')?.focus();
    }
  });

  /* ---------------------------------------------------------
     منوی عملیات بات
     --------------------------------------------------------- */

  const closeBotActionMenus = (restoreFocus = false) => {
    $$('details.bot-action-menu[open]').forEach(menu => {
      menu.open = false;
      if (restoreFocus) $('summary', menu)?.focus();
    });
  };

  document.addEventListener('click', event => {
    if (!event.target.closest('.bot-action-menu')) closeBotActionMenus();
  });

  document.addEventListener('focusin', event => {
    if (!event.target.closest('.bot-action-menu')) closeBotActionMenus();
  });

  /* ---------------------------------------------------------
     فیلتر موبایل
     --------------------------------------------------------- */

  let filterOpener = null;

  const filterSheet = () => $('.mobile-filter-sheet');

  const closeMobileFilter = (restoreFocus = true) => {
    const sheet = filterSheet();
    if (!sheet) return;

    sheet.classList.remove('is-open');
    sheet.setAttribute('aria-hidden', 'true');
    $('[data-filter-backdrop]')?.setAttribute('hidden', '');

    if (restoreFocus && filterOpener?.getClientRects().length) {
      filterOpener.focus();
    }
  };

  const openMobileFilter = opener => {
    const sheet = filterSheet();
    if (!sheet) return;

    filterOpener = opener || document.activeElement;
    sheet.classList.add('is-open');
    sheet.setAttribute('aria-hidden', 'false');
    $('[data-filter-backdrop]')?.removeAttribute('hidden');

    const first = $('button, input, select, textarea, a[href], [tabindex="0"]', sheet);
    first?.focus();
  };

  $$('[data-filter-open]').forEach(button => {
    button.addEventListener('click', () => openMobileFilter(button));
  });

  $$('[data-filter-close], [data-filter-backdrop]').forEach(button => {
    button.addEventListener('click', () => closeMobileFilter());
  });

  /* ---------------------------------------------------------
     کیبورد و focus trap
     --------------------------------------------------------- */

  document.addEventListener('keydown', event => {
    const sheet = $('.mobile-filter-sheet.is-open');
    const modal = sidebar?.classList.contains('open') ? sidebar : sheet;

    if (event.key === 'Escape') {
      if (sidebar?.classList.contains('open')) setMenu(false);
      if (sheet) closeMobileFilter();
      closeBotActionMenus(true);
      return;
    }

    if (event.key !== 'Tab' || !modal) return;

    const controls = $$('a[href], button, input, select, textarea, summary, [tabindex="0"]', modal)
      .filter(node => !node.disabled && node.getClientRects().length);

    if (!controls.length) return;

    const first = controls[0];
    const last = controls.at(-1);

    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  });

  /* ---------------------------------------------------------
     bottom nav active
     --------------------------------------------------------- */

  $$('.bottom-nav a[href]').forEach(link => {
    const path = new URL(link.href).pathname;
    if (location.pathname === path || (path !== '/' && location.pathname.startsWith(path + '/'))) {
      link.classList.add('active');
      link.setAttribute('aria-current', 'page');
    }
  });

  /* ---------------------------------------------------------
     انتخاب محیط
     --------------------------------------------------------- */

  const environmentSelect = $('select[data-environment]');

  if (environmentSelect) {
    environmentSelect.value = document.body.dataset.environment || new URL(location.href).searchParams.get('environment') || 'production';

    environmentSelect.addEventListener('change', () => {
      const url = new URL(location.href);
      url.searchParams.set('environment', environmentSelect.value);

      if (/\/admin\/bots\/.+/.test(url.pathname)) {
        url.pathname = '/admin/bots';
        url.hash = '';
      }

      location.assign(url);
    });
  }

  /* ---------------------------------------------------------
     خروج
     --------------------------------------------------------- */

  $$('[data-logout]').forEach(button => {
    button.addEventListener('click', async () => {
      const csrf = getCookie(csrfCookieName()) || document.querySelector('input[name="csrf_token"]')?.value || '';

      try {
        const response = await fetch('/api/logout', {
          method: 'POST',
          headers: {
            'X-CSRF-Token': decodeURIComponent(csrf)
          },
          credentials: 'same-origin'
        });

        if (response.ok) {
          location.assign('/');
        } else {
          toast('خروج انجام نشد؛ دوباره تلاش کنید.');
        }
      } catch {
        toast('ارتباط قطع است؛ خروج انجام نشد.');
      }
    });
  });

  /* ---------------------------------------------------------
     ناوبری بخش‌های جزئیات بات
     --------------------------------------------------------- */

  const quickNav = $('.bot-quick-nav');
  const botLayout = $('.bot-layout');

  if (quickNav && botLayout) {
    const label = document.createElement('label');
    label.className = 'mobile-section-picker';
    label.textContent = 'بخش‌های بات';

    const select = document.createElement('select');
    select.setAttribute('aria-label', 'بخش‌های بات');

    $$('a[href]', quickNav).forEach(link => {
      const option = document.createElement('option');
      option.value = link.getAttribute('href');
      option.textContent = link.textContent.trim();
      select.append(option);
    });

    label.append(select);
    botLayout.before(label);

    select.addEventListener('change', () => {
      const link = $$('a[href]', quickNav).find(item => item.getAttribute('href') === select.value);
      link?.click();
    });

    const sync = () => {
      select.value = $('a.is-active', quickNav)?.getAttribute('href') || select.options[0]?.value || '';
    };

    new MutationObserver(sync).observe(quickNav, {
      subtree: true,
      attributes: true,
      attributeFilter: ['class']
    });

    sync();
  }

  /* ---------------------------------------------------------
     جدول واکنش‌گرا
     --------------------------------------------------------- */

  const enhanceTables = () => {
    $$('table').forEach(table => {
      const headers = $$('thead th', table).map(header => header.textContent.trim());

      $$('tbody tr', table).forEach(row => {
        if (row.dataset.enhanced || row.cells.length < 2) return;

        row.dataset.enhanced = '1';

        Array.from(row.cells).forEach((cell, index) => {
          if (!cell.dataset.label) cell.dataset.label = headers[index] || '';

          if (index >= 3 && index < row.cells.length - 1) {
            cell.classList.add('mobile-extra');
          }
        });

        if (row.cells.length > 4) {
          const button = document.createElement('button');
          button.type = 'button';
          button.className = 'mobile-row-toggle';
          button.textContent = 'نمایش جزئیات بیشتر';
          button.setAttribute('aria-expanded', 'false');

          button.addEventListener('click', event => {
            event.stopPropagation();

            const open = row.classList.toggle('row-expanded');
            button.setAttribute('aria-expanded', String(open));
            button.textContent = open ? 'بستن جزئیات' : 'نمایش جزئیات بیشتر';
          });

          row.cells[row.cells.length - 1].append(button);
        }
      });
    });
  };

  enhanceTables();

  const pageWrap = $('.page-wrap');
  if (pageWrap) {
    new MutationObserver(enhanceTables).observe(pageWrap, {
      childList: true,
      subtree: true
    });
  }

  /* ---------------------------------------------------------
     فرم‌های API و هشدار خروج با تغییر ذخیره‌نشده
     --------------------------------------------------------- */

  const dirtyForms = new Set();

  $$('form[method="post"]:not([data-native-submit])').forEach(form => {
    form.addEventListener('input', () => {
      dirtyForms.add(form);
      form.dataset.dirty = '1';
    });

    form.addEventListener('submit', async event => {
      const action = form.getAttribute('action') || location.pathname;
      const actionPath = new URL(action, location.origin).pathname;

      if (event.defaultPrevented || !actionPath.startsWith('/api/')) return;

      event.preventDefault();

      if (form.dataset.saving) return;

      const reason = $('[name="reason"]', form);
      const decision = $('[name="decision"]', form);

      if (reason && decision?.value === 'reject' && !reason.value.trim()) {
        reason.setCustomValidity('دلیل رد رسید را وارد کنید.');
        reason.reportValidity();
        reason.addEventListener('input', () => reason.setCustomValidity(''), { once: true });
        return;
      }

      form.dataset.saving = '1';
      form.setAttribute('aria-busy', 'true');

      const data = new FormData(form);
      if (event.submitter?.name) data.set(event.submitter.name, event.submitter.value);

      const buttons = $$('button', form);
      buttons.forEach(button => {
        button.dataset.wasDisabled = String(button.disabled);
        button.disabled = true;
      });

      let feedback = $('.form-feedback', form);
      if (!feedback) {
        feedback = document.createElement('div');
        feedback.className = 'form-feedback';
        feedback.setAttribute('role', 'alert');
        form.append(feedback);
      }

      feedback.hidden = true;

      try {
        const response = await fetch(new URL(action, location.origin), {
          method: 'POST',
          body: data,
          credentials: 'same-origin'
        });

        if (!response.ok) {
          let message = 'ذخیره انجام نشد؛ دوباره تلاش کنید.';

          try {
            const error = await response.json();
            message = typeof error.detail === 'string' ? error.detail : message;
          } catch {}

          throw new Error(message);
        }

        dirtyForms.delete(form);
        delete form.dataset.dirty;

        toast('تغییرات با موفقیت ثبت شد.');

        if (response.redirected) {
          const destination = new URL(response.url);
          if (destination.pathname === location.pathname && !destination.hash) {
            destination.hash = location.hash;
          }

          sessionStorage.setItem('advisor24-saved', '1');
          location.assign(destination);
        } else {
          sessionStorage.setItem('advisor24-saved', '1');
          location.reload();
        }
      } catch (error) {
        feedback.textContent = error.message || 'ذخیره انجام نشد؛ دوباره تلاش کنید.';
        feedback.hidden = false;
        feedback.scrollIntoView({ block: 'nearest' });
      } finally {
        delete form.dataset.saving;
        form.removeAttribute('aria-busy');

        buttons.forEach(button => {
          button.disabled = button.dataset.wasDisabled === 'true';
        });
      }
    });
  });

  if (sessionStorage.getItem('advisor24-saved')) {
    sessionStorage.removeItem('advisor24-saved');
    toast('تغییرات با موفقیت ثبت شد.');
  }

  addEventListener('beforeunload', event => {
    if (dirtyForms.size || $('[data-link-form][data-dirty="1"]')) {
      event.preventDefault();
      event.returnValue = '';
    }
  });

  /* ---------------------------------------------------------
     لینک‌ساز قدیمی: چیدمان خلاصه
     --------------------------------------------------------- */

  const linkForm = $('[data-link-form]');

  if (linkForm && !linkForm.closest('.link-builder-v2') && !linkForm.closest('.link-builder-layout')) {
    const wrapper = document.createElement('div');
    wrapper.className = 'link-builder-layout';
    linkForm.before(wrapper);
    wrapper.append(linkForm);

    const aside = document.createElement('aside');
    aside.className = 'link-summary-aside';

    const heading = document.createElement('h3');
    heading.textContent = 'خلاصهٔ لینک';
    aside.append(heading);

    const summary = $('[data-link-summary]');
    if (summary) aside.append(summary);

    const cancel = document.createElement('button');
    cancel.type = 'button';
    cancel.className = 'button secondary';
    cancel.textContent = 'بستن فرم';
    cancel.addEventListener('click', () => {
      if (linkForm.dataset.dirty === '1' && !confirm('فرم ذخیره نشده است. فعلاً بسته شود؟')) return;
      const createBox = $('.link-create');
      if (createBox) createBox.open = false;
    });

    aside.append(cancel);
    wrapper.append(aside);
  }

  /* ---------------------------------------------------------
     فیلدهای LTR و aria-label
     --------------------------------------------------------- */

  $$('input[name*="phone"], input[name*="token"], input[name="username"], input[name*="url"], input[name*="card_number"], input[name*="public_key"], input[name*="code"]').forEach(input => {
    input.dir = 'ltr';
  });

  $$('input, select, textarea').forEach((field, index) => {
    if (!field.id) field.id = `field-${index}`;

    if (!field.labels?.length && !field.getAttribute('aria-label')) {
      field.setAttribute('aria-label', field.placeholder || field.name || 'ورودی');
    }
  });

  /* ---------------------------------------------------------
     پیش‌نمایش ویرایشگر محتوا
     --------------------------------------------------------- */

  $$('.content-editor').forEach(editor => {
    const form = $('form', editor);
    const input = $('textarea', form);
    const preview = $('.preview-box', editor);

    if (!form || !input || !preview) return;

    if (!form.closest('.editor-layout')) {
      const layout = document.createElement('div');
      layout.className = 'editor-layout';
      form.before(layout);
      layout.append(form, preview);
      preview.classList.add('preview-phone');

      const modes = document.createElement('div');
      modes.className = 'editor-mode';

      ['ویرایش', 'پیش‌نمایش'].forEach((text, index) => {
        const button = document.createElement('button');
        button.className = 'button secondary';
        button.type = 'button';
        button.textContent = text;
        button.addEventListener('click', () => {
          layout.classList.toggle('is-preview', Boolean(index));
        });
        modes.append(button);
      });

      layout.before(modes);
    }

    const update = () => {
      preview.textContent = input.value;
    };

    input.addEventListener('input', update);
    update();
  });

  /* ---------------------------------------------------------
     رسیدها: دکمهٔ بارگیری مجدد در خطا
     --------------------------------------------------------- */

  $$('img.receipt-preview, img.receipt-thumb').forEach(image => {
    image.addEventListener('error', () => {
      if (image.nextElementSibling?.dataset.retryImage) return;

      const retry = document.createElement('button');
      retry.type = 'button';
      retry.className = 'button secondary';
      retry.dataset.retryImage = '1';
      retry.textContent = 'بارگیری مجدد رسید';

      retry.addEventListener('click', event => {
        event.preventDefault();
        const url = new URL(image.src);
        url.searchParams.set('retry', Date.now());
        image.src = url.toString();
        retry.remove();
      });

      image.after(retry);
    });
  });

  /* ---------------------------------------------------------
     قالب‌بندی عدد و تاریخ
     --------------------------------------------------------- */

  $$('[data-number]').forEach(node => {
    const value = Number(node.dataset.number);
    if (Number.isFinite(value)) node.textContent = fa.format(value);
  });

  $$('[data-date]').forEach(node => {
    const raw = node.dataset.date;
    const text = formatDateTime(raw);

    if (text) {
      node.textContent = text;
      node.title = raw;
    }
  });

  /* ---------------------------------------------------------
     رفتارهای صفحه‌های خاص قدیمی
     --------------------------------------------------------- */

  $$('[data-order-id]').forEach(link => {
    link.addEventListener('click', event => {
      if (matchMedia('(max-width: 767px)').matches) {
        event.preventDefault();
        location.assign(`/admin/orders/${encodeURIComponent(link.dataset.orderId)}`);
      }
    });
  });

  const contactForm = $('#bot-contact form');

  if (contactForm && !contactForm.nextElementSibling?.classList.contains('preview-phone')) {
    const preview = document.createElement('div');
    preview.className = 'preview-phone';
    preview.setAttribute('aria-label', 'پیش‌نمایش اطلاعات مشاور');
    contactForm.after(preview);

    const update = () => {
      preview.replaceChildren();

      const title = document.createElement('b');
      title.textContent = `دستیار هوشمند ${contactForm.elements.advisor_name?.value || 'مشاور'}`;

      const body = document.createElement('p');
      body.textContent = 'خوش آمدید. برای جست‌وجوی ملک همراه شما هستم.';

      const phone = document.createElement('bdi');
      phone.textContent = contactForm.elements.advisor_phone?.value || '';

      preview.append(title, body, phone);
    };

    contactForm.addEventListener('input', update);
    update();
  }

  const planForm = $('#plan-form form');

  if (planForm && !planForm.previousElementSibling?.classList.contains('plan-live-preview')) {
    const output = document.createElement('output');
    output.className = 'plan-live-preview';
    output.setAttribute('aria-live', 'polite');
    planForm.before(output);

    const update = () => {
      const durationValue = Number(planForm.elements.duration_value?.value || 0);
      const durationUnit = planForm.elements.duration_unit?.value === 'month' ? 'ماهه' : 'روزه';
      const price = Number(planForm.elements.price?.value || 0);
      output.textContent = `${fa.format(durationValue)} ${durationUnit} — ${fa.format(price)} تومان`;
    };

    planForm.addEventListener('input', update);
    $$('[data-edit-plan]').forEach(button => button.addEventListener('click', update));
    update();
  }
})();