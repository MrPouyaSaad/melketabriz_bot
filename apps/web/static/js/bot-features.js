document.addEventListener('DOMContentLoaded', () => {
  const form = document.querySelector('[data-feature-form]');
  if (!form) return;
  form.querySelectorAll('.feature-card-control input').forEach(input => {
    input.addEventListener('change', () => {
      input.closest('.feature-card-control').querySelector('.feature-status').textContent = input.checked ? 'فعال' : 'غیرفعال';
    });
  });
  form.addEventListener('submit', event => {
    if (!window.confirm('تغییرات امکانات این بات ذخیره شود؟')) { event.preventDefault(); return; }
    form.querySelector('button[type="submit"]').disabled = true;
  });
});
