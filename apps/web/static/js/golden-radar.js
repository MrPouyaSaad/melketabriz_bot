/* Private, same-origin radar. No outreach or automatic notifications. */
(() => {
  'use strict';
  const root = document.getElementById('golden-radar');
  if (!root) return;
  const schema = JSON.parse(document.getElementById('radar-schema').textContent);
  const el = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const number = value => value === null || value === undefined || value === '' ? '—' : (window.Advisor24NumberFormat ? window.Advisor24NumberFormat.formatMoney(value) : new Intl.NumberFormat('fa-IR', {maximumFractionDigits:2}).format(Number(value)));
  const date = value => value ? new Date(value).toLocaleString('fa-IR') : '—';
  const options = (items, selected) => Object.entries(items).map(([key,label]) => `<option value="${esc(key)}" ${key === selected ? 'selected' : ''}>${esc(label)}</option>`).join('');
  let bot = root.dataset.bot, page = 1, active = null, generation = 0, busy = false, ruleState = null;
  const status = (message, error = false) => { el('radar-status').textContent = message; el('radar-status').className = `notice ${error ? 'warning' : 'info'}`; };
  const api = async (path = '', data, requestBot = bot) => {
    if (!requestBot) throw new Error('یک بات انتخاب کنید.');
    const response = await fetch(`/api/tenants/${encodeURIComponent(requestBot)}/golden-radar${path}`, {
      credentials:'same-origin', headers: data ? {'Content-Type':'application/json'} : {},
      method:data ? 'POST' : 'GET', body:data ? JSON.stringify({...data, csrf_token:root.dataset.csrf}) : undefined
    });
    const value = await response.json();
    if (!response.ok) throw new Error(response.status === 409 ? 'نسخه تغییر کرده است. تحلیل را دوباره باز کنید؛ تغییر شما ذخیره نشد.' : String(value.detail || 'عملیات ناموفق بود.'));
    return value;
  };
  const perform = async work => {
    if (busy) return;
    busy = true;
    el('radar-bot').disabled = true;
    root.querySelectorAll('button').forEach(button => { button.disabled = true; });
    try { await work(); } catch (error) { status(error.message, true); }
    finally { busy = false; el('radar-bot').disabled = false; root.querySelectorAll('button').forEach(button => { button.disabled = false; }); }
  };
  const safePhoto = url => { try { const parsed = new URL(url); return parsed.protocol === 'https:' ? parsed.href : ''; } catch { return ''; } };
  const price = property => {
    const value = property.price;
    if (typeof value === 'number' || typeof value === 'string' && /^\d+(\.\d+)?$/.test(value)) return number(value);
    if (typeof value === 'string') return esc(value);
    return 'ثبت نشده';
  };
  function breakdown(item) {
    return `<p class="radar-muted">نسخه قواعد: ${number(item.rule_version)} · قواعد کارشناسی، نه احتمال فروش · بدون بازتوزیع وزن اطلاعات نامشخص</p><div class="radar-table-wrap"><table class="radar-table"><thead><tr><th>بُعد</th><th>گزینه</th><th>امتیاز</th><th>وزن</th><th>سهم از ۱۰۰</th></tr></thead><tbody>${item.result.breakdown.map(d => `<tr><td>${esc(schema.labels[d.key])}</td><td>${esc(schema.choices[d.key][d.status])}</td><td>${number(d.points)}</td><td>${number(d.weight)}٪</td><td>${number(d.contribution)}</td></tr>`).join('')}</tbody></table></div><p>${item.result.economic_score === null ? 'شواهد اقتصادی کامل نیست؛ امتیاز کل محاسبه نشده است.' : `جمع سهم‌ها: ${number(item.result.economic_score)} از ۱۰۰`}</p>`;
  }
  function renderCards(items) {
    el('radar-cards').innerHTML = items.length ? items.map(item => {
      const p = item.property, r = item.result, photo = safePhoto(p.primary_image);
      const verified = Object.values(item.assessment.factors).filter(f => f.verification === 'verified').length;
      return `<article class="panel radar-card"><div class="radar-card-top">${photo ? `<img class="radar-photo" src="${esc(photo)}" alt="تصویر آگهی ${esc(item.code)}" loading="lazy" referrerpolicy="no-referrer">` : '<div class="radar-photo">بدون تصویر</div>'}<div><h2>${esc(p.title || 'آگهی ملک')}</h2><p>${esc(p.city)} · ${esc(p.area_name)}</p><p>${esc(p.area ?? '—')} متر · کد ${esc(item.code)}</p><p>قیمت پیشنهادی: ${price(p)}</p></div></div><div class="radar-card-body"><div class="radar-score"><span>امتیاز اقتصادی</span><strong>${number(r.economic_score)} <small>/ ${number(100)}</small></strong></div><div class="radar-tags"><span class="radar-tag">پیشنهاد: ${esc(schema.classes[r.proposed_classification])}</span><span class="radar-tag ${item.human_classification === 'confirmed_golden' ? 'verified' : 'unknown'}">نظر انسانی: ${esc(schema.classes[item.human_classification] || 'ثبت نشده')}</span><span class="radar-tag ${r.readiness.blockers.length ? 'blocked' : r.readiness.ready ? 'verified' : 'unknown'}">آمادگی: ${r.readiness.blockers.length ? 'دارای مانع' : r.readiness.ready ? 'تأییدشده' : 'نیازمند بررسی'}</span></div><div class="radar-tags"><span class="radar-tag verified">${number(verified)} معیار تأییدشده</span><span class="radar-tag unknown">${number(r.unverified_factors.length)} معیار نامشخص یا تأییدنشده</span></div><details><summary>توضیح امتیاز و وزن‌ها</summary>${breakdown(item)}</details><div class="radar-actions"><button class="button primary" data-open="${esc(item.id)}">مشاهده تحلیل کامل</button><button class="button secondary" data-open="${esc(item.id)}">تأیید یا اصلاح ارزیابی</button><button class="button ghost" data-note="${esc(item.id)}">ثبت اقدام پیشنهادی</button></div></div></article>`;
    }).join('') : '<div class="panel radar-empty"><h2>فرصتی برای این فیلتر ثبت نشده است</h2><p>کد یک آگهی یا حداکثر ۲۰ کد را در بالای صفحه وارد کنید.</p></div>';
  }
  async function load() {
    const ticket = ++generation, requestBot = bot;
    if (!bot) { renderCards([]); el('radar-metrics').innerHTML = ''; return; }
    try {
      const params = new URLSearchParams({page:String(page), classification:el('radar-filter').value, q:el('radar-query').value});
      const data = await api(`?${params}`, undefined, requestBot);
      if (ticket !== generation) return;
      renderCards(data.items);
      el('radar-metrics').innerHTML = Object.entries({reviewed:'فرصت‌های بررسی‌شده',candidate:'نامزدهای طلایی',confirmed:'طلایی‌های تأییدشده',needs_review:'فایل‌های نیازمند بررسی',blocked:'فایل‌های دارای مانع'}).map(([key,label]) => `<div class="radar-metric"><span>${label}</span><strong>${number(data.metrics[key])}</strong></div>`).join('');
      el('radar-page').textContent = `صفحه ${number(page)} · ${number(data.total)} نتیجه`;
      el('radar-prev').hidden = page <= 1; el('radar-next').hidden = page * 20 >= data.total;
      status('اطلاعات نامشخص تأیید نشده است. دادهٔ آگهی صرفاً دادهٔ پیشنهادی است، نه ارزش معامله.');
    } catch (error) {
      if (ticket === generation) { renderCards([]); el('radar-metrics').innerHTML = ''; status(error.message, true); }
    }
  }
  function factorForm(key, factor) {
    const e = factor.evidence;
    return `<fieldset class="radar-factor" data-factor="${key}"><legend>${esc(schema.labels[key])}</legend><div class="radar-fields"><label>وضعیت<select data-field="status">${options(schema.choices[key], factor.status)}</select></label><label>راستی‌آزمایی<select data-field="verification">${options(schema.verifications,factor.verification)}</select></label><label>منبع اطلاعات<select data-field="source">${options(schema.sources,e.source)}</select></label><label>تاریخ مدرک<input type="date" data-field="observed_at" value="${esc(e.observed_at)}"></label><label class="radar-wide">ارجاع مدرک یا شرح بررسی<input data-field="reference" value="${esc(e.reference)}" maxlength="2000"></label><label class="radar-wide">توضیح ارزیابی<textarea data-field="explanation" maxlength="3000">${esc(factor.explanation)}</textarea></label><label class="radar-wide">یادداشت شواهد<textarea data-field="notes" maxlength="3000">${esc(e.notes)}</textarea></label></div></fieldset>`;
  }
  function editor(item) {
    active = item;
    const panel = el('radar-detail'), p = item.assessment.price_evidence;
    panel.hidden = false;
    panel.innerHTML = `<div class="radar-detail-heading"><div><h2 id="radar-detail-title">تحلیل کد ${esc(item.code)}</h2><p class="radar-muted">نسخه ${number(item.version)} · ارزیاب ${number(item.evaluator_id)} · ${esc(date(item.evaluated_at))}</p></div><button class="button ghost" id="radar-close" type="button">بستن تحلیل</button></div><p class="notice info">طلایی نهایی به تأیید انسانی هر هفت معیار نیاز دارد. تأیید حقوقی فقط با بررسی مدارک یا استعلام رسمی مجاز است. قیمت‌های این فرم باید با واحد پول منبع آگهی یکسان باشند.</p>${breakdown(item)}<div class="radar-tags">${Object.entries(item.result.readiness.gates).map(([key,g]) => `<span class="radar-tag ${g.ready ? 'verified' : 'unknown'}">${esc(schema.labels[key])}: ${esc(schema.choices[key][g.status])} · ${esc(schema.verifications[g.verification])}</span>`).join('')}</div><form id="radar-evaluation-form"><div class="radar-detail-grid">${Object.entries(item.assessment.factors).map(([k,f]) => factorForm(k,f)).join('')}<fieldset class="radar-factor"><legend>شواهد قیمت</legend><p>قیمت پیشنهادی منبع: ${price(item.property)}</p><div class="radar-fields"><label>قیمت کارشناسی (اختیاری)<input id="radar-estimate" type="number" min="0.01" step="0.01" value="${esc(p.expert_estimate)}"></label><label>تاریخ برآورد<input id="radar-estimate-date" type="date" value="${esc(p.estimate_date)}"></label><label class="radar-wide">منبع برآورد<input id="radar-estimate-source" maxlength="1000" value="${esc(p.estimate_source)}"></label><label class="radar-wide">یادداشت اعتماد و شواهد<textarea id="radar-price-notes" maxlength="3000">${esc(p.notes)}</textarea></label></div><details><summary>آگهی‌های مشابه — صرفاً معیار قیمت پیشنهادی</summary><p class="radar-muted">ارزش معامله تأییدشده نیست. کد، قیمت پیشنهادی، منبع و تاریخ را وارد کنید.</p><div id="radar-comparables"></div><button type="button" class="button secondary" id="radar-add-comparable">افزودن آگهی مشابه</button></details></fieldset></div><div class="radar-fields"><label>طبقه‌بندی انسانی<select id="radar-human-class">${options(schema.classes,item.human_classification || item.result.proposed_classification)}</select></label><label>دلیل تأیید، اصلاح یا اقدام پیشنهادی<textarea id="radar-reason" maxlength="3000"></textarea></label></div><div class="radar-actions"><button class="button secondary" type="submit" value="draft">ذخیره پیش‌نویس و محاسبه</button><button class="button primary" type="submit" value="confirm">تأیید ارزیابی</button><button class="button secondary" type="submit" value="override">اصلاح طبقه‌بندی با دلیل</button><button class="button ghost" type="submit" value="note">ثبت اقدام پیشنهادی</button></div></form><details><summary>تاریخچه ارزیابی، تأییدها و شواهد</summary>${item.decisions.map(d => `<div class="radar-history"><b>${esc(({analyze:'تحلیل اولیه',draft:'پیش‌نویس',confirm:'تأیید',override:'اصلاح انسانی',note:'اقدام پیشنهادی'})[d.action] || d.action)}</b> · ارزیاب ${number(d.actor_id)} · ${esc(date(d.created_at))}<p>${esc(d.reason)}</p><p>${esc(schema.classes[d.previous_class] || 'بدون تأیید')} ← ${esc(schema.classes[d.classification] || 'بدون تأیید')}</p></div>`).join('')}${item.history.map(h => `<details class="radar-history"><summary>نسخه ${number(h.version)} · ارزیاب ${number(h.actor_id)} · ${esc(date(h.created_at))}</summary>${breakdown(h.snapshot)}${Object.entries(h.snapshot.assessment.factors).map(([key,f]) => `<p><b>${esc(schema.labels[key])}:</b> ${esc(schema.choices[key][f.status])} · ${esc(schema.verifications[f.verification])} · ${esc(f.explanation)}<br>منبع: ${esc(schema.sources[f.evidence.source])} · ${esc(f.evidence.reference)} · ${esc(f.evidence.observed_at)} · ${esc(f.evidence.notes)}</p>`).join('')}<pre dir="ltr">${esc(JSON.stringify(h.snapshot.assessment.price_evidence,null,2))}</pre></details>`).join('')}</details>`;
    // Keep the desktop review horizontal: one active criterion beside evidence.
    const factorGrid = panel.querySelector('.radar-detail-grid');
    const factorNav = document.createElement('div');
    factorNav.className = 'radar-factor-tabs'; factorNav.setAttribute('role','group'); factorNav.setAttribute('aria-label','انتخاب معیار برای بررسی');
    const factorFields = [...factorGrid.querySelectorAll('[data-factor]')];
    factorFields.sort((a,b) => ['legal','seller','commission','price','demand','advantage','visit'].indexOf(a.dataset.factor) - ['legal','seller','commission','price','demand','advantage','visit'].indexOf(b.dataset.factor));
    factorFields.forEach((fieldset,index) => {
      fieldset.hidden = index !== 0;
      const meta = item.factor_metadata[fieldset.dataset.factor];
      const evaluated = document.createElement('p'); evaluated.className = 'radar-muted';
      evaluated.textContent = `آخرین ارزیابی: ${date(meta.evaluated_at)} · ارزیاب ${number(meta.evaluator_id)}`;
      fieldset.insertBefore(evaluated,fieldset.querySelector('.radar-fields'));
      const button = document.createElement('button'); button.type = 'button'; button.className = 'button secondary';
      const refreshLabel = () => { button.textContent = `${schema.labels[fieldset.dataset.factor]} · ${schema.choices[fieldset.dataset.factor][fieldset.querySelector('[data-field="status"]').value]} · ${schema.verifications[fieldset.querySelector('[data-field="verification"]').value]}`; };
      refreshLabel(); button.setAttribute('aria-pressed',String(index === 0));
      fieldset.querySelectorAll('select').forEach(select => select.addEventListener('change',refreshLabel));
      button.onclick = () => { factorFields.forEach(field => { field.hidden = field !== fieldset; }); factorNav.querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed',String(b === button))); };
      factorNav.append(button);
    });
    factorGrid.before(factorNav);
    p.comparables.forEach(addComparable);
    el('radar-add-comparable').onclick = () => { if (el('radar-comparables').children.length < 20) addComparable({}); };
    el('radar-close').onclick = () => { panel.hidden = true; active = null; };
    el('radar-evaluation-form').onsubmit = event => {
      event.preventDefault(); const action = event.submitter.value;
      perform(async () => {
        const assessment = readAssessment();
        await api(`/${encodeURIComponent(active.id)}`, {version:active.version, action,
          ...(action === 'note' ? {} : {assessment, classification:el('radar-human-class').value}), reason:el('radar-reason').value});
        const updated = await api(`/${encodeURIComponent(active.id)}`); editor(updated); await load();
        status(action === 'note' ? 'اقدام پیشنهادی ثبت شد؛ هیچ پیام یا زمان‌بندی ایجاد نشد.' : 'نسخه جدید با سابقه کامل ثبت و امتیاز دوباره محاسبه شد.');
      });
    };
    panel.focus(); panel.scrollIntoView({behavior:'smooth',block:'start'});
  }
  function addComparable(c) {
    const row = document.createElement('div'); row.className = 'radar-fields radar-history';
    row.innerHTML = `<label>کد<input data-comparable="code" maxlength="32" value="${esc(c.code)}"></label><label>قیمت پیشنهادی<input type="number" min="0.01" step="0.01" data-comparable="asking_price" value="${esc(c.asking_price)}"></label><label>منبع<input data-comparable="source" maxlength="500" value="${esc(c.source)}"></label><label>تاریخ<input type="date" data-comparable="date" value="${esc(c.date)}"></label><button class="button ghost" type="button">حذف این ردیف از نسخه جدید</button>`;
    row.querySelector('button').onclick = () => row.remove(); el('radar-comparables').append(row);
  }
  function readAssessment() {
    const factors = {};
    root.querySelectorAll('[data-factor]').forEach(fieldset => {
      const v = name => fieldset.querySelector(`[data-field="${name}"]`).value;
      factors[fieldset.dataset.factor] = {status:v('status'), verification:v('verification'), explanation:v('explanation'),
        evidence:{source:v('source'), reference:v('reference'), observed_at:v('observed_at') || null, notes:v('notes')}};
    });
    const comparables = [...el('radar-comparables').children].map(row => Object.fromEntries([...row.querySelectorAll('[data-comparable]')].map(input => [input.dataset.comparable,input.value])));
    return {factors, price_evidence:{expert_estimate:el('radar-estimate').value || null, estimate_source:el('radar-estimate-source').value,
      estimate_date:el('radar-estimate-date').value || null, notes:el('radar-price-notes').value, comparables}};
  }
  el('radar-cards').onclick = event => {
    const button = event.target.closest('[data-open],[data-note]'); if (!button) return;
    perform(async () => { const data = await api(`/${encodeURIComponent(button.dataset.open || button.dataset.note)}`); editor(data); if (button.dataset.note) el('radar-reason').focus(); });
  };
  el('radar-bot').onchange = () => { bot = el('radar-bot').value; page = 1; active = null; el('radar-detail').hidden = true; el('radar-rule-panel').hidden = true; load(); };
  el('radar-analyze').onclick = () => perform(async () => {
    status('در حال دریافت جزئیات آگهی‌ها…'); const data = await api('/analyze',{codes:el('radar-codes').value});
    page = 1; await load(); status(`${number(data.items.length)} آگهی آماده بررسی است. ناموجود: ${data.missing_codes.join('، ') || 'هیچ'}؛ نامعتبر: ${data.invalid_codes.join('، ') || 'هیچ'}؛ خطای منبع: ${number(data.errors.length)}`);
  });
  el('radar-search').onclick = () => { page = 1; load(); };
  el('radar-prev').onclick = () => { page = Math.max(1,page-1); load(); };
  el('radar-next').onclick = () => { page++; load(); };
  el('radar-rules').onclick = () => perform(async () => {
    ruleState = await api('/rules'); const panel = el('radar-rule-panel'); panel.hidden = false;
    panel.innerHTML = `<h2>قواعد کارشناسی · نسخه ${number(ruleState.version)}</h2><p>نسخه صفر قواعد پیش‌فرض است. تغییر قواعد، ارزیابی‌های تاریخی را تغییر نمی‌دهد؛ ذخیره بعدی از نسخه جاری استفاده می‌کند.</p><form id="radar-rules-form"><div class="radar-detail-grid">${Object.keys(ruleState.rules.weights).map(key => `<fieldset class="radar-factor"><legend>${esc(schema.labels[key])}</legend><label>وزن درصد<input type="number" min="1" max="100" data-weight="${key}" value="${ruleState.rules.weights[key]}" required></label>${Object.entries(ruleState.rules.points[key]).map(([choice,value]) => `<label>${esc(schema.choices[key][choice])}<input type="number" min="0" max="100" data-point="${key}:${choice}" value="${value}" required></label>`).join('')}</fieldset>`).join('')}</div><div class="radar-fields"><label>آستانه نامزد طلایی<input id="radar-golden-threshold" type="number" min="1" max="100" value="${ruleState.rules.golden_threshold}" required></label><label>آستانه نقره‌ای<input id="radar-silver-threshold" type="number" min="0" max="99" value="${ruleState.rules.silver_threshold}" required></label><label class="radar-wide">دلیل نسخه جدید<textarea id="radar-rules-reason" maxlength="3000"></textarea></label></div>${root.dataset.admin === 'yes' ? '<button class="button primary" type="submit">ثبت نسخه جدید قواعد</button>' : '<p>تغییر قواعد فقط برای مدیر پلتفرم مجاز است.</p>'}</form><h3>نسخه‌های قبلی</h3>${ruleState.history.map(h => `<details class="radar-history"><summary>نسخه ${number(h.version)} · ارزیاب ${number(h.actor_id)} · ${esc(date(h.created_at))}</summary><p>${esc(h.reason)}</p><pre dir="ltr">${esc(JSON.stringify(h.rules,null,2))}</pre></details>`).join('') || '<p>هنوز نسخه سفارشی ثبت نشده است.</p>'}`;
    if (root.dataset.admin !== 'yes') panel.querySelectorAll('input,textarea').forEach(input => { input.disabled = true; });
    el('radar-rules-form').onsubmit = event => { event.preventDefault(); perform(async () => {
      const rules = structuredClone(ruleState.rules);
      panel.querySelectorAll('[data-weight]').forEach(input => { rules.weights[input.dataset.weight] = Number(input.value); });
      panel.querySelectorAll('[data-point]').forEach(input => { const [key,choice] = input.dataset.point.split(':'); rules.points[key][choice] = Number(input.value); });
      rules.golden_threshold = Number(el('radar-golden-threshold').value); rules.silver_threshold = Number(el('radar-silver-threshold').value);
      ruleState = await api('/rules',{version:ruleState.version,rules,reason:el('radar-rules-reason').value}); status(`نسخه ${number(ruleState.version)} قواعد ثبت شد.`); panel.hidden = true;
    }); };
    panel.focus(); panel.scrollIntoView({behavior:'smooth'});
  });
  load();
})();
