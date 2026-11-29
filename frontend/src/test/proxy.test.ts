/**
 * Next.js 16 proxy tests for the session guard.
 *
 * A signed-in visitor must not be able to start a second OAuth flow from a bare
 * /login visit, but the one-time handoff code (and explicit auth errors) still
 * need to render so a failed attempt can explain itself. Anonymous navigation
 * to a protected path must still land on login.
 *
 * @vitest-environment node
 */
import { describe, expect, it } from "vitest"
import { NextRequest } from "next/server"
import { proxy } from "../proxy"

function req(path: string, cookies: Record<string, string> = {}) {
  const headers = new Headers()
  const cookie = Object.entries(cookies).map(([key, value]) => `${key}=${value}`).join("; ")
  if (cookie) headers.set("cookie", cookie)
  return new NextRequest(new URL(path, "http://localhost:3000"), { headers })
}

describe("session proxy", () => {
  it("redirects anonymous protected requests to login", () => {
    const res = proxy(req("/dashboard"))
    expect(res.status).toBe(307)
    expect(res.headers.get("location")).toContain("/login?redirect=%2Fdashboard")
  })

  it("allows authenticated protected requests", () => {
    expect(proxy(req("/dashboard", { session_active: "1" })).status).toBe(200)
  })

  it("allows anonymous login visits", () => {
    expect(proxy(req("/login")).status).toBe(200)
  })

  it("bounces signed-in visitors away from a bare /login", () => {
    const res = proxy(req("/login", { session_active: "1" }))
    expect(res.status).toBe(307)
    expect(res.headers.get("location")).toBe("http://localhost:3000/dashboard")
  })

  it.each(["code=handoff", "error=oauth", "oauth=2fa", "message=denied", "expired=1"])(
    "lets an authenticated /login result render (%s)",
    (query) => {
      const res = proxy(req(`/login?${query}`, { session_active: "1" }))
      expect(res.status).toBe(200)
      expect(res.headers.get("location")).toBeNull()
    },
  )
})
