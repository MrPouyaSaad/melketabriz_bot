/* AI Chat CRM service worker.
   No sensitive data is cached. Never cache /auth/, /api/ or non-GET.
   On localhost this worker does nothing: it unregisters itself, so a stale
   worker from an earlier run can never block a page (ERR_FAILED). */
const C = 'aiccrm-shell-v3';
const _isLocal = location.hostname === 'localhost' || location.hostname === '127.0.0.1';

self.addEventListener('install', function (e) { self.skipWaiting(); });

self.addEventListener('activate', function (e) {
  e.waitUntil(
    caches.keys().then(function (keys) {
      return Promise.all(keys.filter(function (k) { return _isLocal || k !== C; }).map(function (k) { return caches.delete(k); }));
    }).then(function () { return self.clients.claim(); })
      .then(function () { if (_isLocal) return self.registration.unregister(); })
  );
});

self.addEventListener('fetch', function (e) {
  if (_isLocal) return;
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET' || u.pathname.startsWith('/auth/') || u.pathname.startsWith('/api/')) return;
  e.respondWith(fetch(e.request).catch(function () { return caches.match(e.request); }));
});
