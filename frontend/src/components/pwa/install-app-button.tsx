"use client"

import { useEffect, useState, useSyncExternalStore } from "react"
import { Download, Share } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"

/**
 * Chrome's install event is not part of the DOM lib. It fires only when the
 * browser has decided the app is installable (manifest + service worker +
 * HTTPS), which is exactly the moment it is safe to show a button.
 */
type InstallPromptEvent = Event & {
  prompt: () => Promise<void>
  userChoice: Promise<{ outcome: "accepted" | "dismissed"; platform: string }>
}

type InstallAppButtonProps = {
  /** Show the text label; false renders an icon-only button. */
  showLabel?: boolean
  className?: string
}

const subscribeToClient = () => () => {}
const getClientSnapshot = () => true
const getServerSnapshot = () => false

function subscribeToDisplayMode(onChange: () => void) {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return () => {}
  }
  const media = window.matchMedia("(display-mode: standalone)")
  media.addEventListener("change", onChange)
  return () => media.removeEventListener("change", onChange)
}

function getDisplayModeSnapshot() {
  if (typeof window === "undefined") return false
  const nav = window.navigator as Navigator & { standalone?: boolean }
  const media =
    typeof window.matchMedia === "function"
      ? window.matchMedia("(display-mode: standalone)")
      : null
  return Boolean(nav.standalone) || Boolean(media?.matches)
}

function isIosDevice() {
  const nav = window.navigator
  return (
    /iphone|ipad|ipod/i.test(nav.userAgent) ||
    (nav.platform === "MacIntel" && nav.maxTouchPoints > 1)
  )
}

/**
 * Adds the app to the device as a standalone shortcut.
 *
 * Browsers own the install UX, so this button only appears when an install is
 * actually possible: Chrome/Edge expose `beforeinstallprompt`; iOS Safari has no
 * such event, so it opens the Share → Add to Home Screen instructions instead.
 * Nothing renders once the app is already running standalone.
 */
export function InstallAppButton({
  showLabel = true,
  className,
}: InstallAppButtonProps) {
  // `useSyncExternalStore` is the hydration-safe "are we on the client yet?"
  // switch: the server snapshot is false, the client snapshot true, so the
  // browser-only branches below never run during SSR.
  const isClient = useSyncExternalStore(
    subscribeToClient,
    getClientSnapshot,
    getServerSnapshot,
  )
  const isStandalone = useSyncExternalStore(
    subscribeToDisplayMode,
    getDisplayModeSnapshot,
    getServerSnapshot,
  )

  const [promptEvent, setPromptEvent] = useState<InstallPromptEvent | null>(null)
  const [installedEvent, setInstalledEvent] = useState(false)
  const [helpOpen, setHelpOpen] = useState(false)

  useEffect(() => {
    function handlePrompt(event: Event) {
      event.preventDefault()
      setPromptEvent(event as InstallPromptEvent)
    }

    function handleInstalled() {
      setInstalledEvent(true)
      setPromptEvent(null)
    }

    window.addEventListener("beforeinstallprompt", handlePrompt)
    window.addEventListener("appinstalled", handleInstalled)

    return () => {
      window.removeEventListener("beforeinstallprompt", handlePrompt)
      window.removeEventListener("appinstalled", handleInstalled)
    }
  }, [])

  async function handleInstall() {
    if (!promptEvent) {
      setHelpOpen(true)
      return
    }

    try {
      await promptEvent.prompt()
      const choice = await promptEvent.userChoice
      if (choice.outcome === "accepted") setInstalledEvent(true)
    } catch {
      // The browser can withdraw the prompt (already installed, cooldown).
    } finally {
      setPromptEvent(null)
    }
  }

  if (!isClient || isStandalone || installedEvent) return null

  const ios = isIosDevice()
  if (!promptEvent && !ios) return null

  const label = promptEvent ? "Install app" : "Add to Home Screen"
  const displayLabel = promptEvent ? "Install" : "Install"

  return (
    <>
      <Button
        type="button"
        variant="ghost"
        size={showLabel ? "sm" : "icon"}
        className={className}
        onClick={handleInstall}
        aria-label={label}
        title={label}
      >
        <Download className="h-4 w-4" aria-hidden />
        {showLabel && <span className="ml-1.5">{displayLabel}</span>}
      </Button>

      <Dialog open={helpOpen} onOpenChange={setHelpOpen}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>Install CivicPulse</DialogTitle>
            <DialogDescription>
              Add CivicPulse to your Home Screen for a full-screen, app-like
              shortcut.
            </DialogDescription>
          </DialogHeader>
          <div className="flex items-center gap-2 rounded-lg border bg-muted/40 p-3 text-sm text-muted-foreground">
            <Share className="h-4 w-4 shrink-0" aria-hidden />
            <span>
              In Safari, tap <span className="font-medium text-foreground">Share</span>,
              then <span className="font-medium text-foreground">Add to Home Screen</span>.
            </span>
          </div>
        </DialogContent>
      </Dialog>
    </>
  )
}
