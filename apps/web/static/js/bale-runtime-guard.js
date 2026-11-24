/* Guard the official Bale SDK when a Mini App is previewed outside Bale. */
(() => {
  'use strict';

  const webApp = globalThis.Bale?.WebApp;
  const inBaleWebView = Boolean(
    webApp &&
    (webApp.isMiniAppSupported === true ||
      (typeof webApp.initData === 'string' && webApp.initData.trim()))
  );

  globalThis.Advisor24MiniAppRuntime = Object.freeze({
    inBaleWebView,
    hasInitData: Boolean(webApp?.initData),
  });

  // The official SDK's ready/expand methods use the native Bale bridge
  // outside a Bale WebView. Never invoke that bridge during local browser
  // previews; this does not create initData or change server authentication.
  if (webApp && !inBaleWebView) {
    webApp.ready = () => {};
    webApp.expand = () => {};
  }

  if (!inBaleWebView) {
    globalThis.addEventListener('DOMContentLoaded', () => {
      const root = document.body;
      if (!root || root.querySelector('[data-bale-runtime-diagnostic]')) return;
      const diagnostic = document.createElement('div');
      diagnostic.className = 'notice diagnostic';
      diagnostic.dataset.baleRuntimeDiagnostic = 'true';
      diagnostic.setAttribute('role', 'status');
      diagnostic.textContent = 'محیط WebView رسمی بله شناسایی نشد؛ در مرورگر محلی initData تولید نمی‌شود و احراز هویت فقط با challenge یک‌بارمصرف سرور انجام می‌شود.';
      root.prepend(diagnostic);
    }, {once: true});
  }
})();
