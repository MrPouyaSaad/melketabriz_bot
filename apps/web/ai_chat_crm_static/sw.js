/* No sensitive data is cached. Never cache /auth/, /api/ or non-GET. */
/* Localhost: fully bypass. A stale worker from an earlier origin/HTTPS run
   can fail every navigation with ERR_FAILED on http://localhost. */
const C='aiccrm-shell-v2';
const _isLocal = location.hostname==='localhost'||location.hostname==='127.0.0.1';
self.addEventListener('install',e=>{self.skipWaiting()});
self.addEventListener('activate',e=>{e.waitUntil(caches.keys().then(k=>Promise.all(k.filter(x=>!_isLocal&&x!==C).map(x=>caches.delete(x)))).then(()=>self.clients.claim()).then(()=>{ if(_isLocal) self.registration.unregister(); })});
self.addEventListener('fetch',e=>{
  if(_isLocal) return;
  const u=new URL(e.request.url);
  if(e.request.method!=='GET'||u.pathname.startsWith('/auth/')||u.pathname.startsWith('/api/'))return;
  e.respondWith(fetch(e.request).catch(()=>caches.match(e.request)));
});
