import { afterEach, describe, expect, it, vi } from "vitest"
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import manifest from "@/app/manifest"
import { InstallAppButton } from "@/components/pwa/install-app-button"

type PromptOutcome = "accepted" | "dismissed"

function fireInstallPrompt(outcome: PromptOutcome = "accepted") {
  const prompt = vi.fn().mockResolvedValue(undefined)
  const event = new Event("beforeinstallprompt", { cancelable: true }) as Event & {
    prompt: () => Promise<void>
    userChoice: Promise<{ outcome: PromptOutcome; platform: string }>
  }
  Object.defineProperty(event, "prompt", { value: prompt })
  Object.defineProperty(event, "userChoice", {
    value: Promise.resolve({ outcome, platform: "web" }),
  })

  act(() => {
    window.dispatchEvent(event)
  })

  return prompt
}

describe("PWA manifest", () => {
  it("declares the installable app surface and required icons", () => {
    const app = manifest()

    expect(app.name).toContain("CivicPulse")
    expect(app.short_name).toBe("CivicPulse")
    expect(app.start_url).toBe("/")
    expect(app.scope).toBe("/")
    expect(app.display).toBe("standalone")
    expect(app.icons).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ src: "/icons/icon-192.png", sizes: "192x192" }),
        expect.objectContaining({ src: "/icons/icon-512.png", sizes: "512x512" }),
        expect.objectContaining({ purpose: "maskable", sizes: "512x512" }),
      ]),
    )
  })
})

describe("InstallAppButton", () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it("stays hidden until the browser reports an install prompt", () => {
    render(<InstallAppButton />)
    expect(screen.queryByRole("button", { name: /install/i })).not.toBeInTheDocument()
  })

  it("prompts the browser and disappears once installed", async () => {
    render(<InstallAppButton />)

    const prompt = fireInstallPrompt("accepted")
    const button = await screen.findByRole("button", { name: "Install app" })

    fireEvent.click(button)

    await waitFor(() => expect(prompt).toHaveBeenCalledTimes(1))
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Install app" })).not.toBeInTheDocument(),
    )
  })

  it("explains the manual flow on iOS, where no prompt event exists", async () => {
    vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(
      "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15",
    )

    render(<InstallAppButton />)

    const button = await screen.findByRole("button", { name: "Add to Home Screen" })
    fireEvent.click(button)

    const dialog = await screen.findByRole("dialog")
    expect(within(dialog).getByText(/Add to Home Screen/i)).toBeInTheDocument()
  })
})
