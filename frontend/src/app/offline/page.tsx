import type { Metadata } from "next"
import Link from "next/link"
import { WifiOff } from "lucide-react"
import { buttonVariants } from "@/components/ui/button"

export const dynamic = "force-static"

export const metadata: Metadata = {
  title: "Offline · CivicPulse",
  description: "CivicPulse is offline. Reconnect to load live civic issues.",
}

/**
 * Offline shell served by the service worker when a navigation fails.
 *
 * Kept dependency-free on purpose: it must render from the precache alone, so
 * it does not read cookies, call the API, or rely on client-side data.
 */
export default function OfflinePage() {
  return (
    <main className="flex min-h-screen items-center justify-center bg-background px-6">
      <div className="w-full max-w-sm text-center">
        <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-gradient-to-br from-emerald-500 to-teal-600 text-white shadow-glow-primary">
          <WifiOff className="h-6 w-6" aria-hidden />
        </div>
        <h1 className="mt-5 text-xl font-semibold tracking-tight">
          You&apos;re offline
        </h1>
        <p className="mt-2 text-sm text-muted-foreground">
          CivicPulse needs a connection to load live issues. Reconnect and try
          again.
        </p>
        <Link href="/" className={buttonVariants({ className: "mt-6" })}>
          Try again
        </Link>
      </div>
    </main>
  )
}
