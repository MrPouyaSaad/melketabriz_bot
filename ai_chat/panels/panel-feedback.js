// Both role panels use the same response contract. Keep the active page's
// feedback separate from requests still finishing on other pages.
let toastTimer;
function toast(message, failed = /خطا|ناموفق|نشد|نیست|نامعتبر/.test(message)) {
  const box = $('toast');
  clearTimeout(toastTimer);
  box.setAttribute('role', failed ? 'alert' : 'status');
  box.dataset.type = failed ? 'error' : 'success';
  box.textContent = message;
  box.classList.add('show');
  toastTimer = setTimeout(() => box.classList.remove('show'), failed ? 6500 : 3500);
}

function debounce(fn, ms = 300) {
  let timer;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
}

function feedback(page, text, retry) {
  let box = page.querySelector(':scope > .request-state');
  if (!box) {
    box = document.createElement('div');
    box.className = 'request-state';
    page.prepend(box);
  }
  box.setAttribute('role', retry ? 'alert' : 'status');
  box.hidden = !text;
  box.textContent = text;
  if (retry) {
    // The panel reloads on its own (see `api`); only offer a manual retry
    // when the automatic retries are exhausted.
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn small ghost';
    button.textContent = 'بارگذاری دوباره';
    button.hidden = true;
    button.onclick = () => go(page.id.slice(5));
    box.append(button);
    box._retry = button;
  }
}


// Quick, silent retries for transient failures so the advisor never has to
// press "try again" by hand. Reads retry on network/5xx; writes retry once on
// a network error only (never on 4xx).
async function fetchWithRetry(path, opts, controller, write) {
  const attempts = write ? 2 : 3;
  let lastError;
  for (let i = 0; i < attempts; i += 1) {
    try {
      const r = await fetch(path, {...opts, headers:{...H,...opts.headers}, cache:'no-store', signal:controller.signal});
      if (!write && r.status >= 500 && i < attempts - 1) {
        await new Promise(res => setTimeout(res, 250 * (i + 1)));
        continue;
      }
      return r;
    } catch (error) {
      lastError = error;
      if (controller.signal.aborted || i === attempts - 1) throw error;
      await new Promise(res => setTimeout(res, 250 * (i + 1)));
    }
  }
  throw lastError;
}

const reads = new Map();
const writes = new Set();
const lastLists = new Map();
let filtering = false;
function applyListFilter(key) {
  filtering = true;
  try { openPanelPage(key); } finally { filtering = false; }
}
const superseded = {r:null, d:null};
async function api(path, opts = {}) {
  const page = document.querySelector('.page.active');
  const write = (opts.method || 'GET') !== 'GET';
  const key = page.id + ':' + path.split('?')[0];
  const localList = !write && !path.includes('?') && /\/sections\/(customers|visits|ads|demands|conversations|tasks)$/.test(path);
  if (localList && filtering && lastLists.has(path) && !reads.has(key)) return lastLists.get(path);
  if (write) lastLists.clear();
  if (localList) lastLists.delete(path);
  const controller = new AbortController();
  const button = write && document.activeElement?.closest('button');
  if (write) {
    if (writes.has(path)) return {r:{ok:false,status:409},d:{detail:'درخواست در حال انجام است.'}};
    writes.add(path);
    if (button) { button.disabled = true; button.setAttribute('aria-busy','true'); }
  } else {
    reads.get(key)?.abort();
    reads.set(key, controller);
  }
  let status = 0;
  const timer = setTimeout(() => controller.abort(), write ? 45000 : 25000);
  const pending = setTimeout(() => {
    if (!page.querySelector('[role=alert].request-state:not([hidden])'))
      feedback(page, write ? 'در حال ثبت تغییرات…' : 'در حال دریافت اطلاعات…');
  }, 180);
  try {
    const r = await fetchWithRetry(path, opts, controller, write);
    status = r.status;
    if (r.status === 401) {
      location.replace('/login');
      throw new Error('نشست منقضی شده است.');
    }
    const d = await r.json().catch(() => null);
    if (!write && reads.get(key) !== controller) return superseded;
    if (!r.ok || !d || d.ok === false || d.source === 'unavailable') {
      const detail = typeof d?.detail === 'string' && /[آ-ی]/.test(d.detail) ? d.detail : '';
      const reason = {403:'دسترسی به این بخش مجاز نیست.',404:'مورد درخواستی پیدا نشد.',
        409:'اطلاعات تکراری است یا تغییر کرده است.',422:'اطلاعات واردشده را بررسی کنید.',
        429:'کمی صبر کنید و دوباره تلاش کنید.'}[r.status];
      throw new Error(detail || reason || (write ? 'ثبت تغییرات تأیید نشد.' : 'دریافت اطلاعات ممکن نشد.'));
    }
    if (localList) lastLists.set(path,{r,d});
    return {r,d};
  } catch (error) {
    if (!write && reads.get(key) !== controller) return superseded;
    const message = controller.signal.aborted ? 'پاسخ سرور طول کشید. صفحه به‌زودی خودش به‌روز می‌شود.'
      : error instanceof TypeError ? 'ارتباط با سرور برقرار نشد. صفحه خودش دوباره تلاش می‌کند.'
      : error.message;
    if (write) toast(message, true);
    else {
      feedback(page, message, true);
      const box = page.querySelector(':scope > .request-state');
      if (box && box._retry) box._retry.hidden = true;
      // Automatic background recovery: no manual "retry" needed.
      if (!page._autoReload) {
        page._autoReload = setTimeout(() => {
          page._autoReload = null;
          if (page.classList.contains('active')) openPanelPage(page.id.slice(5));
        }, 4000);
      }
    }
    return {r:{ok:false,status,message},d:{ok:false,detail:message,failed:true}};
  } finally {
    clearTimeout(timer);
    clearTimeout(pending);
    if (write) {
      writes.delete(path);
      if (button) { button.disabled = false; button.removeAttribute('aria-busy'); }
    } else if (reads.get(key) === controller) reads.delete(key);
    if (!page.querySelector('.request-state[role=alert]') &&
        ![...reads.keys()].some(k => k.startsWith(page.id + ':'))) feedback(page, '');
  }
}

