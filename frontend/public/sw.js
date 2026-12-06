/*
 * CivicPulse service worker.
 *
 * Scope is deliberately narrow: it exists so the app is installable and so an
 * already-visited shell can explain an offline state. It never caches API
 * responses or authenticated page HTML — a stale dashboard would be worse than
 * an honest offline page, and caching per-user HTML on a shared device is a
 * privacy leak. Only the public landing page, the offline shell, icons and
 * hashed `/_next/static/` assets are stored.
 *
 * Bump VERSION whenever this file changes so old caches are dropped on activate.
 */
const VERSION = "v1"
const STATIC_CACHE = `civicpulse-static-${VERSION}`
const PAGE_CACHE = `civicpulse-pages-${VERSION}`
const OFFLINE_URL = "/offline"

const PRECACHE_URLS = [
  OFFLINE_URL,
  "/icons/icon-192.png",
  "/icons/icon-512.png",
  "/icons/maskable-512.png",
  "/icons/apple-touch-icon.png",
  "/favicon.svg",
]

self.addEventListener("install", (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(STATIC_CACHE)
      // Add entries individually: one missing icon must not block the whole
      // install (and therefore installability) on a flaky connection.
      await Promise.all(
        PRECACHE_URLS.map(async (url) => {
          try {
            const response = await fetch(new Request(url, { cache: "reload" }))
            if (response.ok) await cache.put(url, response)
          } catch {
            // Ignore; the next install/activate pass can fill the gap.
          }
        }),
      )
      await self.skipWaiting()
    })(),
  )
})

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const keys = await caches.keys()
      await Promise.all(
        keys
          .filter((key) => !key.endsWith(VERSION))
          .map((key) => caches.delete(key)),
      )
      await self.clients.claim()
    })(),
  )
})

self.addEventListener("fetch", (event) => {
  const request = event.request
  if (request.method !== "GET") return

  const url = new URL(request.url)
  if (url.origin !== self.location.origin) return
  // The BFF (`/api/*`) owns auth, fresh data and rate limiting. Never touch it.
  if (url.pathname.startsWith("/api/")) return

  if (request.mode === "navigate") {
    event.respondWith(networkFirstPage(request))
    return
  }

  if (url.pathname.startsWith("/_next/static/")) {
    event.respondWith(cacheFirst(request))
    return
  }

  if (
    url.pathname.startsWith("/icons/") ||
    url.pathname === "/favicon.svg" ||
    url.pathname === "/manifest.webmanifest"
  ) {
    event.respondWith(staleWhileRevalidate(request))
  }
})

async function networkFirstPage(request) {
  const url = new URL(request.url)
  try {
    const response = await fetch(request)
    // Cache the public landing page only; authenticated HTML stays network-only.
    if (response.ok && url.pathname === "/") {
      const cache = await caches.open(PAGE_CACHE)
      await cache.put("/", response.clone())
    }
    return response
  } catch {
    if (url.pathname === "/") {
      const cachedHome = await caches.match("/")
      if (cachedHome) return cachedHome
    }
    const offline = await caches.match(OFFLINE_URL)
    if (offline) return offline
    return new Response("You are offline.", {
      status: 503,
      headers: { "Content-Type": "text/plain; charset=utf-8" },
    })
  }
}

async function cacheFirst(request) {
  const cached = await caches.match(request)
  if (cached) return cached
  const response = await fetch(request)
  if (response.ok) {
    const cache = await caches.open(STATIC_CACHE)
    await cache.put(request, response.clone())
  }
  return response
}

async function staleWhileRevalidate(request) {
  const cache = await caches.open(STATIC_CACHE)
  const cached = await cache.match(request)
  const network = fetch(request)
    .then(async (response) => {
      if (response.ok) await cache.put(request, response.clone())
      return response
    })
    .catch(() => cached)
  return cached || network
}
