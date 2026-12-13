// Caches the UI shell so the PWA opens instantly. API calls always go to the network.
const CACHE = "cmfdesk-v12";
const SHELL = ["/", "/index.html", "/style.css", "/app.js", "/charts.js", "/health.js", "/body.js", "/news.js", "/workout.js",
  "/manifest.json", "/icon.svg"];

self.addEventListener("install", (e) => e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL))));
self.addEventListener("activate", (e) => e.waitUntil(
  caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
));
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (url.pathname.startsWith("/api") || url.pathname === "/ws") return;
  e.respondWith(fetch(e.request).catch(() => caches.match(e.request)));
});
