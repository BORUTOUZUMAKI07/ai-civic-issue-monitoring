/**
 * Tests for the Next.js API proxy route handler.
 *
 * This route is a security boundary, not a passthrough: it enforces a path
 * allowlist, an unauthenticated-call guard, and body-size ceilings. Each of
 * those is exercised here, plus the two behaviours added in the hardening
 * pass:
 *
 *  - `BACKEND_URL` (server-only) is preferred over the browser-facing
 *    `NEXT_PUBLIC_API_URL`. Inside Docker Compose the latter points at
 *    `localhost:8000`, which is the frontend container itself — every
 *    proxied call would 502.
 *  - Oversized bodies are refused with 413 *before* buffering, because
 *    `request.arrayBuffer()` would otherwise pull the whole payload into
 *    the Next.js process's memory.
 *  - Mutating requests need a same-origin Origin (scheme and host), and a hung
 *    backend call is cut off with a 504 instead of hanging the function.
 *
 * The handler is imported directly and given a real `NextRequest`; `fetch`
 * is mocked so we can assert on the outgoing URL and never touch a socket.
 *
 * @vitest-environment node
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { NextRequest } from "next/server"
import { createHmac } from "node:crypto"

const API = "/api/proxy"

const fetchMock = vi.fn()

function jsonRes(body: unknown, status = 200, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", ...headers },
  })
}

/**
 * Import the route handler fresh each time so the module-level `BACKEND`
 * constant is re-evaluated against the current stubbed env. Without this the
 * first import wins and the env assertions would silently read a stale value.
 */
async function loadHandlers() {
  vi.resetModules()
  const mod = await import("@/app/api/proxy/[...path]/route")
  return mod as {
    GET: (req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) => Promise<Response>
    POST: (req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) => Promise<Response>
  }
}

function ctx(...path: string[]) {
  return { params: Promise.resolve({ path }) }
}

/**
 * The subset of request options these tests actually use. `NextRequest`'s own
 * init type is not exported, and `RequestInit` differs from it on `signal`
 * (`AbortSignal | null`), so a literal alias keeps both call sites type-safe
 * without a cast.
 */
type ReqInit = {
  method?: string
  body?: BodyInit | null
  headers?: HeadersInit
}

function req(url: string, init: ReqInit = {}) {
  const headers = new Headers(init.headers)
  // Browsers send Origin on state-changing requests and the proxy now refuses
  // them without one. A real Next request always has Host too, but constructing
  // one from a URL in a test does not set it. Tests override both when probing
  // the guard.
  if (!headers.has("origin")) headers.set("origin", "http://localhost:3000")
  if (!headers.has("host")) headers.set("host", "localhost:3000")
  return new NextRequest(new URL(url, "http://localhost:3000"), { ...init, headers })
}

/**
 * A request that carries an access-token cookie.
 *
 * Needed for any protected route: `issues`, `wards` etc. are not public
 * prefixes, so the proxy's guard 401s *before* the backend is contacted.
 * Attaching the cookie is what lets a test reach the code under test — and
 * its absence is what the guard tests rely on.
 */
function authedReq(url: string, init: ReqInit = {}) {
  const r = req(url, init)
  vi.spyOn(r.cookies, "get").mockReturnValue({ name: "access_token", value: "tok" })
  return r
}

/**
 * A request carrying several named cookies.
 *
 * `cookies.get(name)` must answer per name, unlike `authedReq` above which
 * always returns the access token. Used by the cookie-relay tests, where the
 * whole point is *which* cookies reach the backend.
 */
function cookieReq(url: string, cookies: Record<string, string>, init: ReqInit = {}) {
  const r = req(url, init)
  vi.spyOn(r.cookies, "get").mockImplementation(((
    ...args: [string] | [{ name: string }]
  ) => {
    const name = typeof args[0] === "string" ? args[0] : args[0].name
    return name in cookies
      ? ({ name, value: cookies[name] } as ReturnType<typeof r.cookies.get>)
      : undefined
  }) as typeof r.cookies.get)
  return r
}

