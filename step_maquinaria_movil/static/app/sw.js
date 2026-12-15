const CACHE = "steps-maq-shell-v2";
const SHELL = ["index.html", "style.css", "app.js", "manifest.webmanifest"].map(
  (path) => new URL(path, self.registration.scope).href,
);

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys().then((keys) => Promise.all(
    keys.filter((name) => name.startsWith("steps-maq-shell-") && name !== CACHE)
      .map((name) => caches.delete(name)),
  )));
});

self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") return;
  const shellUrl = new URL(event.request.url);
  shellUrl.search = "";
  if (!SHELL.includes(shellUrl.href)) return;
  event.respondWith(fetch(event.request).catch(() => caches.match(shellUrl.href)));
});
