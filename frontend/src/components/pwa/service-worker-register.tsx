"use client"

import { useEffect } from "react"

/**
 * Registers the service worker that makes the app installable and provides the
 * offline shell. Registration is production-only: a worker in `next dev` would
 * cache stale dev assets and is hard to invalidate.
 */
export function ServiceWorkerRegister() {
  useEffect(() => {
    if (process.env.NODE_ENV !== "production") return
    if (!("serviceWorker" in navigator)) return

    const register = () => {
      navigator.serviceWorker
        .register("/sw.js", { scope: "/", updateViaCache: "none" })
        .catch((error) => {
          console.error("Service worker registration failed", error)
        })
    }

    // Wait for the page to be interactive so registration never competes with
    // the first paint on a slow phone connection.
    if (document.readyState === "complete") {
      register()
      return
    }

    window.addEventListener("load", register, { once: true })
    return () => window.removeEventListener("load", register)
  }, [])

  return null
}
