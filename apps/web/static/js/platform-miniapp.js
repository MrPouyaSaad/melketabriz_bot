(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const root = $('central-app');
  if (!root) return;
  const manager = $('management-app');
  const modules = ['admins','destinations','links','publishing','analytics','requests','settings'];
  manager.querySelectorAll('.management-grid > section').forEach((section, index) => { section.id = `central-module-${modules[index]}`; });
  const webApp = window.Bale?.WebApp;
  const csrf = () => decodeURIComponent(document.cookie.split('; ').find(x => x.startsWith('advisor24_miniapp_csrf='))?.split('=')[1] || '');
  let page = 1, query = '', selected = '', inventoryVersion = 0, tenantVersion = 0;
  let authenticated = false;
  let readyCalled = false, authAttempted = false, sessionEstablished = false;
  let phase = 'INITIALIZING';
  const REQUEST_TIMEOUT_MS = 10000;
  let logPage = 1, logQuery = '', logVersion = 0;
  const status = message => { $('central-status').textContent = message; };
  const setPhase = value => { phase = value; root.dataset.phase = value; };
  const text = (tag, value) => { const node = document.createElement(tag); node.textContent = String(value ?? '—'); return node; };
  class ApiError extends Error { constructor(message, statusCode = 0, code = 'request_failed') { super(message); this.status = statusCode; this.code = code; } }
  const errorText = error => {
    if (error?.status === 408 || error?.code === 'timeout') return 'ارتباط با سرویس زمان‌بر شد؛ اتصال اینترنت را بررسی و دوباره تلاش کنید.';
    if (error?.status === 403) return 'دسترسی مدیریت مرکزی برای این حساب تأیید نشد.';
    if (error?.status === 429) return 'درخواست‌ها موقتاً بیش از حد مجاز است؛ چند لحظه بعد دوباره تلاش کنید.';
    if (error?.status >= 500) return 'سرویس موقتاً در دسترس نیست؛ چند لحظه بعد دوباره تلاش کنید.';
    if (error?.status === 401) return error.message || 'نشست منقضی شده است؛ از دکمهٔ جدید مدیریت مرکزی در گفت‌وگوی خصوصی بات وارد شوید.';
    return error?.message || 'درخواست انجام نشد؛ دوباره تلاش کنید.';
  };
  const clearLaunch = () => { history.replaceState(null, '', location.pathname); document.body.dataset.launch = ''; };
  const readyOnce = () => { if (readyCalled) return; readyCalled = true; try { webApp?.expand?.(); webApp?.ready?.(); } catch (_) {} };
  async function api(path, data) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
    let response;
    try {
      response = await fetch(path, {credentials:'same-origin', cache:'no-store', signal:controller.signal,
        ...(data ? {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({...data, csrf_token:csrf()})} : {})});
    } catch (error) {
      if (error?.name === 'AbortError') throw new ApiError('درخواست زمان‌بر شد.', 408, 'timeout');
      throw new ApiError('ارتباط با سرویس برقرار نشد.', 0, 'network_error');
    } finally { clearTimeout(timer); }
    const value = await response.json().catch(() => ({}));
    if (!response.ok) {
      if (response.status === 401 || response.status === 403) {
        authenticated = false;
        selected = '';
        tenantVersion++;
        inventoryVersion++;
        manager.dispatchEvent(new Event('management:reset'));
        $('central-selector').hidden = true;
        $('central-tenant').hidden = true;
      }
      throw new ApiError(typeof value.detail === 'string' ? value.detail : 'درخواست انجام نشد.', response.status);
    }
    return value;
  }
  async function inventory() {
    const version = ++inventoryVersion;
    status('در حال دریافت بات‌ها…');
    $('central-prev').disabled = true;
    $('central-next').disabled = true;
    const data = await api(`/api/miniapp/central/bots?${new URLSearchParams({q:query, page:String(page), page_size:'20'})}`);
    if (version !== inventoryVersion) return;
    authenticated = true;
    setPhase('READY');
    const bots = data.items || [];
    page = data.page;
    $('central-bots').replaceChildren();
    if (!bots.length) $('central-bots').append(text('p', 'باتی مطابق جستجو پیدا نشد.'));
    bots.forEach(bot => {
      const card = text('article', ''); card.className = 'central-bot';
      card.append(text('h3', bot.name || bot.bot_id));
      card.append(text('p', [bot.username ? `@${String(bot.username).replace(/^@/, '')}` : '',
        `شناسهٔ بات / مستأجر: ${bot.bot_id}`, `وضعیت: ${bot.status || 'نامشخص'}`,
        `اشتراک: ${bot.subscription || 'نامشخص'}`,
        bot.subscription_ends_at ? `پایان اشتراک: ${bot.subscription_ends_at}` : ''].filter(Boolean).join(' · ')));
      if (bot.features) {
        const names = {scheduled_channel_publishing:'ارسال زمان‌دار', link_builder:'لینک‌ساز',
          property_comparison:'مقایسهٔ دو ملک',property_pdf:'کاتالوگ PDF',property_favorites:'علاقه‌مندی‌ها',
          property_alerts:'هشدار ملک',property_analytics:'تحلیل ملک',property_qr:'کد QR ملک',
          story_builder:'ساخت استوری',golden_property_scoring:'امتیازدهی ملک طلایی'};
        card.append(text('p', `امکانات: ${Object.entries(bot.features).map(([key, enabled]) => `${names[key] || key}: ${enabled ? 'فعال' : 'غیرفعال'}`).join('، ')}`));
      }
      const open = text('button', 'مدیریت این بات'); open.type = 'button';
      open.onclick = () => selectBot(bot).catch(fail);
      card.append(open); $('central-bots').append(card);
    });
    $('central-page').textContent = `صفحهٔ ${page} · ${data.total ?? bots.length} بات`;
    $('central-prev').disabled = page <= 1;
    $('central-next').disabled = page >= data.pages;
    $('central-selector').hidden = false;
    status('بات موردنظر را انتخاب کنید.');
  }
  async function selectBot(bot) {
    const version = ++tenantVersion;
    selected = String(bot.bot_id);
    resetLogs();
    manager.dispatchEvent(new Event('management:reset'));
    $('central-tenant').hidden = true;
    status('در حال بررسی دسترسی بات انتخاب‌شده…');
    const data = await api(`/api/miniapp/central/tenant/${encodeURIComponent(selected)}`);
    if (version !== tenantVersion || !authenticated) return;
    inventoryVersion++;
    $('central-selector').hidden = true;
    const tenant = data.tenant;
    const option = text('option', tenant.display_name); option.value = tenant.bot_id;
    $('management-bot').replaceChildren(option);
    manager.dataset.csrf = csrf();
    $('central-tenant-name').textContent = `مدیریت بات: ${tenant.display_name || tenant.bot_id}`;
    $('central-tenant-meta').textContent = `شناسه: ${tenant.bot_id} · مستأجر: ${tenant.tenant_id} · وضعیت: ${tenant.status}`;
    $('central-tenant').hidden = false;
    $('central-tenant-name').focus();
    status('بات انتخاب‌شده در بالای فرم‌ها مشخص است.');
    manager.dispatchEvent(new CustomEvent('management:load', {detail:{snapshot:data}}));
  }
  function fail(error) {
    setPhase(error?.status === 403 ? 'ACCESS_DENIED' : 'RECOVERABLE_ERROR');
    status(errorText(error));
    $('central-retry').hidden = false;
  }
  function resetTenant() {
    selected = ''; tenantVersion++;
    resetLogs();
    $('management-bot').replaceChildren();
    manager.dispatchEvent(new Event('management:reset'));
    $('central-tenant').hidden = true;
    $('central-selector').hidden = false;
  }
  function resetLogs() {
    logPage = 1; logQuery = ''; logVersion++;
    $('central-logs-query').value = '';
    $('central-logs').replaceChildren();
    $('central-logs-status').textContent = '';
    $('central-logs-page').textContent = '';
    $('central-logs-prev').disabled = true;
    $('central-logs-next').disabled = true;
  }
  async function loadLogs() {
    if (!selected || !authenticated) return;
    const bot = selected, tenant = tenantVersion, version = ++logVersion;
    $('central-logs-status').textContent = 'در حال دریافت گزارش‌ها…';
    const data = await api(`/api/miniapp/central/tenant/${encodeURIComponent(bot)}/logs?${new URLSearchParams({q:logQuery,page:String(logPage)})}`);
    if (bot !== selected || tenant !== tenantVersion || version !== logVersion) return;
    $('central-logs').replaceChildren();
    data.items.forEach(entry => {
      const card = text('article', ''); card.className = 'central-bot';
      card.append(text('p', `${entry.timestamp} · ${entry.level} · ${entry.category}`));
      card.append(text('p', entry.message));
      if (entry.technical_detail) card.append(text('pre', entry.technical_detail));
      $('central-logs').append(card);
    });
    $('central-logs-status').textContent = data.items.length ? `${data.total} گزارش برای همین بات` : 'گزارشی مطابق جستجو پیدا نشد.';
    $('central-logs-page').textContent = `صفحهٔ ${logPage} از ${data.pages}`;
    $('central-logs-prev').disabled = logPage <= 1;
    $('central-logs-next').disabled = logPage >= data.pages;
  }
  $('central-logs-search').onsubmit = event => { event.preventDefault(); logPage=1; logQuery=$('central-logs-query').value.trim(); loadLogs().catch(fail); };
  $('central-logs-prev').onclick = () => { if (logPage>1) { logPage--; loadLogs().catch(fail); } };
  $('central-logs-next').onclick = () => { logPage++; loadLogs().catch(fail); };
  manager.addEventListener('management:error', event => {
    if ([401,403].includes(event.detail.status)) {
      resetTenant();
      // Recheck central authority before displaying any more tenant inventory.
      inventory().catch(fail);
    }
  });
  $('central-switch').onclick = () => { resetTenant(); inventory().catch(fail); };
  $('central-search').onsubmit = event => { event.preventDefault(); query = $('central-query').value.trim(); page = 1; inventory().catch(fail); };
  $('central-prev').onclick = () => { if (page > 1) { page--; inventory().catch(fail); } };
  $('central-next').onclick = () => { page++; inventory().catch(fail); };
  root.querySelectorAll('[data-launch-feature]').forEach(button => {
    button.onclick = async () => {
      const bot = selected, version = tenantVersion;
      if (!bot || !authenticated) return;
      button.disabled = true;
      try {
        const data = await api(`/api/miniapp/central/tenant/${encodeURIComponent(bot)}/launch`, {feature:button.dataset.launchFeature});
        if (bot !== selected || version !== tenantVersion) return;
        // Launches stay on this application's origin, preserving HttpOnly cookies.
        const url = new URL(data.url, location.origin);
        if (url.origin !== location.origin || !['/miniapp/links','/miniapp/publishing'].includes(url.pathname)) throw new Error('آدرس راه‌اندازی معتبر نیست.');
        location.assign(url.href);
      } catch (error) { fail(error); } finally { button.disabled = false; }
    };
  });
  async function boot() {
    $('central-retry').hidden = true;
    const activeLaunch = document.body.dataset.launch || '';
    try {
      readyOnce();
      setPhase('INITIALIZING');
      if (activeLaunch) {
        if (authAttempted) throw new ApiError('این پیوند فقط یک‌بار مصرف است؛ از دکمهٔ جدید مدیریت مرکزی وارد شوید.', 401, 'launch_replay');
        authAttempted = true;
        setPhase('AUTHENTICATING');
        await api('/api/miniapp/session', {feature:'central', launch:activeLaunch, init_data:webApp?.initData || ''});
        sessionEstablished = true;
        authenticated = true;
        clearLaunch();
      }
      setPhase('LOADING_DATA');
      await inventory();
    } catch (error) { if (activeLaunch) clearLaunch(); fail(error); }
  }
  $('central-retry').onclick = () => {
    $('central-retry').hidden = true;
    if (authenticated) { resetTenant(); inventory().catch(fail); }
    else if (sessionEstablished || (!authAttempted && !document.body.dataset.launch)) boot();
    else status('برای دریافت دسترسی تازه، از دکمهٔ مدیریت مرکزی در گفتگوی خصوصی بات دوباره وارد شوید.');
  };
  boot();
})();
