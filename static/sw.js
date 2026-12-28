// Page hamesha server se aata hai; app band ho toh saved page dikhta hai.
const SHELL = 'shell-2';
self.addEventListener('install', e => e.waitUntil(caches.open(SHELL).then(c => c.add('/')).then(() => self.skipWaiting())));
self.addEventListener('activate', e => e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== SHELL).map(k => caches.delete(k)))).then(() => self.clients.claim())));
self.addEventListener('fetch', e => {
  if (e.request.mode === 'navigate' && new URL(e.request.url).pathname === '/')
    e.respondWith(fetch(e.request).catch(() => caches.match('/')));
});
