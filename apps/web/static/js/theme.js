/* Theme is the only preference stored here; never persist form or account data. */
(() => {
  const root = document.documentElement;
  const system = matchMedia('(prefers-color-scheme: dark)');
  const key = 'advisor24-theme';
  let preference = null;
  try { preference = localStorage.getItem(key); } catch {}
  if (!['light', 'dark'].includes(preference)) preference = null;
  const apply = () => {
    const theme = preference || (system.matches ? 'dark' : 'light');
    root.dataset.theme = theme;
    root.style.colorScheme = theme;
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content', theme === 'dark' ? '#0D1726' : '#059669');
    document.querySelector('meta[name="apple-mobile-web-app-status-bar-style"]')?.setAttribute('content', theme === 'dark' ? 'black-translucent' : 'default');
    document.querySelectorAll('[data-theme-toggle]').forEach(button => {
      button.setAttribute('aria-pressed', String(theme === 'dark'));
      const label = theme === 'dark' ? 'تغییر به پوستهٔ روشن' : 'تغییر به پوستهٔ تیره';
      button.setAttribute('aria-label', label);
      button.title = label;
      button.textContent = theme === 'dark' ? '☀' : '☾';
    });
  };
  apply();
  system.addEventListener('change', () => { if (!preference) apply(); });
  addEventListener('storage', event => {
    if (event.key !== key) return;
    preference = ['light', 'dark'].includes(event.newValue) ? event.newValue : null;
    apply();
  });
  document.addEventListener('DOMContentLoaded', () => {
    apply();
    document.querySelectorAll('[data-theme-toggle]').forEach(button => button.addEventListener('click', () => {
      preference = root.dataset.theme === 'dark' ? 'light' : 'dark';
      try { localStorage.setItem(key, preference); } catch {}
      apply();
    }));
    document.querySelectorAll('form[data-native-submit]').forEach(form => form.addEventListener('submit', event => {
      if (event.defaultPrevented) return;
      if (form.dataset.saving) { event.preventDefault(); return; }
      form.dataset.saving = '1';
      form.setAttribute('aria-busy', 'true');
      form.querySelectorAll('button[type="submit"],button:not([type])').forEach(button => {
        button.disabled = true;
        button.dataset.originalText = button.textContent;
        button.textContent = 'در حال بررسی…';
      });
    }));
  });
  addEventListener('pageshow', () => {
    document.querySelectorAll('form[data-native-submit]').forEach(form => {
      delete form.dataset.saving;
      form.removeAttribute('aria-busy');
      form.querySelectorAll('button[data-original-text]').forEach(button => {
        button.disabled = false;
        button.textContent = button.dataset.originalText;
        delete button.dataset.originalText;
      });
    });
  });
})();
