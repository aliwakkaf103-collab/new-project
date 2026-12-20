const CACHE = "rex-v1-static-v23";
// Only old caches proven to be Rex's (v13–v21, names shipped on main
// before this change) are cleaned up on activate. Anything else on the
// origin (other apps, older-named, unknown/future names) is left alone.
const OLD_CACHES = ["rex-v1-static-v13", "rex-v1-static-v14", "rex-v1-static-v15", "rex-v1-static-v16", "rex-v1-static-v17", "rex-v1-static-v18", "rex-v1-static-v19", "rex-v1-static-v20", "rex-v1-static-v21", "rex-v1-static-v22"];
const ASSETS = [
  "./",
  "./index.html",
  "./styles.css?v=23",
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
        .catch(() => caches.open(CACHE).then((cache) => cache.match("./index.html"))),
    );
    return;
  }
  // Reads are scoped to the current Rex cache only: an entry with the
  // same URL in another cache on this origin is never served.
  event.respondWith(
    caches.open(CACHE).then((cache) => cache.match(request).then((cached) => cached || fetch(request).then((response) => {
      if (response.ok) cache.put(request, response.clone());
      return response;
    }))),
  );
});
