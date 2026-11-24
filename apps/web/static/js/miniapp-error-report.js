(() => {
  const feature = document.body?.dataset.feature;
  if (!['publishing', 'links', 'central'].includes(feature)) return;
  let sent = 0;
  const csrf = () => document.cookie.split('; ').find((item) => item.startsWith('advisor24_miniapp_csrf='))?.split('=')[1] || '';
  const correlation = () => globalThis.crypto?.randomUUID?.() || `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
  const report = (errorType, stage) => {
    if (sent >= 5 || !csrf()) return;
    sent++;
    fetch('/api/miniapp/client-error', {
      method: 'POST', credentials: 'same-origin', keepalive: true,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ feature, csrf_token: csrf(), error_type: String(errorType || 'ClientError').replace(/[^A-Za-z0-9_.-]/g, '').slice(0, 80), stage, correlation_id: correlation() })
    }).catch(() => {});
  };
  window.addEventListener('error', (event) => report(event.error?.name || 'ScriptError', event.target === window ? 'runtime' : 'resource'));
  window.addEventListener('unhandledrejection', (event) => report(event.reason?.name || 'UnhandledRejection', 'promise'));
})();
