(() => {
  const dialogs = new Map([...document.querySelectorAll('.owner-dialog')].map(item => [item.id, item]));
  const open = dialog => { if (!dialog) return; dialog.showModal(); dialog.querySelector('input:not([type=hidden])')?.focus(); };
  document.querySelectorAll('[data-owner-dialog-open]').forEach(button => button.addEventListener('click', () => open(dialogs.get(button.dataset.ownerDialogOpen))));
  document.querySelectorAll('[data-dialog-close]').forEach(button => button.addEventListener('click', () => button.closest('dialog')?.close()));
  dialogs.forEach(dialog => dialog.addEventListener('click', event => { if (event.target === dialog) dialog.close(); }));

  const editForm = document.querySelector('[data-edit-owner-form]');
  document.querySelectorAll('[data-edit-owner]').forEach(button => button.addEventListener('click', () => {
    const owner = JSON.parse(button.dataset.editOwner);
    editForm.action = `/api/admin/owners/${owner.id}/update`;
    editForm.elements.display_name.value = owner.display_name;
    editForm.elements.username.value = owner.username;
    editForm.elements.is_active.checked = owner.is_active;
    editForm.dataset.initialActive = owner.is_active ? '1' : '0';
    editForm.elements.confirm_status_change.value = '';
    open(dialogs.get('edit-owner'));
  }));
  editForm?.addEventListener('submit', event => {
    const changed = (editForm.elements.is_active.checked ? '1' : '0') !== editForm.dataset.initialActive;
    if (changed && !confirm('وضعیت حساب تغییر می‌کند. بات‌ها و داده‌ها حذف نمی‌شوند، اما دسترسی و اعتبار گزارشگر تحت تأثیر قرار می‌گیرد. ادامه می‌دهید؟')) { event.preventDefault(); return; }
    editForm.elements.confirm_status_change.value = changed ? 'yes' : '';
  });

  const resetForm = document.querySelector('[data-reset-owner-form]');
  document.querySelectorAll('[data-reset-owner]').forEach(button => button.addEventListener('click', () => {
    const owner = JSON.parse(button.dataset.resetOwner);
    resetForm.action = `/api/admin/owners/${owner.id}/password`;
    resetForm.reset(); resetForm.elements.confirm_reset.value = '';
    resetForm.querySelector('[data-reset-owner-name]').textContent = `مالک: ${owner.display_name}`;
    open(dialogs.get('reset-owner'));
  }));
  resetForm?.addEventListener('submit', event => {
    if (!confirm('رمز عبور فعلی دیگر قابل استفاده نخواهد بود. بازنشانی انجام شود؟')) { event.preventDefault(); return; }
    resetForm.elements.confirm_reset.value = 'yes';
  });
})();
