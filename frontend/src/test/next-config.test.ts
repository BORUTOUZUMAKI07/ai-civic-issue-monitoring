import { describe, expect, it } from "vitest"
import nextConfig from "../../next.config"

async function csp(): Promise<string> {
  const headers = nextConfig.headers
  if (typeof headers !== "function") throw new Error("headers() is not configured")
  const entries = await headers() as Array<{ headers: Array<{ key: string; value: string }> }>
  const header = entries.flatMap((e) => e.headers).find((h) => h.key === "Content-Security-Policy")
  if (!header) throw new Error("Content-Security-Policy header missing")
  return header.value
}

describe("Next.js security configuration", () => {
  it("allows the WebSocket backend and presigned object-storage uploads", async () => {
    const connectSrc = (await csp())
      .split(";")
      .map((directive) => directive.trim())
      .find((directive) => directive.startsWith("connect-src"))

    expect(connectSrc).toBe(
      "connect-src 'self' ws: wss: https://*.storage.c-9.us-east-2.aws.neon.tech"
    )
  })
})
