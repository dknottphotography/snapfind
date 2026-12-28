/* Dknott service worker — install support only.
 *
 * SECURITY RULE: this worker must NEVER cache API responses, auth,
 * gallery/event pages, photos, videos or signed URLs. It caches ONLY
 * the small allowlist below (offline page, manifest, app icons, logo,
 * favicon). Every other request — same-origin or cross-origin, page,
 * script, API or media — goes straight to the network untouched and
 * is never stored. Navigations are network-first; the cached offline
 * page is shown only when the network fails.
 *
 * Bump CACHE_VERSION whenever the allowlist assets change; old caches
 * are deleted on activate.
 */
const CACHE_VERSION = "v5";
const CACHE_NAME = `dknott-pwa-${CACHE_VERSION}`;
// Vercel cleanUrls serves public/offline.html at /offline;
// /offline.html itself 404s in production, which would fail precache.
const OFFLINE_URL = "/offline";

const PRECACHE_URLS = [
  OFFLINE_URL,
  "/offline.js",
  "/manifest.webmanifest",
  "/icons/icon-192.png",
  "/icons/icon-512.png",
  "/icons/icon-maskable-512.png",
  "/apple-touch-icon.png",
  "/dknott-logo-round.svg",
  "/favicon.svg",
];
const PRECACHE_PATHS = new Set(PRECACHE_URLS);

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE_NAME)
      .then(async (cache) => {
        // Per-asset precache: one missing/renamed icon must not kill
        // install. Only the offline page is required; the rest are
        // best-effort. Cache only verified responses: no redirects,
        // and the content type must match the asset (a hijacked/
        // misrouted response must never become the offline page).
        const results = await Promise.allSettled(
          PRECACHE_URLS.map(async (url) => {
            const response = await fetch(url, { redirect: "error" });
            if (!response.ok || response.redirected) {
              throw new Error(`precache rejected: ${url}`);
            }
            const type = response.headers.get("content-type") || "";
            const expected = url.endsWith(".png") ? "image/png"
              : url.endsWith(".svg") ? "image/svg+xml"
              : url.endsWith(".js") ? "javascript"
              : url.endsWith(".webmanifest") ? "json"
              : "text/html";
            if (!type.includes(expected)) {
              throw new Error(`precache wrong type: ${url} ${type}`);
            }
            await cache.put(url, response);
          })
        );
        const offline = results[PRECACHE_URLS.indexOf(OFFLINE_URL)];
        if (offline.status === "rejected") throw offline.reason;
      })
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key !== CACHE_NAME)
            .map((key) => caches.delete(key))
        )
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const { request } = event;

  // Only plain GETs are ever considered; uploads, logins and every
  // other method pass through untouched.
  if (request.method !== "GET") return;

  const url = new URL(request.url);

  // Cross-origin (API Gateway, S3 photos/videos, Cloudinary, fonts):
  // never intercept, never cache.
  if (url.origin !== self.location.origin) return;

  // Page navigations: network-first, never cached. Offline fallback
  // page only when the network is unreachable.
  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request).catch(async () => {
        const cache = await caches.open(CACHE_NAME);
        const offline = await cache.match(OFFLINE_URL);
        return (
          offline ||
          new Response("You are offline. Reconnect and try again.", {
            status: 503,
            headers: { "Content-Type": "text/plain; charset=utf-8" },
          })
        );
      })
    );
    return;
  }

  // Allowlisted static assets only (icons, manifest, offline page,
  // logo, favicon): network-first so updates land immediately, cache
  // as fallback. Query strings are not allowlisted, so signed or
  // versioned URLs can never enter the cache through this path.
  if (PRECACHE_PATHS.has(url.pathname) && !url.search) {
    event.respondWith(
      fetch(request)
        .then((response) => {
          if (response.ok && !response.redirected) {
            const copy = response.clone();
            caches
              .open(CACHE_NAME)
              .then((cache) => cache.put(url.pathname, copy))
              .catch(() => {});
          }
          return response;
        })
        .catch(async () => {
          const cache = await caches.open(CACHE_NAME);
          const cached = await cache.match(url.pathname);
          return cached || Response.error();
        })
    );
    return;
  }

  // Everything else same-origin — /api/*, gallery and event pages,
  // JS/CSS chunks, media — is left to the network and never cached.
});
