(() => {
  const root = document.querySelector('#miniapp');
  const feature = document.body.dataset.feature;
  const webApp = window.Bale?.WebApp;
  const state = {screen:'home', mode:'codes', linkTab:'create', linkMode:'codes', editingLinkId:'', editingLinkVersion:0, editingLinkTitle:'', linkCodes:'', data:null, selection:null, confirmation:'', intro:'', conclusion:'', filters:{}, destinations:[], schedule:{schedule_type:'one_time'}};
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const fa = value => String(value ?? '').replace(/[0-9]/g, c => '۰۱۲۳۴۵۶۷۸۹'[c]);
  const digits = value => String(value ?? '').replace(/[۰-۹]/g, c => '۰۱۲۳۴۵۶۷۸۹'.indexOf(c)).replace(/[٠-٩]/g, c => '٠١٢٣٤٥٦٧٨٩'.indexOf(c));
  const csrf = () => document.cookie.split('; ').find(x => x.startsWith('advisor24_miniapp_csrf='))?.split('=')[1] || '';
  async function diagnosticTransport(rawInitData) {
    const nonce = document.body.dataset.diagnosticTransportNonce || '';
    if (!nonce) return {};
    if (!globalThis.crypto?.subtle || typeof TextEncoder === 'undefined') return {diagnostic_error_code:'crypto_unavailable'};
    try {
      const encoder = new TextEncoder();
      const key = await crypto.subtle.importKey('raw', encoder.encode(nonce), {name:'HMAC', hash:'SHA-256'}, false, ['sign']);
      const signature = await crypto.subtle.sign('HMAC', key, encoder.encode(rawInitData));
      return {diagnostic_transport_fingerprint:[...new Uint8Array(signature)].map(x => x.toString(16).padStart(2, '0')).join('')};
    } catch (_) {
      return {diagnostic_error_code:'fingerprint_failed'};
    }
  }
  const REQUEST_TIMEOUT_MS = 10000;
  let phase = 'INITIALIZING';
  let readyCalled = false;
  let authAttempted = false;
  let sessionEstablished = false;
  class ApiError extends Error { constructor(message, status = 0, code = 'request_failed') { super(message); this.name = 'ApiError'; this.status = status; this.code = code; } }
  const setPhase = value => { phase = value; root.dataset.phase = value; };
  const errorText = e => {
    if (e?.status === 408 || e?.code === 'timeout') return 'ارتباط با سرویس زمان‌بر شد؛ اتصال اینترنت را بررسی و دوباره تلاش کنید.';
    if (e?.status === 403) return 'دسترسی این بخش برای حساب شما تأیید نشد.';
    if (e?.status === 429) return 'درخواست‌ها موقتاً بیش از حد مجاز است؛ چند لحظه بعد دوباره تلاش کنید.';
    if (e?.status >= 500) return 'سرویس موقتاً در دسترس نیست؛ چند لحظه بعد دوباره تلاش کنید.';
    if (e?.status === 401) return e.message || 'هویت یا نشست منقضی شده است؛ از دکمهٔ جدید مدیریت در گفت‌وگوی همان بات وارد شوید.';
    return e?.message || 'درخواست انجام نشد؛ دوباره تلاش کنید.';
  };
  const clearLaunch = () => { history.replaceState(null, '', location.pathname); document.body.dataset.launch = ''; };
  function readyOnce() { if (readyCalled) return; readyCalled = true; try { webApp?.expand?.(); webApp?.ready?.(); } catch (_) {} }
  let sessionToken = '';
  const authHeader = () => sessionToken ? {'Authorization':'Bearer ' + sessionToken} : {};
  async function api(url, options = {}) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
    let response;
    try {
      response = await fetch(url, {credentials:'same-origin', cache:'no-store', ...options, signal:controller.signal,
        headers:{'Content-Type':'application/json', ...authHeader(), ...(options.headers || {})}});
    } catch (error) {
      if (error?.name === 'AbortError') throw new ApiError('درخواست زمان‌بر شد.', 408, 'timeout');
      throw new ApiError('ارتباط با سرویس برقرار نشد.', 0, 'network_error');
    } finally { clearTimeout(timer); }
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new ApiError(typeof data.detail === 'string' ? data.detail : 'درخواست انجام نشد.', response.status);
    return data;
  }
  const post = (url, body) => api(url, {method:'POST', body:JSON.stringify({...body, csrf_token:csrf()})});
  const put = (url, body) => api(url, {method:'PUT', body:JSON.stringify({...body, csrf_token:csrf()})});
  const field = (label, input, help = '') => `<label class="field"><span>${esc(label)}</span>${input}${help ? `<small class="helper">${esc(help)}</small>` : ''}</label>`;
  const actions = (primary, action, secondary = '', secondaryLabel = 'بازگشت') => `<div class="actions">${secondary ? `<button class="secondary" data-action="${secondary}">${secondaryLabel}</button>` : ''}<button class="primary" data-action="${action}">${primary}</button></div>`;
  const header = (title, back = true) => `<header class="appbar">${back ? '<button class="back" aria-label="بازگشت" data-action="back">→</button>' : ''}<h1>${esc(title)}</h1></header>`;
  const notice = (text, kind = '') => text ? `<div class="notice ${kind}" role="status">${esc(text)}</div>` : '';
  const progress = n => `<div class="step" aria-label="مرحله ${fa(n)} از چهار">${[1,2,3,4].map(x => `<i class="${x <= n ? 'on' : ''}"></i>`).join('')}</div>`;
  function renderFailure(error) {
    const denied = error?.status === 403;
    setPhase(denied ? 'ACCESS_DENIED' : 'RECOVERABLE_ERROR');
    const canRetrySession = !document.body.dataset.launch && (!authAttempted || sessionEstablished);
    root.innerHTML = `${header('دسترسی به مینی‌اپ', false)}${notice(errorText(error), 'error')}<div class="empty">${denied ? 'اگر فکر می‌کنید این دسترسی اشتباه است، با مدیر سامانه تماس بگیرید.' : 'برای هویت تازه، مینی‌اپ را از دکمهٔ جدید مدیریت در گفت‌وگوی خصوصی همان بات در بله باز کنید.'}</div>${canRetrySession ? '<button class="primary" id="miniapp-retry" type="button">تلاش دوباره</button>' : ''}`;
    root.querySelector('#miniapp-retry')?.addEventListener('click', () => boot());
  }
  async function boot() {
    readyOnce();
    const activeLaunch = document.body.dataset.launch || '';
    try {
      setPhase('INITIALIZING');
      if (activeLaunch) {
        if (authAttempted) throw new ApiError('این پیوند فقط یک‌بار مصرف است؛ از دکمهٔ جدید مدیریت وارد شوید.', 401, 'launch_replay');
        authAttempted = true;
        setPhase('AUTHENTICATING');
        const rawInitData = webApp?.initData || '';
        const transportDiagnostic = await diagnosticTransport(rawInitData);
        const sessionResponse = await api('/api/miniapp/session', {method:'POST', body:JSON.stringify({
          feature, launch:activeLaunch, init_data:rawInitData, ...transportDiagnostic,
        })});
        sessionToken = sessionResponse.session_token || '';
        sessionEstablished = true;
        clearLaunch();
      }
      setPhase('LOADING_DATA');
      state.data = await api(`/api/miniapp/${feature}/bootstrap`);
      setPhase('READY');
      render();
    } catch (error) {
      if (activeLaunch) clearLaunch();
      renderFailure(error);
    }
  }
  function render() { root.innerHTML = feature === 'publishing' ? renderPublishing() : renderLinks(); if (state.data?.platform_admin) { const nav=document.createElement('nav'); const link=document.createElement('a'); link.href='/miniapp/central'; link.textContent='بازگشت به مدیریت مرکزی'; nav.append(link); root.querySelector('.appbar')?.after(nav); } bind(); }
  function renderPublishing() {
    if (state.screen === 'success') return `${header('برنامه ثبت شد', false)}<div class="success"><div class="mark">✓</div><h2>برنامهٔ انتشار ذخیره شد</h2><p class="muted">شناسه: ${esc(state.createdJob?.id)} · وضعیت: ${esc(state.createdJob?.status)}</p></div>${actions('بازگشت به خانه', 'home')}`;
    if (state.screen === 'campaigns') return `${header('برنامه‌های من')}${renderJobs()}${actions('بازگشت', 'home')}`;
    if (state.screen === 'home') return `${header('ارسال زمان‌دار', false)}<p class="subtitle">آگهی‌ها را انتخاب و برای مقصد تأییدشده برنامه‌ریزی کنید.</p><div class="card"><h2>انتخاب ورودی</h2><div class="mode-grid"><button class="mode ${state.mode === 'codes' ? 'active' : ''}" data-mode="codes">با کد آگهی</button><button class="mode ${state.mode === 'filters' ? 'active' : ''}" data-mode="filters">با فیلتر</button><button class="mode ${state.mode === 'link' ? 'active' : ''}" data-mode="link">با لینک</button></div></div>${state.data.access_reason ? notice(state.data.access_reason, 'error') : ''}${actions('شروع انتخاب', 'start-select', 'campaigns', 'برنامه‌های من')}`;
    if (state.screen === 'select') return `${header('انتخاب آگهی‌ها')}${progress(1)}<p class="subtitle">اطلاعات واردشده در بازگشت حفظ می‌شود.</p>${selectionForm()}${actions('بررسی آگهی‌ها', 'select')}`;
    if (state.screen === 'review') return `${header('بازبینی انتخاب')}${progress(2)}${reviewCard()}${actions('ادامه', 'destination', 'select')}`;
    if (state.screen === 'destination') return `${header('مقصد انتشار')}${progress(3)}<p class="subtitle">فقط مقصدهای تأییدشده و مجاز نمایش داده می‌شوند.</p>${destinationCard()}${actions('ادامه', 'schedule', 'review')}`;
    if (state.screen === 'schedule') return `${header('زمان‌بندی')}${progress(4)}${scheduleForm()}${actions('ثبت برنامه', 'create-job', 'destination')}`;
    return '';
  }
  function optionSelect(id, options, multiple = false, selected = []) { const chosen = new Set(selected.map(String)); return `<select id="${id}" ${multiple ? 'multiple' : ''}>${options.map(x => `<option value="${esc(x.value)}" ${chosen.has(String(x.value)) ? 'selected' : ''}>${esc(x.label)}</option>`).join('')}</select>`; }
  function selectionForm() {
    if (state.mode === 'codes') return field('کد آگهی‌ها', `<textarea id="codes" placeholder="مثلاً ۱۲۳۴، ۱۲۳۵\n۱۲۳۶">${esc(state.codes || '')}</textarea>`, 'کدها را با فاصله، ویرگول یا خط جدید جدا کنید. حداکثر ۱۰۰ آگهی.');
    if (state.mode === 'link') return field('لینک آگهی‌ها', `<input id="saved_link" class="ltr" inputmode="url" placeholder="https://ble.ir/..." value="${esc(state.saved_link || '')}">`, 'فقط لینک ذخیره‌شدهٔ Advisor24 برای همین بات پذیرفته می‌شود.');
    const o = state.data.filter_options || {}, f = state.filters, bool = (id, label) => field(label, `<select id="${id}"><option value="">مهم نیست</option><option value="true" ${f[id] ? 'selected' : ''}>دارد</option></select>`);
    return `<div class="grid">${field('نوع معامله', optionSelect('trade', [{value:'',label:'همه'}, ...(o.trades || [])], false, [f.trade]))}${field('نوع ملک', optionSelect('ptype', [{value:'',label:'همه'}, ...(o.property_types || [])], false, [f.ptype]))}</div>${field('منطقه', optionSelect('area_ids', o.areas || [], true, f.area_ids || []), 'برای چند منطقه، انتخاب چندتایی انجام دهید.')}${field('نوع سند', optionSelect('deed_types', o.deed_types || [], true, f.deed_types || []))}<div class="grid">${bool('elevator','آسانسور')}${bool('parking','پارکینگ')}</div><details class="card"><summary>فیلترهای بیشتر</summary><div class="grid">${field('حداقل قیمت', `<input id="price_min" inputmode="decimal" value="${esc(f.price_min || '')}">`)}${field('حداکثر قیمت', `<input id="price_max" inputmode="decimal" value="${esc(f.price_max || '')}">`)}${field('حداقل متراژ', `<input id="space_min" inputmode="decimal" value="${esc(f.space_min || '')}">`)}${field('حداکثر متراژ', `<input id="space_max" inputmode="decimal" value="${esc(f.space_max || '')}">`)}${field('حداقل اتاق', `<input id="rooms_min" inputmode="numeric" value="${esc(f.rooms_min || '')}">`)}${field('حداکثر اتاق', `<input id="rooms_max" inputmode="numeric" value="${esc(f.rooms_max || '')}">`)}</div></details>${field('تعداد آگهی', `<input id="limit" type="number" min="1" max="100" value="${esc(state.limit || 20)}">`)}`;
  }
  function collectFilters(prefix = '') { const out = {}, ids = ['trade','ptype','price_min','price_max','space_min','space_max','rooms_min','rooms_max','limit']; ids.forEach(id => { const el = document.querySelector(`#${prefix}${id}`); if (el?.value) out[id] = ['price_min','price_max','space_min','space_max','rooms_min','rooms_max','limit'].includes(id) ? Number(digits(el.value)) : el.value; }); ['area_ids','deed_types'].forEach(id => { const el = document.querySelector(`#${prefix}${id}`); if (el) out[id] = [...el.selectedOptions].map(x => x.value); }); ['elevator','parking','warehouse','installation','luxury','ocasion','urgent'].forEach(id => { if (document.querySelector(`#${prefix}${id}`)?.value === 'true') out[id] = true; }); return out; }
  function reviewCard() { const s = state.selection || {}, props = s.properties || []; return `<div class="summary"><strong>${fa(s.selected_count || 0)} آگهی انتخاب شد</strong>${(s.missing_codes || []).length ? notice(`کدهای ناموجود: ${s.missing_codes.join('، ')}`, 'error') : ''}${props.slice(0,5).map(p => `<div class="property"><b>${esc(p.code)}</b><span>${esc(p.area_name || p.area || '—')}</span></div>`).join('')}${props.length > 5 ? `<p class="muted">${fa(props.length - 5)} آگهی دیگر…</p>` : ''}</div>${field('متن آغازین (اختیاری)', `<textarea id="intro">${esc(state.intro)}</textarea>`)}${field('متن پایانی (اختیاری)', `<textarea id="conclusion">${esc(state.conclusion)}</textarea>`)}`; }
  function destinationCard() { const rows = state.data.destinations || []; if (!rows.length) return notice('هیچ مقصد تأییدشده‌ای برای این بات وجود ندارد. ابتدا از مدیریت مقصدها استفاده کنید.', 'error'); return `<div class="list">${rows.map(r => `<label class="card check"><input type="checkbox" value="${esc(r.id)}" ${state.destinations.includes(String(r.id)) ? 'checked' : ''}><span><b>${esc(r.title || r.display_name || 'مقصد')}</b><br><small class="muted">${esc(r.type_label || r.destination_type || 'مقصد')} · تأییدشده</small></span></label>`).join('')}</div>`; }
  function scheduleForm() { const s = state.schedule; return `${field('نوع تکرار', `<select id="schedule_type"><option value="one_time" ${s.schedule_type === 'one_time' ? 'selected' : ''}>یک‌بار</option><option value="daily" ${s.schedule_type === 'daily' ? 'selected' : ''}>روزانه</option><option value="weekly" ${s.schedule_type === 'weekly' ? 'selected' : ''}>هفتگی</option></select>`)}${s.schedule_type === 'one_time' ? field('تاریخ و ساعت تهران', '<input id="scheduled_at" type="datetime-local">') : field('ساعت تهران', '<input id="local_time" type="time" value="09:00">')}${s.schedule_type === 'weekly' ? field('روزهای هفته', '<select id="weekdays" multiple><option value="0">دوشنبه</option><option value="1">سه‌شنبه</option><option value="2">چهارشنبه</option><option value="3">پنج‌شنبه</option><option value="4">جمعه</option><option value="5">شنبه</option><option value="6">یکشنبه</option></select>') : ''}${field('فاصلهٔ ارسال', '<select id="interval_seconds"><option value="0">پشت سر هم</option><option value="120">۲ دقیقه</option><option value="300">۵ دقیقه</option><option value="600">۱۰ دقیقه</option></select>', 'منطقهٔ زمانی: Asia/Tehran')}`; }
  function renderJobs() { const jobs = state.data.jobs || []; return `<div class="list">${jobs.length ? jobs.map(j => `<div class="card"><h3>برنامهٔ ${esc(j.id)}</h3><p class="muted">${fa(j.property_count || 0)} آگهی · ${esc(j.schedule_type)} · ${esc(j.next_run_at || '—')}</p><p class="muted">وضعیت: ${esc(j.status)}</p><div class="grid">${['scheduled','running'].includes(j.status) ? `<button class="secondary" data-job="pause" data-id="${j.id}" data-version="${j.version}">توقف</button>` : ''}${['paused','partial_failure'].includes(j.status) ? `<button class="secondary" data-job="resume" data-id="${j.id}" data-version="${j.version}">ادامه</button>` : ''}${!['completed','cancelled'].includes(j.status) ? `<button class="danger" data-job="cancel" data-id="${j.id}" data-version="${j.version}">لغو</button>` : ''}</div></div>`).join('') : '<div class="empty">برنامه‌ای ثبت نشده است.</div>'}</div>`; }
  function linkFilterForm() { const o = state.data.options || {}; const select = (id, options, multiple = false) => optionSelect(id, options, multiple); return `${field('نوع معامله', select('link_trade', [{value:'',label:'همه'}, ...(o.trades || [])]))}${field('نوع ملک', select('link_ptype', [{value:'',label:'همه'}, ...(o.property_types || [])]))}${field('منطقه', select('link_area_ids', o.areas || [], true))}${field('نوع سند', select('link_deed_types', o.deed_types || [], true))}<div class="grid">${field('حداقل قیمت','<input id="link_price_min" inputmode="decimal">')}${field('حداکثر قیمت','<input id="link_price_max" inputmode="decimal">')}${field('حداقل متراژ','<input id="link_space_min" inputmode="decimal">')}${field('حداکثر متراژ','<input id="link_space_max" inputmode="decimal">')}${field('حداقل اتاق','<input id="link_rooms_min" inputmode="numeric">')}${field('حداکثر اتاق','<input id="link_rooms_max" inputmode="numeric">')}</div><div class="grid">${field('آسانسور','<select id="link_elevator"><option value="">مهم نیست</option><option value="true">دارد</option></select>')}${field('پارکینگ','<select id="link_parking"><option value="">مهم نیست</option><option value="true">دارد</option></select>')}</div>`; }
  function renderLinks() {
    if (state.screen === 'link-success') return `${header('لینک ذخیره شد', false)}<div class="success"><div class="mark">✓</div><h2>لینک با موفقیت ذخیره شد</h2><p class="ltr">${esc(state.createdLink?.url)}</p><button class="secondary" data-copy="${esc(state.createdLink?.url)}">کپی لینک</button></div>${actions('ساخت لینک جدید','home')}`;
    const links = state.data.links || [];
    if (state.linkTab === 'mine') return `${header('لینک‌های من', false)}<div class="tabs"><button data-linktab="create">ساخت لینک جدید</button><button class="active" data-linktab="mine">لینک‌های من</button></div><div class="list">${links.length ? links.map(l => `<div class="card"><h3>${esc(l.title)}</h3><p class="muted">${esc(l.short_id)} · ${l.is_active ? 'فعال' : 'غیرفعال'} · ${fa(l.preparation?.result_count || 0)} آگهی · نسخه ${fa(l.content_version || 1)}</p><p class="ltr muted">${esc(l.url)}</p><p class="muted">ساخت: ${esc(l.created_at || '—')} · ویرایش: ${esc(l.updated_at || '—')}</p><div class="grid">${l.is_active && l.filters?.mode === 'codes' ? `<button class="secondary" data-edit-link="${esc(l.short_id)}">ویرایش</button>` : ''}${l.is_active ? `<button class="danger" data-disable-link="${esc(l.short_id)}">غیرفعال‌سازی</button>` : ''}</div></div>`).join('') : '<div class="empty">لینکی ثبت نشده است.</div>'}</div>${actions('بازگشت','home')}`;
    const body = state.linkMode === 'codes' ? field('کد آگهی‌ها', `<textarea id="link_codes" placeholder="کدها را وارد کنید">${esc(state.linkCodes || '')}</textarea>`, 'ترتیب حفظ و موارد تکراری حذف می‌شوند.') : linkFilterForm();
    const maxCodes = state.data.options?.code_links_max_codes || 5000;
    const isEditing = Boolean(state.editingLinkId);
    return `${header(isEditing ? 'ویرایش لینک ثابت' : 'لینک‌ساز', false)}<div class="tabs"><button class="active" data-linktab="create">${isEditing ? 'ویرایش لینک' : 'ساخت لینک جدید'}</button><button data-linktab="mine">لینک‌های من</button></div><div class="card"><div class="mode-grid"><button class="mode ${state.linkMode === 'codes' ? 'active' : ''}" data-linkmode="codes">با کد</button><button class="mode ${state.linkMode === 'filters' ? 'active' : ''}" data-linkmode="filters">با فیلتر</button></div>${field('عنوان لینک',`<input id="link_title" maxlength="200" value="${esc(state.editingLinkTitle || '')}" placeholder="مثلاً فایل مناسب مشتری">`)}${state.linkMode === 'codes' ? `<small class="helper">حداکثر ${fa(maxCodes)} کد یکتا برای این بات</small>` : ''}${body}</div>${actions(isEditing ? 'ذخیره تغییرات' : 'ساخت و ذخیره لینک','create-link','home')}`;
  }
  async function selectProperties() { const selection = state.mode === 'codes' ? {mode:'codes',codes:[document.querySelector('#codes')?.value || ''],limit:100} : state.mode === 'link' ? {mode:'saved',saved_link:document.querySelector('#saved_link')?.value || '',limit:100} : {mode:'filters',filters:collectFilters(),limit:Number(document.querySelector('#limit')?.value || 20)}; if (state.mode === 'filters') state.filters = selection.filters; try { const result = await post('/api/miniapp/publishing/select',{selection,intro_text:state.intro,conclusion_text:state.conclusion}); state.selection=result.selection; state.confirmation=result.confirmation; state.screen='review'; render(); } catch (e) {showError(errorText(e));} }
  async function createJob() { const type = document.querySelector('#schedule_type')?.value || 'one_time', payload = {selection_confirmation:state.confirmation,destination_ids:state.destinations,intro_text:state.intro,conclusion_text:state.conclusion,schedule_type:type,interval_seconds:Number(document.querySelector('#interval_seconds')?.value || 0)}; if (type === 'one_time') payload.scheduled_at = document.querySelector('#scheduled_at')?.value || ''; else {payload.local_time=document.querySelector('#local_time')?.value || ''; payload.weekdays=[...(document.querySelector('#weekdays')?.selectedOptions || [])].map(x => Number(x.value));} const result=await post('/api/miniapp/publishing/jobs',payload); state.createdJob=result.job; state.screen='success'; render(); }
  async function createLink() { const payload={title:document.querySelector('#link_title')?.value || '',mode:state.linkMode}; if (state.linkMode === 'codes') { const tokens=digits(document.querySelector('#link_codes')?.value || '').split(/[\s,،;؛]+/).map(x => x.trim()).filter(Boolean); const invalid=tokens.filter(x => !/^(?:[0-9]{1,32}|TEST-[0-9]{1,32})$/.test(x)); const unique=[...new Set(tokens)]; const maxCodes=Number(state.data?.options?.code_links_max_codes || 5000); if (invalid.length) { showError(`کدهای نامعتبر: ${invalid.slice(0,10).join('، ')}`); return; } if (!unique.length) { showError('حداقل یک کد آگهی وارد کنید.'); return; } if (unique.length > maxCodes) { showError(`حداکثر ${fa(maxCodes)} کد یکتا برای این بات مجاز است.`); return; } payload.codes=[unique.join('\n')]; } else {payload.trade=document.querySelector('#link_trade')?.value || null; payload.ptype=document.querySelector('#link_ptype')?.value || null; ['area_ids','deed_types'].forEach(id => {payload[id]=[...(document.querySelector(`#link_${id}`)?.selectedOptions || [])].map(x => x.value);}); ['price_min','price_max','space_min','space_max','rooms_min','rooms_max'].forEach(k => {const v=document.querySelector(`#link_${k}`)?.value; if(v) payload[k]=Number(digits(v));}); ['elevator','parking'].forEach(k => {if(document.querySelector(`#link_${k}`)?.value === 'true') payload[k]=true;});} if (state.editingLinkId) payload.version=state.editingLinkVersion; try {const result=state.editingLinkId ? await put(`/api/miniapp/links/${encodeURIComponent(state.editingLinkId)}`,payload) : await post('/api/miniapp/links',payload); state.createdLink=result.link; state.data.links=[result.link,...(state.data.links || []).filter(x => x.short_id !== result.link.short_id)]; state.editingLinkId=''; state.editingLinkVersion=0; state.editingLinkTitle=''; state.linkCodes=''; state.screen='link-success'; render();} catch(e) {showError(errorText(e));} }
  function editLink(id) { const link=(state.data.links || []).find(x => x.short_id === id); if (!link || link.filters?.mode !== 'codes') return; state.editingLinkId=id; state.editingLinkVersion=Number(link.content_version || 1); state.editingLinkTitle=link.title || ''; state.linkCodes=(link.filters.codes || []).join('\n'); state.linkTab='create'; state.linkMode='codes'; state.screen='home'; render(); }
  async function jobAction(button) {try {const result=await post(`/api/miniapp/publishing/jobs/${button.dataset.id}/action`,{action:button.dataset.job,version:Number(button.dataset.version)}); state.data.jobs=state.data.jobs.map(j => j.id === result.job.id ? result.job : j); render();} catch(e) {showError(errorText(e));}}
  async function disableLink(id) {try {await post(`/api/miniapp/links/${encodeURIComponent(id)}/disable`,{}); state.data.links=state.data.links.map(x => x.short_id === id ? {...x,is_active:false} : x); render();} catch(e) {showError(errorText(e));}}
  function showError(text) {root.querySelector('.notice.error')?.remove(); root.querySelector('.appbar')?.insertAdjacentHTML('afterend',notice(text,'error'));}
  function bind() {root.querySelectorAll('[data-mode]').forEach(b => b.onclick=() => {state.mode=b.dataset.mode;render();}); root.querySelectorAll('[data-action]').forEach(b => b.onclick=() => action(b.dataset.action)); root.querySelectorAll('[data-linktab]').forEach(b => b.onclick=() => {state.linkTab=b.dataset.linktab;render();}); root.querySelectorAll('[data-linkmode]').forEach(b => b.onclick=() => {state.linkMode=b.dataset.linkmode;render();}); root.querySelectorAll('[data-copy]').forEach(b => b.onclick=() => navigator.clipboard?.writeText(b.dataset.copy)); root.querySelectorAll('[data-job]').forEach(b => b.onclick=() => jobAction(b)); root.querySelectorAll('[data-disable-link]').forEach(b => b.onclick=() => disableLink(b.dataset.disableLink)); root.querySelectorAll('[data-edit-link]').forEach(b => b.onclick=() => editLink(b.dataset.editLink)); root.querySelector('#schedule_type')?.addEventListener('change', e => {state.schedule.schedule_type=e.target.value;render();});}
  async function action(name) {try {if(name === 'home'){state.screen='home';state.linkTab='create';state.editingLinkId='';state.editingLinkVersion=0;state.editingLinkTitle='';state.linkCodes='';render();return;} if(name === 'back'){state.screen=({select:'home',review:'select',destination:'review',schedule:'destination'})[state.screen] || 'home';render();return;} if(name === 'start-select'){state.screen='select';render();return;} if(name === 'campaigns'){state.screen='campaigns';render();return;} if(name === 'select'){await selectProperties();return;} if(name === 'destination'){state.intro=document.querySelector('#intro')?.value ?? state.intro;state.conclusion=document.querySelector('#conclusion')?.value ?? state.conclusion;state.screen='destination';render();return;} if(name === 'schedule'){state.destinations=[...root.querySelectorAll('.check input:checked')].map(x => x.value);state.screen='schedule';render();return;} if(name === 'create-job'){await createJob();return;} if(name === 'create-link') await createLink();} catch(e) {showError(errorText(e));}}
  boot();
})();
