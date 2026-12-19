const CACHE = "rex-v1-static-v14";
// Only these known old Rex-owned caches are cleaned up on activate.
// Anything else on the origin (other apps, unknown/future names) is left alone.
const OLD_CACHES = [
  "rex-v1-static-v1", "rex-v1-static-v2", "rex-v1-static-v3",
  "rex-v1-static-v4", "rex-v1-static-v5", "rex-v1-static-v6",
  "rex-v1-static-v7", "rex-v1-static-v8", "rex-v1-static-v9",
  "rex-v1-static-v10", "rex-v1-static-v11", "rex-v1-static-v12",
  "rex-v1-static-v13",
];
const ASSETS = [
  "./",
  "./index.html",
  "./styles.css?v=14",
  "./app.js",
  "./manifest.webmanifest",
  "./icon.svg",
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(ASSETS)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((key) => OLD_CACHES.includes(key)).map((key) => caches.delete(key))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  const url = new URL(request.url);
  const isApi = url.pathname === "/api" || url.pathname.startsWith("/api/");
  if (request.method !== "GET" || url.origin !== self.location.origin || isApi) return;
  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request)
        .then((response) => {
          const copy = response.clone();
          caches.open(CACHE).then((cache) => cache.put("./index.html", copy));
          return response;
        })
        .catch(() => caches.match("./index.html")),
    );
    return;
  }
  event.respondWith(
    caches.match(request).then((cached) => cached || fetch(request).then((response) => {
      if (response.ok) caches.open(CACHE).then((cache) => cache.put(request, response.clone()));
      return response;
    })),
  );
});
