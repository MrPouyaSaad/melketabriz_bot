/* No sensitive data is cached. Never cache /auth/, /api/ or non-GET. */
const C='aiccrm-shell-v1';
self.addEventListener('install',e=>{self.skipWaiting()});
self.addEventListener('activate',e=>{e.waitUntil(caches.keys().then(k=>Promise.all(k.filter(x=>x!==C).map(x=>caches.delete(x)))).then(()=>self.clients.claim()))});
self.addEventListener('fetch',e=>{
  const u=new URL(e.request.url);
  if(e.request.method!=='GET'||u.pathname.startsWith('/auth/')||u.pathname.startsWith('/api/'))return;
  e.respondWith(fetch(e.request).catch(()=>caches.match(e.request)));
});
