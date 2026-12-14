/* Kinloop caches public app-shell assets; API and personal data remain online-only. */
'use strict';

const STATIC_CACHE = 'kinloop-static-v2';
const STATIC_ASSETS = [
  '/manifest.webmanifest',
  '/icons/kinloop-180.png',
  '/icons/kinloop-192.png',
  '/icons/kinloop-512.png',
  '/icons/kinloop-maskable-512.png'
];
const STATIC_PATHS = new Set(STATIC_ASSETS);

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(STATIC_CACHE).then(async (cache) => {
    await cache.addAll(STATIC_ASSETS);
    try { const response = await fetch('/'); if (response.ok && response.type === 'basic') await cache.put('/index.html', response.clone()); } catch {}
  }));
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(
      keys.filter((key) => key.startsWith('kinloop-static-') && key !== STATIC_CACHE)
        .map((key) => caches.delete(key))
    )).then(() => self.clients.claim())
  );
});

// Keep the public app shell available for offline navigation. API responses are never cached.
self.addEventListener('fetch', (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== 'GET' || url.origin !== self.location.origin) return;
  if (request.mode === 'navigate' && url.pathname === '/' && !url.search) {
    event.respondWith((async () => {
      const cache = await caches.open(STATIC_CACHE);
      try {
        const response = await fetch(request);
        if (response.ok && response.type === 'basic') await cache.put('/index.html', response.clone());
        return response;
      } catch (error) {
        const fallback = await cache.match(request) || await cache.match('/index.html') || await cache.match('/');
        if (fallback) return fallback;
        throw error;
      }
    })());
    return;
  }
  if (!STATIC_PATHS.has(url.pathname)) return;
  event.respondWith(caches.open(STATIC_CACHE).then(async (cache) => {
    const cached = await cache.match(request);
    if (cached) return cached;
    const response = await fetch(request);
    if (response.ok && response.type === 'basic') await cache.put(request, response.clone());
    return response;
  }));
});
