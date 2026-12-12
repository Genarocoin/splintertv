// Service worker mínimo para cumplir requisito de PWA
self.addEventListener('install', e => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', e => {
  // Estrategia: red primero, caché como respaldo
  e.respondWith(
    fetch(e.request).catch(() => caches.match(e.request))
  );
});