beforeEach(() => {
  vi.stubEnv("BACKEND_URL", "http://backend:8000")
  // No signing unless a test opts in, so the outgoing header set is
  // deterministic regardless of the developer's local .env.local.
  vi.stubEnv("CLIENT_IP_HMAC_SECRET", "")
  fetchMock.mockReset()
  vi.stubGlobal("fetch", fetchMock)
})

afterEach(() => {
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
})

describe("proxy: backend URL resolution", () => {
  it("uses BACKEND_URL over NEXT_PUBLIC_API_URL for server-side calls", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", "http://localhost:8000")
    fetchMock.mockResolvedValue(jsonRes({ ok: true }))

    const { GET } = await loadHandlers()
    await GET(authedReq(`${API}/issues?limit=1`), ctx("issues"))

    expect(fetchMock).toHaveBeenCalledTimes(1)
    const target = fetchMock.mock.calls[0][0] as string
    expect(target).toBe("http://backend:8000/api/v1/issues?limit=1")
    expect(target).not.toContain("localhost")
  })

  it("falls back to NEXT_PUBLIC_API_URL when BACKEND_URL is unset", async () => {
    vi.stubEnv("BACKEND_URL", "")
    vi.stubEnv("NEXT_PUBLIC_API_URL", "http://example.internal:9000")
    fetchMock.mockResolvedValue(jsonRes({ ok: true }))

    const { GET } = await loadHandlers()
    await GET(authedReq(`${API}/wards`), ctx("wards"))

    expect((fetchMock.mock.calls[0][0] as string).startsWith("http://example.internal:9000/")).toBe(true)
  })
})

