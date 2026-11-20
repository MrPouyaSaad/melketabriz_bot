(() => {
  const root = document.querySelector('[data-owner-mapping]');
  if (!root) return;
  const form = root.querySelector('form');
  const search = root.querySelector('[data-owner-search]');
  const select = root.querySelector('[data-owner-user]');
  const status = root.querySelector('[data-owner-status]');
  const save = root.querySelector('[data-owner-save]');
  const userId = form.elements.bale_user_id, chatId = form.elements.bale_chat_id;
  let users = [], page = 1, pages = 1, timer, controller;
  const apply = () => {
    const user = users.find(item => item.bale_user_id === select.value);
    userId.value = user ? user.bale_user_id : '';
    chatId.value = user ? (user.chat_id || '') : '';
    save.disabled = !user || !user.eligible;
  };
  async function load() {
    if (controller) controller.abort();
    controller = new AbortController();
    const request = controller;
    status.textContent = 'در حال دریافت کاربران همین بات…';
    select.disabled = true; save.disabled = true;
    try {
      const url = `/api/admin/bots/${encodeURIComponent(root.dataset.botId)}/owner-candidates?q=${encodeURIComponent(search.value)}&page=${page}`;
      const response = await fetch(url, {credentials:'same-origin', signal:request.signal});
      if (!response.ok) throw new Error('دریافت کاربران انجام نشد؛ دوباره جستجو کنید.');
      const data = await response.json();
      if (request !== controller) return;
      const previous = userId.value;
      users = data.users || []; pages = data.pages || 1;
      select.replaceChildren(new Option('یک کاربر انتخاب کنید', ''));
      users.forEach(user => {
        const label = `${user.name} · ${user.phone || 'شماره هنوز دریافت نشده'} · user_id: ${user.bale_user_id}${user.eligible ? '' : ' — ابتدا /start خصوصی'} `;
        const option = new Option(label, user.bale_user_id);
        option.disabled = !user.eligible;
        select.add(option);
      });
      if (users.some(user => user.bale_user_id === previous && user.eligible)) select.value = previous;
      apply();
      status.textContent = users.length ? 'فقط فرستندگان ثبت‌شدهٔ همین بات نمایش داده می‌شوند.' : 'کاربری برای انتخاب نیست. صاحب بات ابتدا در گفت‌وگوی خصوصی همین بات /start بفرستد؛ سپس دوباره جستجو کنید.';
      root.querySelector('[data-owner-page]').textContent = `صفحه ${page} از ${pages}`;
      root.querySelector('[data-owner-prev]').disabled = page <= 1;
      root.querySelector('[data-owner-next]').disabled = page >= pages;
    } catch (error) {
      if (error.name !== 'AbortError') status.textContent = error.message;
    } finally {
      if (request === controller) select.disabled = false;
    }
  }
  select.addEventListener('change', apply);
  search.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(() => { page = 1; load(); }, 250); });
  root.querySelector('[data-owner-prev]').addEventListener('click', () => { if (page > 1) { page--; load(); } });
  root.querySelector('[data-owner-next]').addEventListener('click', () => { if (page < pages) { page++; load(); } });
  // Reuse the panel's existing submit/CSRF/error/success handling. Guard in
  // capture phase so no second request or competing navigation is introduced.
  form.addEventListener('submit', event => {
    if (save.disabled || !users.some(user => user.eligible && user.bale_user_id === select.value)) {
      event.preventDefault();
      status.textContent = 'ابتدا یک کاربر معتبر از همین بات انتخاب کنید.';
    }
  }, {capture:true});
  load();
})();
