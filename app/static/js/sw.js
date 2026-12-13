// ApplyFlow service worker (version __VERSION__).
// Static files: cache-first (their URLs change when the file changes). Pages: network only, never cached, because
// they hold private data; when the network fails, /offline is shown and fills itself from IndexedDB.
var CACHE = "applyflow-__VERSION__";
var ASSETS = __ASSETS__;

self.addEventListener("install", function (e) {
  e.waitUntil(caches.open(CACHE).then(function (c) { return c.addAll(ASSETS); }).then(function () { return self.skipWaiting(); }));
});

self.addEventListener("activate", function (e) {
  e.waitUntil(caches.keys().then(function (keys) {
    return Promise.all(keys.filter(function (k) { return k.indexOf("applyflow-") === 0 && k !== CACHE; }).map(function (k) { return caches.delete(k); }));
  }).then(function () { return self.clients.claim(); }));
});

self.addEventListener("fetch", function (e) {
  var req = e.request;
  if (req.method !== "GET") return;
  var url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (req.mode === "navigate") {
    e.respondWith(fetch(req).catch(function () {
      return caches.match("/offline").then(function (r) {
        return r || new Response("<!doctype html><title>Offline</title><p>You're offline.</p>", { headers: { "Content-Type": "text/html; charset=utf-8" } });
      });
    }));
    return;
  }
  if (url.pathname.indexOf("/static/") === 0) {
    e.respondWith(caches.match(req).then(function (hit) {
      return hit || fetch(req).then(function (res) {
        if (res.ok && url.search) { var copy = res.clone(); caches.open(CACHE).then(function (c) { c.put(req, copy); }); }
        return res;
      });
    }));
  }
});

self.addEventListener("message", function (e) {
  if (e.data === "refresh-offline-page") {
    caches.open(CACHE).then(function (c) { return c.add("/offline"); }).catch(function () {});
  }
});
