(() => {
  const root = document.querySelector('[data-report-recipients]');
  if (!root) return;
  const form = root.querySelector('[data-recipient-form]');
  const body = root.querySelector('[data-recipient-body]');
  const status = root.querySelector('[data-recipient-status]');
  const csrf = () => form.querySelector('[name=csrf_token]').value;
  const labels = {private_user: 'کاربر خصوصی', group: 'گروه', channel: 'کانال'};
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const render = rows => {
    body.innerHTML = rows.length ? rows.map(row => `<tr data-recipient-id="${row.id}"><td>${esc(row.display_name)}</td><td>${esc(labels[row.destination_type] || row.destination_type)}</td><td dir="ltr">${esc(row.bale_chat_id)}</td><td>${row.enabled && row.can_post ? 'فعال' : 'غیرفعال'}</td><td>${row.consultation_enabled ? 'مشاوره' : ''}${row.consultation_enabled && row.visit_enabled ? '، ' : ''}${row.visit_enabled ? 'بازدید' : ''}</td><td dir="ltr">${esc(row.last_success_at || '—')}</td><td><button class="button ghost small" type="button" data-recipient-edit="${row.id}">ویرایش تنظیمات</button><button class="button ghost small" type="button" data-recipient-check="${row.id}">بررسی اتصال</button>${row.enabled ? `<button class="button ghost small" type="button" data-recipient-disable="${row.id}">غیرفعال‌سازی</button>` : ''}<button class="button ghost small" type="button" data-recipient-delete="${row.id}">حذف</button></td></tr>`).join('') : '<tr><td colspan="7" class="empty-state">دریافت‌کننده‌ای ثبت نشده است.</td></tr>';
  };
  const request = async (url, method, payload = {}) => {
    const response = await fetch(url, {method, credentials: 'same-origin', headers: {'Content-Type': 'application/json'}, body: method === 'GET' ? undefined : JSON.stringify(payload)});
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || 'عملیات انجام نشد.');
    return data;
  };
  const reload = async () => {
    const data = await request(`/api/admin/bots/${encodeURIComponent(root.dataset.botId)}/report-recipients`, 'GET');
    render(data.recipients || []);
  };
  body.querySelectorAll('tr[data-recipient-id]').forEach(row => {
    const id = row.dataset.recipientId;
    const actions = row.querySelector('td:last-child');
    if (actions && !actions.querySelector('[data-recipient-edit]')) actions.insertAdjacentHTML('afterbegin', `<button class="button ghost small" type="button" data-recipient-edit="${id}">ویرایش تنظیمات</button>`);
  });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(form).entries());
    data.csrf_token = csrf(); data.consultation_enabled = form.elements.consultation_enabled.checked; data.visit_enabled = form.elements.visit_enabled.checked;
    try { status.textContent = 'در حال تأیید مقصد در Bale…'; await request(`/api/admin/bots/${encodeURIComponent(root.dataset.botId)}/report-recipients`, 'POST', data); form.reset(); form.elements.consultation_enabled.checked = true; form.elements.visit_enabled.checked = true; status.textContent = 'دریافت‌کننده با موفقیت ثبت شد.'; await reload(); }
    catch (error) { status.textContent = error.message; }
  });
  root.addEventListener('click', async event => {
    const button = event.target.closest('button'); if (!button) return;
    const id = button.dataset.recipientCheck || button.dataset.recipientDisable || button.dataset.recipientDelete || button.dataset.recipientEdit;
    if (!id) return;
    try {
      if (button.dataset.recipientEdit) {
        const row = button.closest('tr');
        const currentName = row?.querySelector('td')?.textContent?.trim() || '';
        const displayName = prompt('نام نمایشی مقصد:', currentName);
        if (displayName === null) return;
        const consultation = confirm('اعلان مشاوره فعال باشد؟');
        const visit = confirm('اعلان بازدید فعال باشد؟');
        await request(`/api/admin/bots/${encodeURIComponent(root.dataset.botId)}/report-recipients/${id}`, 'PATCH', {csrf_token: csrf(), display_name: displayName, consultation_enabled: consultation, visit_enabled: visit});
      } else if (button.dataset.recipientCheck) {
        await request(`/api/admin/bots/${encodeURIComponent(root.dataset.botId)}/report-recipients/${id}/check`, 'POST', {csrf_token: csrf()});
      } else if (button.dataset.recipientDisable) {
        if (!confirm('دریافت این اعلان‌ها غیرفعال شود؟')) return;
        await request(`/api/admin/bots/${encodeURIComponent(root.dataset.botId)}/report-recipients/${id}/disable`, 'POST', {csrf_token: csrf()});
      } else if (button.dataset.recipientDelete) {
        if (!confirm('این مقصد لغو شود؟ سابقه ارسال حفظ می‌شود.')) return;
        await request(`/api/admin/bots/${encodeURIComponent(root.dataset.botId)}/report-recipients/${id}`, 'DELETE', {csrf_token: csrf()});
      }
      status.textContent = 'تغییرات ذخیره شد.'; await reload();
    } catch (error) { status.textContent = error.message; }
  });
})();