describe("proxy: path allowlist", () => {
  it("rejects traversal that would escape /api/v1", async () => {
    fetchMock.mockResolvedValue(jsonRes({}))
    const { GET } = await loadHandlers()

    // `..` arrives decoded from the URL, not percent-encoded.
    const res = await GET(req(`${API}/issues/../../uploads/secret.png`), ctx("issues", "..", "..", "uploads", "secret.png"))
    expect(res.status).toBe(400)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("rejects a first segment outside the allowlist", async () => {
    fetchMock.mockResolvedValue(jsonRes({}))
    const { GET } = await loadHandlers()

    const res = await GET(req(`${API}/internal/debug`), ctx("internal", "debug"))
    expect(res.status).toBe(404)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("allows a known router prefix", async () => {
    fetchMock.mockResolvedValue(jsonRes({ items: [] }))
    const { GET } = await loadHandlers()

    const res = await GET(authedReq(`${API}/issues`), ctx("issues"))
    expect(res.status).toBe(200)
    expect(fetchMock.mock.calls[0][0]).toContain("/api/v1/issues")
  })
})

describe("proxy: unauthenticated guard", () => {
  it("401s a protected route with no access token", async () => {
    fetchMock.mockResolvedValue(jsonRes({}))
    const { GET } = await loadHandlers()

    const res = await GET(req(`${API}/issues`), ctx("issues"))
    expect(res.status).toBe(401)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("permits a public route without a token", async () => {
    fetchMock.mockResolvedValue(jsonRes({ detail: "ok" }))
    const { POST } = await loadHandlers()

    const res = await POST(
      req(`${API}/auth/login`, { method: "POST", body: JSON.stringify({ email: "a@b.c" }) }),
      ctx("auth", "login"),
    )
    expect(res.status).toBe(200)
    expect(fetchMock).toHaveBeenCalled()
  })
})

describe("proxy: CSRF origin guard", () => {
  it("accepts a same-origin mutating request", async () => {
    fetchMock.mockResolvedValue(jsonRes({ ok: true }))
    const { POST } = await loadHandlers()

    const res = await POST(
      req(`${API}/auth/login`, { method: "POST", body: "{}" }),
      ctx("auth", "login"),
    )
    expect(res.status).toBe(200)
  })

  it("rejects a mutating request with no Origin header", async () => {
    fetchMock.mockResolvedValue(jsonRes({}))
    const { POST } = await loadHandlers()

    const r = req(`${API}/auth/login`, { method: "POST", body: "{}" })
    r.headers.delete("origin")
    const res = await POST(r, ctx("auth", "login"))

    expect(res.status).toBe(403)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("rejects a cross-origin mutating request", async () => {
    fetchMock.mockResolvedValue(jsonRes({}))
    const { POST } = await loadHandlers()

    const res = await POST(
      req(`${API}/auth/login`, {
        method: "POST",
        body: "{}",
        headers: { origin: "https://evil.example" },
      }),
      ctx("auth", "login"),
    )

    expect(res.status).toBe(403)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("rejects a scheme downgrade even when the host matches", async () => {
    fetchMock.mockResolvedValue(jsonRes({}))
    const { POST } = await loadHandlers()

    const res = await POST(
      req(`${API}/auth/login`, {
        method: "POST",
        body: "{}",
        headers: { origin: "http://localhost:3000", "x-forwarded-proto": "https" },
      }),
      ctx("auth", "login"),
    )

    expect(res.status).toBe(403)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("accepts a matching origin whose explicit default port is omitted", async () => {
    fetchMock.mockResolvedValue(jsonRes({ ok: true }))
    const { POST } = await loadHandlers()

    const res = await POST(
      req(`${API}/auth/login`, {
        method: "POST",
        body: "{}",
        headers: {
          origin: "https://app.test",
          "x-forwarded-proto": "https",
          "x-forwarded-host": "app.test:443",
        },
      }),
      ctx("auth", "login"),
    )

    expect(res.status).toBe(200)
  })

  it("does not apply the Origin check to reads", async () => {
    fetchMock.mockResolvedValue(jsonRes({ items: [] }))
    const { GET } = await loadHandlers()

    const res = await GET(
      authedReq(`${API}/issues`, { headers: { origin: "https://evil.example" } }),
      ctx("issues"),
    )

    expect(res.status).toBe(200)
    expect(fetchMock).toHaveBeenCalled()
  })
})

describe("proxy: backend timeout", () => {
  it("returns 504 when the backend fetch times out", async () => {
    fetchMock.mockRejectedValue(new DOMException("timed out", "TimeoutError"))
    const { GET } = await loadHandlers()

    const res = await GET(authedReq(`${API}/issues`), ctx("issues"))

    expect(res.status).toBe(504)
    expect(await res.json()).toEqual({ detail: "Backend request timed out." })
  })

  it("gives fetch an abort signal so a hung call can be cut off", async () => {
    fetchMock.mockResolvedValue(jsonRes({ items: [] }))
    const { GET } = await loadHandlers()

    await GET(authedReq(`${API}/issues`), ctx("issues"))

    const init = fetchMock.mock.calls[0][1] as RequestInit
    expect(init.signal).toBeInstanceOf(AbortSignal)
  })
})

describe("proxy: body size ceilings", () => {
  it("413s a JSON body over the declared limit without reading it", async () => {
    fetchMock.mockResolvedValue(jsonRes({}))
    const { POST } = await loadHandlers()

    const over = 2 * 1024 * 1024
    const res = await POST(
      authedReq(`${API}/auth/login`, {
        method: "POST",
        body: "{}",
        headers: { "content-type": "application/json", "content-length": String(over) },
      }),
      ctx("auth", "login"),
    )

    expect(res.status).toBe(413)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("413s a multipart body over the upload limit", async () => {
    fetchMock.mockResolvedValue(jsonRes({}))
    const { POST } = await loadHandlers()

    const over = 8 * 1024 * 1024
    const res = await POST(
      authedReq(`${API}/issues/upload`, {
        method: "POST",
        body: "x",
        headers: { "content-type": "multipart/form-data; boundary=X", "content-length": String(over) },
      }),
      ctx("issues", "upload"),
    )

    expect(res.status).toBe(413)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("passes a small body through to the backend", async () => {
    fetchMock.mockResolvedValue(jsonRes({ ok: true }))
    const { POST } = await loadHandlers()

    const body = JSON.stringify({ email: "a@b.c", password: "hunter22" })
    const res = await POST(
      authedReq(`${API}/auth/login`, {
        method: "POST",
        body,
        headers: { "content-type": "application/json", "content-length": String(body.length) },
      }),
      ctx("auth", "login"),
    )

    expect(res.status).toBe(200)
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it("does not apply body limits to GET", async () => {
    fetchMock.mockResolvedValue(jsonRes({ items: [] }))
    const { GET } = await loadHandlers()

    // A large declared length on a bodyless method must not be rejected.
    const res = await GET(authedReq(`${API}/issues`, { headers: { "content-length": String(5 * 1024 * 1024) } }), ctx("issues"))

    expect(res.status).not.toBe(413)
    expect(fetchMock).toHaveBeenCalled()
  })
})

describe("proxy: cookie relay", () => {
  it("forwards only the oauth_state cookie bound to the callback's state", async () => {
    // A single `oauth_state` cookie broke concurrent sign-ins: starting Google
    // and then GitHub overwrote the first flow's nonce, so the first callback
    // failed with "Invalid OAuth state". Each authorize now sets a state-scoped
    // cookie, and the proxy must relay exactly that one.
    const state = "state_abc123456789"
    fetchMock.mockResolvedValue(jsonRes({ ok: true }))
    const { GET } = await loadHandlers()

    await GET(
      cookieReq(`${API}/auth/oauth/google/callback?code=x&state=${state}`, {
        [`oauth_state_${state}`]: "nonce-abc",
        oauth_state_other123456: "nonce-other",
        oauth_state: "stale-nonce",
      }),
      ctx("auth", "oauth", "google", "callback"),
    )

    const headers = fetchMock.mock.calls[0][1].headers as Record<string, string>
    expect(headers.Cookie).toContain(`oauth_state_${state}=nonce-abc`)
    expect(headers.Cookie).not.toContain("nonce-other")
    expect(headers.Cookie).not.toContain("stale-nonce")
  })

  it("falls back to the legacy oauth_state cookie for an in-flight flow", async () => {
    // Authorize responses deployed before the state-scoped cookie change are
    // still valid for ten minutes; those browsers only hold the legacy cookie.
    fetchMock.mockResolvedValue(jsonRes({ ok: true }))
    const { GET } = await loadHandlers()

    await GET(
      cookieReq(`${API}/auth/oauth/github/callback?code=x&state=state_legacy1234`, {
        oauth_state: "nonce-legacy",
      }),
      ctx("auth", "oauth", "github", "callback"),
    )

    const headers = fetchMock.mock.calls[0][1].headers as Record<string, string>
    expect(headers.Cookie).toContain("oauth_state=nonce-legacy")
  })

  it("does not leak oauth_state to unrelated routes", async () => {
    // Least privilege: only the OAuth callback reads it, so nothing else may
    // carry it. `/auth/oauth/providers` is a sibling under the same prefix and
    // must stay clean.
    fetchMock.mockResolvedValue(jsonRes({}))
    const { GET } = await loadHandlers()

    await GET(
      cookieReq(`${API}/auth/oauth/providers`, { oauth_state: "nonce-abc", access_token: "tok" }),
      ctx("auth", "oauth", "providers"),
    )

    const headers = fetchMock.mock.calls[0][1].headers as Record<string, string>
    expect(headers.Cookie).toBe("access_token=tok")
  })

  it("still forwards refresh_token only to refresh and logout", async () => {
    fetchMock.mockResolvedValue(jsonRes({}))
    const { POST } = await loadHandlers()

    await POST(
      cookieReq(`${API}/auth/refresh`, { access_token: "tok", refresh_token: "ref" }, { method: "POST" }),
      ctx("auth", "refresh"),
    )
    const headers = fetchMock.mock.calls[0][1].headers as Record<string, string>
    expect(headers.Cookie).toContain("refresh_token=ref")
  })
})

describe("proxy: client header relay", () => {
  it("forwards Idempotency-Key so backend replay works", async () => {
    // The proxy built its outgoing headers from scratch and copied only
    // Content-Type, so this header never left the browser. The backend then
    // never entered its idempotent path and a retried upload created a second
    // issue row instead of replaying the first response.
    fetchMock.mockResolvedValue(jsonRes({ id: 1 }))
    const { POST } = await loadHandlers()

    await POST(
      authedReq(`${API}/issues/upload`, {
        method: "POST",
        headers: {
          "content-type": "multipart/form-data; boundary=X",
          "idempotency-key": "abc-123",
        },
        body: "body",
      }),
      ctx("issues", "upload"),
    )

    const headers = fetchMock.mock.calls[0][1].headers as Record<string, string>
    expect(headers["Idempotency-Key"]).toBe("abc-123")
  })

  it("does not relay arbitrary client headers", async () => {
    // Forwarding the browser's whole header set would leak the very
    // credentials the proxy deliberately controls (Cookie, Authorization) and
    // let a caller override the outgoing Content-Type. Only the explicit
    // allowlist crosses the boundary.
    fetchMock.mockResolvedValue(jsonRes({}))
    const { POST } = await loadHandlers()

    await POST(
      authedReq(`${API}/issues/upload`, {
        method: "POST",
        headers: {
          "content-type": "multipart/form-data; boundary=X",
          "x-evil-header": "1",
          "x-forwarded-for": "10.0.0.1",
        },
        body: "body",
      }),
      ctx("issues", "upload"),
    )

    const headers = fetchMock.mock.calls[0][1].headers as Record<string, string>
    expect(headers["X-Evil-Header"]).toBeUndefined()
    expect(headers["x-evil-header"]).toBeUndefined()
    expect(headers["X-Forwarded-For"]).toBeUndefined()
  })
})

function sign(secret: string, ip: string): string {
  return createHmac("sha256", secret).update(ip).digest("hex")
}

describe("proxy: signed client IP forwarding", () => {
  it("signs the platform-reported client IP for the backend", async () => {
    vi.stubEnv("CLIENT_IP_HMAC_SECRET", "s3cret")
    fetchMock.mockResolvedValue(jsonRes({}))
    const { GET } = await loadHandlers()

    await GET(
      authedReq(`${API}/issues`, { headers: { "x-real-ip": "203.0.113.9" } }),
      ctx("issues"),
    )

    const headers = fetchMock.mock.calls[0][1].headers as Record<string, string>
    expect(headers["X-Client-IP"]).toBe("203.0.113.9")
    expect(headers["X-Client-IP-Signature"]).toBe(sign("s3cret", "203.0.113.9"))
  })

  it("falls back to the first X-Forwarded-For entry", async () => {
    vi.stubEnv("CLIENT_IP_HMAC_SECRET", "s3cret")
    fetchMock.mockResolvedValue(jsonRes({}))
    const { GET } = await loadHandlers()

    await GET(
      authedReq(`${API}/issues`, {
        headers: { "x-forwarded-for": "203.0.113.9, 10.0.0.1" },
      }),
      ctx("issues"),
    )

    const headers = fetchMock.mock.calls[0][1].headers as Record<string, string>
    expect(headers["X-Client-IP"]).toBe("203.0.113.9")
    expect(headers["X-Client-IP-Signature"]).toBe(sign("s3cret", "203.0.113.9"))
  })

  it("never relays a caller-supplied client IP or signature", async () => {
    // A forged X-Client-IP would otherwise let a caller rotate rate-limit
    // buckets; the BFF derives the value itself and overwrites both headers.
    vi.stubEnv("CLIENT_IP_HMAC_SECRET", "s3cret")
    fetchMock.mockResolvedValue(jsonRes({}))
    const { GET } = await loadHandlers()

    await GET(
      authedReq(`${API}/issues`, {
        headers: {
          "x-client-ip": "1.2.3.4",
          "x-client-ip-signature": "deadbeef",
          "x-real-ip": "203.0.113.9",
        },
      }),
      ctx("issues"),
    )

    const headers = fetchMock.mock.calls[0][1].headers as Record<string, string>
    expect(headers["X-Client-IP"]).toBe("203.0.113.9")
    expect(headers["X-Client-IP-Signature"]).toBe(sign("s3cret", "203.0.113.9"))
    expect(Object.values(headers)).not.toContain("1.2.3.4")
    expect(Object.values(headers)).not.toContain("deadbeef")
  })

  it("adds nothing when no secret is configured", async () => {
    fetchMock.mockResolvedValue(jsonRes({}))
    const { GET } = await loadHandlers()

    await GET(
      authedReq(`${API}/issues`, { headers: { "x-real-ip": "203.0.113.9" } }),
      ctx("issues"),
    )

    const headers = fetchMock.mock.calls[0][1].headers as Record<string, string>
    expect(headers["X-Client-IP"]).toBeUndefined()
    expect(headers["X-Client-IP-Signature"]).toBeUndefined()
  })
})