function openPanelPage(key) {
  const page = $('page-' + key);
  feedback(page, '');
  const task = LOADERS[key]?.();
  task?.catch?.(() => feedback(page, 'نمایش اطلاعات ممکن نشد.', true));
}

function bindPanelSearch(input, key, load) {
  if (!input) return;
  input.addEventListener('input', debounce(() => {
    if (!key || $('page-' + key).classList.contains('active')) load();
  }));
}

function notificationLabel(kind) {
  return ({daily_report:'گزارش روزانه',visit_request:'درخواست بازدید',visit_result:'نتیجه بازدید',
    customer_assignment:'تخصیص مشتری',visit_assignment:'تخصیص بازدید',sale_assigned:'تخصیص فایل فروش',followup_due:'پیگیری سررسیدشده',
    demand_no_match:'تقاضای بدون فایل'})[kind] || 'اعلان';
}

function filterRows(key, rows) {
  const page = $('page-' + key);
  const input = page.querySelector('.card > input');
  const mode = Number(page.querySelector('[data-filters]')?.dataset.mode || 0);
  const normalize = value => String(value).toLowerCase().replace(/[۰-۹٠-٩]/g, d=>d.charCodeAt(0)%16);
  const term = normalize(input?.value.trim() || '');
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const week = today - ((now.getDay()+1)%7)*86400000;
  return rows.filter(row => {
    const when = 1000 * (row.next_followup_at || row.scheduled_at || row.created_at || 0);
    if (input?.type === 'date') {
      if (term && (!when || new Date(when).toDateString() !== new Date(term+'T00:00:00').toDateString())) return false;
    } else if (term && input?.id !== 'custQ' && !normalize(JSON.stringify(row)).includes(term)) return false;
    if (!mode) return true;
    if (key === 'tasks' || key === 'visits') {
      if (mode === 1) return when >= today && when < today + 86400000;
      return key === 'tasks' ? when < now.getTime() : when >= week && when < week + 604800000;
    }
    const field = {customers:'phone_verified',demands:'has_matching_files',conversations:'outcome'}[key];
    return Boolean(row[field]) === (mode === 1);
  });
}

function bindPanelControls() {
  document.querySelectorAll('[data-filters]').forEach(group => {
    const key = group.dataset.filters;
    group.addEventListener('click', event => {
      const current = event.target.closest('[data-index]');
      if (!current) return;
      group.dataset.mode = current.dataset.index;
      group.querySelectorAll('button').forEach(button => {
        button.classList.toggle('ghost',button !== current);
        button.setAttribute('aria-pressed',String(button===current));
      });
      const date = $('page-'+key).querySelector('input[type=date]');
      if (date) date.value = '';
      applyListFilter(key);
    });
  });
  for (const key of ['customers','demands','conversations','visits','ads','tasks']) {
    const input = $('page-'+key)?.querySelector('.card > input');
    if (!input) continue;
    if (input.type !== 'date') input.type = 'search';
    bindPanelSearch(input,key,()=>{
      if (input.type==='date') {
        const group=$('page-'+key).querySelector('[data-filters]');
        group.dataset.mode='0';
        group.querySelectorAll('button').forEach(b=>b.classList.toggle('ghost',b.dataset.index!=='0'));
      }
      applyListFilter(key);
    });
  }
  document.querySelectorAll('[data-refresh]').forEach(button=>{
    button.onclick=()=>openPanelPage(button.closest('.page').id.slice(5));
  });
  window.addEventListener('hashchange',()=>{
    const next=location.hash.slice(1)||PAGES[0][0];
    if (!$('page-'+next)?.classList.contains('active')) go(next);
  });
}

