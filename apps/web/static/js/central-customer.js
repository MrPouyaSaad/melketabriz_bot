'use strict';

const base = '/ai-chat/organization/';
const feedback = document.getElementById('intake-status');
const needs = document.getElementById('needs');
const visit = document.getElementById('visit');
const proof = document.getElementById('phone-proof');

async function api(path, method = 'GET', payload) {
  const response = await fetch(base + path, {
    method, credentials: 'same-origin', cache: 'no-store',
    headers: {'X-AI-Chat': '1', 'Content-Type': 'application/json'},
    body: payload === undefined ? undefined : JSON.stringify(payload)
  });
  if (!response.ok) {
    throw new Error(response.status === 503 ? 'سرویس فعلاً در دسترس نیست.' : 'درخواست پذیرفته نشد؛ اطلاعات و رضایت‌ها را بررسی کنید.');
  }
  return response.json();
}

function perform(action) {
  return async (event) => {
    event?.preventDefault();
    try { await action(); } catch (error) { feedback.textContent = error.message; }
  };
}

async function refresh() {
  const state = await api('intake');
  const reference = document.getElementById('staging-reference');
  if (state.staging_phone) {
    reference.hidden = false;
    reference.textContent = 'شناسهٔ مکالمه برای صدور کد آزمایشی: ' + state.conversation_id;
  }
  const consentFields = document.getElementById('consents');
  consentFields.replaceChildren();
  for (const [purpose, text] of Object.entries(state.notice)) {
    const field = document.createElement('label');
    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.checked = state.consents[purpose];
    checkbox.disabled = !state.phone_verified;
    checkbox.addEventListener('change', async () => {
      checkbox.disabled = true;
      try { await api('consent', 'POST', {purpose, version: state.notice_version, grant: checkbox.checked}); }
      catch (error) { checkbox.checked = !checkbox.checked; feedback.textContent = error.message; }
      finally { checkbox.disabled = false; }
    });
    field.append(checkbox, document.createTextNode(text), document.createElement('br'));
    consentFields.append(field);
  }
  visit.elements.property_code.replaceChildren(...state.suggested_codes.map(code => new Option(code, code)));
  if (state.phone_verified) proof.hidden = true;
  return state;
}

needs.addEventListener('submit', perform(async () => {
  const values = new FormData(needs);
  const payload = {transaction: values.get('transaction'), area_ids: values.getAll('area_ids'),
    priorities: values.getAll('priorities'), contact_method: values.get('contact_method')};
  if (values.get('property_type')) payload.property_type = values.get('property_type');
  for (const field of ['budget_max', 'area_min', 'area_max']) {
    if (values.get(field) !== '') payload[field] = Number(values.get(field));
  }
  await api('intake', 'PUT', payload);
  await refresh();
  feedback.textContent = 'نیازها ذخیره شدند.';
}));

document.getElementById('suggest').addEventListener('click', perform(async () => {
  const suggestions = await api('suggestions', 'POST');
  await refresh();
  feedback.textContent = suggestions.suggested_codes.length ? 'فایل‌ها در فهرست بازدید نمایش داده شدند.' : 'فایل منطبق پیدا نشد.';
}));

proof.addEventListener('submit', perform(async () => {
  const field = proof.elements.proof;
  const value = field.value;
  field.value = '';
  await api('phone-proof', 'POST', {proof: value});
  await refresh();
  feedback.textContent = 'شماره تأیید شد.';
}));

visit.addEventListener('submit', perform(async () => {
  if (!visit.elements.confirmed.checked) return;
  const result = await api('visit', 'POST', {property_code: visit.elements.property_code.value, explicitly_confirmed: true});
  visit.elements.confirmed.checked = false;
  feedback.textContent = result.status === 'assigned' ? 'درخواست قبلاً تخصیص یافته است.' : 'درخواست در انتظار تخصیص ثبت شد.';
}));

perform(async () => {
  await api('session');
  const state = await refresh();
  const areas = await api('areas');
  needs.elements.area_ids.replaceChildren(...areas.items.map(item => new Option(item.name, item.id)));
  for (const [key, value] of Object.entries({...state.requirements, ...state.preferences})) {
    const field = needs.elements[key];
    if (!field) continue;
    if (field.multiple) for (const option of field.options) option.selected = value.includes(option.value);
    else field.value = value;
  }
})();
