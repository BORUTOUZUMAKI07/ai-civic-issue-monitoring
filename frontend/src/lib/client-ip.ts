/**
 * Signed client-IP forwarding from the Next.js BFF to the backend.
 *
 * The backend is publicly reachable, so it cannot trust a caller-supplied
 * `X-Client-IP`; a spoofed value would let one caller rotate rate-limit
 * buckets. Instead the BFF derives the real browser address from the forwarding
 * headers Vercel sets, signs it with a secret shared only with the backend
 * (HMAC-SHA256), and sends both. The backend trusts the IP only when the
 * signature verifies and the value parses as an IP address.
 *
 * `X-Real-IP` is preferred: Vercel sets it to the connecting client and
 * overwrites any client-supplied value. `X-Forwarded-For`'s left-most entry is
 * the fallback for other deployments. If the secret is unset nothing is added,
 * and the backend keeps its peer/trusted-proxy fallback.
 */

function firstHeaderValue(request: Request, name: string): string | undefined {
  const raw = request.headers.get(name)
  if (!raw) return undefined
  const first = raw.split(",")[0]?.trim()
  return first || undefined
}

/** The browser IP as the platform reports it, or `undefined` if absent. */
export function clientIpFromRequest(request: Request): string | undefined {
  return (
    firstHeaderValue(request, "x-real-ip") || firstHeaderValue(request, "x-forwarded-for")
  )
}

async function hmacSha256Hex(secret: string, value: string): Promise<string> {
  const encoder = new TextEncoder()
  const key = await crypto.subtle.importKey(
    "raw",
    encoder.encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  )
  const digest = await crypto.subtle.sign("HMAC", key, encoder.encode(value))
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("")
}

/**
 * Headers proving the real client IP to the backend.
 *
 * Returns an empty object when no secret is configured or no platform header is
 * present, so the outgoing request is unchanged in local development.
 */
export async function signedClientIpHeaders(request: Request): Promise<Record<string, string>> {
  const secret = process.env.CLIENT_IP_HMAC_SECRET
  if (!secret) return {}

  const ip = clientIpFromRequest(request)
  if (!ip) return {}

  return {
    "X-Client-IP": ip,
    "X-Client-IP-Signature": await hmacSha256Hex(secret, ip),
  }
}
