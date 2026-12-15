/* Domik – Service Worker: startet die App auch ohne Verbindung zum Mac (nur über https, z. B. Tailscale). */
const C = "domik-v2";
const SHELL = ["/", "/icon.png", "/manifest.webmanifest"];
self.addEventListener("install", e => { e.waitUntil(caches.open(C).then(c => c.addAll(SHELL)).then(() => self.skipWaiting())); });
self.addEventListener("activate", e => { e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== C).map(k => caches.delete(k)))).then(() => self.clients.claim())); });
self.addEventListener("fetch", e => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.origin !== location.origin) return;
  if (u.pathname.startsWith("/api/file/")) return;                     // Musik kommt aus dem Gerätespeicher der App
  const netFirst = u.pathname === "/" || u.pathname === "/api/library" || u.pathname === "/api/user" || u.pathname === "/api/status";
  const cacheFirst = u.pathname.startsWith("/api/cover/") || SHELL.includes(u.pathname);
  if (!netFirst && !cacheFirst) return;
  e.respondWith((async () => {
    const c = await caches.open(C);
    const key = u.pathname === "/api/user" ? new Request(e.request.url) : e.request;
    if (cacheFirst && !netFirst) { const hit = await c.match(key); if (hit) return hit; }
    try { const r = await fetch(e.request); if (r.ok) c.put(key, r.clone()); return r; }
    catch (err) { const hit = await c.match(key); if (hit) return hit; throw err; }
  })());
});
