(() => {
  const {release, app} = document.currentScript.dataset;
  const chat = app === 'chat';
  const base = chat ? '/ai-chat' : '';
  const standalone = () => navigator.standalone || matchMedia('(display-mode: standalone)').matches;
  const ios = /iPhone|iPad|iPod/.test(navigator.userAgent) ||
    (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  let promptEvent, installed = standalone();
  function markInstalled() {
    installed = true;
    try { localStorage.setItem('ahmadi-installed', '1'); } catch {}
    document.getElementById('install-app')?.remove();
  }
  function showInstall() {
    const button = document.getElementById('install-app');
    if (!button || installed || standalone()) return;
    if (ios) {
      try { if (localStorage.getItem('ahmadi-installed')) return; } catch {}
    }
    button.hidden = !(promptEvent || ios);
  }
  if (chat) {
    const fa = /^fa(?:-|$)/i.test(navigator.language);
    const name = fa ? 'احمدی ملک تبریز' : 'Ahmadi Melketabriz';
    document.querySelector('meta[name="apple-mobile-web-app-title"]').content = name;
    const manifest = document.createElement('link');
    manifest.rel = 'manifest';
    manifest.href = base + '/manifest.webmanifest?lang=' + (fa ? 'fa' : 'en');
    document.head.append(manifest);
    window.addEventListener('beforeinstallprompt', event => {
      event.preventDefault();
      promptEvent = event;
      showInstall();
    });
    window.addEventListener('appinstalled', markInstalled);
  }
  let checking = false;
  async function check() {
    if (checking || document.hidden || !navigator.onLine || document.getElementById('app-update')) return;
    checking = true;
    try {
      const response = await fetch(base + '/pwa-version', {cache:'no-store'});
      const latest = (await response.text()).trim();
      if (!response.ok || !/^[a-f0-9]{16}$/.test(latest) || latest === release) return;
      const button = document.createElement('button');
      button.type = 'button';
      button.id = 'app-update';
      button.textContent = '↻  به‌روزرسانی';
      button.style.cssText = 'position:fixed;top:calc(12px + env(safe-area-inset-top));left:50%;transform:translateX(-50%);z-index:2147483646;background:#181818;color:white;border:1px solid #aaa;border-radius:28px;padding:10px 24px;font:inherit;font-weight:700;box-shadow:0 4px 16px #0003;cursor:pointer';
      button.onclick = () => location.reload();
      document.body.append(button);
    } catch {} finally { checking = false; }
  }
  document.addEventListener('DOMContentLoaded', async () => {
    if ('serviceWorker' in navigator) {
      navigator.serviceWorker.register(base + '/sw.js', {scope:base || '/',updateViaCache:'none'}).catch(() => {});
    }
    window.addEventListener('online', check);
    window.addEventListener('pageshow', event => { if (event.persisted) check(); });
    document.addEventListener('visibilitychange', check);
    setInterval(check, 120000);
    if (!chat) return;
    if (installed) return markInstalled();
    const button = document.getElementById('install-app');
    if (!button) return;
    document.getElementById('install-done')?.addEventListener('click', markInstalled);
    button.onclick = async () => {
      if (!promptEvent) {
        document.getElementById('install-help').showModal();
        return;
      }
      const event = promptEvent;
      promptEvent = null;
      button.hidden = true;
      await event.prompt();
      if ((await event.userChoice).outcome === 'accepted') markInstalled();
    };
    try {
      const related = await navigator.getInstalledRelatedApps?.();
      if (related?.some(item => item.platform === 'webapp' && item.id === location.origin + '/ai-chat')) return markInstalled();
    } catch {}
    showInstall();
  });
})();