const saleStages = {
  submitted:'ثبت اولیه', awaiting_acceptance:'منتظر پذیرش', accepted:'پذیرفته شده',
  contact_pending:'منتظر تماس', contacted:'تماس گرفته شد', valuation_pending:'منتظر کارشناسی',
  valuation_done:'کارشناسی شد', legal_pending:'بررسی حقوقی', price_pending:'تعیین قیمت',
  file_approval:'تأیید فایل', published:'منتشر شد', marketing:'بازاریابی', negotiation:'مذاکره',
  deal:'معامله شد', seller_cancelled:'انصراف فروشنده', sold_externally:'فروش خارج از مجموعه', suspended:'تعلیق'
};

async function loadSales(role) {
  const list = $('list-sales');
  const {d} = await api('/api/'+role+'/sections/sales');
  if (!d || d.failed) return;
  if (!d.ok) { list.innerHTML = empty('دریافت فایل‌ها انجام نشد.'); return; }
  list.innerHTML = d.items.length ? '' : empty('هنوز فایل فروشی ثبت نشده است.');
  for (const item of d.items) {
    const card = document.createElement('article');
    card.className = 'note-row';
    card.style.cssText = 'overflow-wrap:anywhere;line-height:2';
    const sale = item.sale, buy = item.purchase || {};
    const both = sale.source_path === 'buy_sell';
    const regions = (buy.area_names || []).join('، ') || buy.area_name;
    const purchase = [buy.motivation, regions, buy.budget_max && 'تا '+fa(buy.budget_max)+' تومان',
                      buy.timing && 'مهلت خرید '+buy.timing].filter(Boolean).join(' • ');
    card.innerHTML = `<span class="badge b-p">${both?'خرید و فروش هم‌زمان':'فروش'}</span>
      ${role==='advisor' && typeof assignedContact==='function' ? assignedContact(item) : ''}
      <b dir="ltr">SELL-${esc(item.sale_id.slice(0,6).toUpperCase())}</b> · ${dtFa(item.created_at)}
      <div><b>${esc(sale.sell_property_label || sale.sell_property_type)}</b> · ${esc(sale.sell_area)} · ${esc(item.price || 'نیازمند کارشناسی')}</div>
      <div>${esc(sale.sell_specs)}</div><div>مهلت فروش: ${esc(sale.sell_timing)}</div>
      ${both ? '<div>خرید: '+esc(purchase || 'در حال تکمیل')+'</div>' : ''}
      <div>مرحله: ${esc(saleStages[item.workflow_status] || 'ثبت اولیه')} · ${item.advisor_tenant_id?'تخصیص یافته':'منتظر تخصیص'}</div>`;
    if (role === 'manager') {
      const row = document.createElement('div');
      row.className = 'row';
      const assign = document.createElement('button');
      assign.className = 'btn small';
      assign.textContent = item.advisor_tenant_id ? 'تغییر مشاور' : 'تخصیص مشاور';
      assign.onclick = () => openAssignSale(item.sale_id);
      const stage = document.createElement('select');
      stage.setAttribute('aria-label','مرحله فروش');
      for (const [k,v] of Object.entries(saleStages)) stage.add(new Option(v,k,false,k===item.workflow_status));
      const save = document.createElement('button');
      save.className = 'btn small ghost';
      save.textContent = 'ثبت مرحله';
      save.onclick = async () => {
        save.disabled = true;
        try {
          const {r} = await api('/api/manager/sales/'+encodeURIComponent(item.sale_id)+'/stage',
            {method:'POST',body:JSON.stringify({stage:stage.value})});
          if (r.ok) { toast('مرحله فروش ثبت شد.'); await LOADERS.sales(); }
        } finally { save.disabled = false; }
      };
      row.append(assign, stage, save);
      card.append(row);
    }
    list.append(card);
  }
}
