import { act, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, it, expect, vi } from "vitest"
import { http, HttpResponse } from "msw"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import IssuesPage from "@/app/(authenticated)/issues/page"
import { server } from "./mocks/server"
import { mockIssue } from "./mocks/handlers"

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>
}

type IntersectCallback = (entries: Array<{ isIntersecting: boolean }>) => void
const activeObservers = new Set<IntersectCallback>()

class FakeIntersectionObserver {
  constructor(private callback: IntersectCallback) {
    activeObservers.add(callback)
  }
  observe() {}
  disconnect() {
    activeObservers.delete(this.callback)
  }
}

function triggerIntersection() {
  const callbacks = [...activeObservers]
  act(() => {
    callbacks.forEach((callback) => callback([{ isIntersecting: true }]))
  })
}

beforeEach(() => {
  activeObservers.clear()
  vi.stubGlobal("IntersectionObserver", FakeIntersectionObserver)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe("IssuesPage", () => {
  it("renders issues list", async () => {
    render(<IssuesPage />, { wrapper })
    await waitFor(() => {
      expect(screen.getByText("Pothole")).toBeInTheDocument()
    })
    expect(screen.getByText("1 total issues")).toBeInTheDocument()
  })

  it("shows report button", async () => {
    render(<IssuesPage />, { wrapper })
    await waitFor(() => {
      expect(screen.getByText("Report Issue")).toBeInTheDocument()
    })
  })

  it("gives the status and type filters accessible names", async () => {
    render(<IssuesPage />, { wrapper })
    expect(await screen.findByRole("combobox", { name: "Status filter" })).toBeInTheDocument()
    expect(screen.getByRole("combobox", { name: "Type filter" })).toBeInTheDocument()
  })

  it("stays usable when switching to load-on-scroll after sorting on page one", async () => {
    render(<IssuesPage />, { wrapper })
    await waitFor(() => {
      expect(screen.getByText("1 total issues")).toBeInTheDocument()
    })

    // Reproduce the sequence that crashed production: two severity clicks
    // (desc then asc), then pager -> load-on-scroll while still on page one.
    fireEvent.click(screen.getByRole("button", { name: /severity/i }))
    await waitFor(() => {
      expect(screen.getByText("1 total issues")).toBeInTheDocument()
    })
    fireEvent.click(screen.getByRole("button", { name: /severity/i }))
    await waitFor(() => {
      expect(screen.getByText("1 total issues")).toBeInTheDocument()
    })

    fireEvent.click(screen.getByRole("button", { name: /load on scroll/i }))

    await waitFor(() => {
      expect(screen.getByRole("button", { name: /page numbers/i })).toBeInTheDocument()
    })
    expect(screen.getByText("Pothole")).toBeInTheDocument()
  })

  it("appends the next page instead of replacing it in load-on-scroll mode", async () => {
    server.use(
      http.get("/api/proxy/issues", ({ request }) => {
        const skip = Number(new URL(request.url).searchParams.get("skip") ?? 0)
        return HttpResponse.json({
          items: [{ ...mockIssue, id: skip + 1, description: `Page issue ${skip + 1}` }],
          total: 20,
        })
      })
    )

    render(<IssuesPage />, { wrapper })
    await waitFor(() => {
      expect(screen.getByText("Page issue 1")).toBeInTheDocument()
    })
    // The search debounce resets `page` to 1 on mount; let it settle before
    // advancing the pager so the test exercises scrolling, not that reset.
    await new Promise((resolve) => setTimeout(resolve, 400))
    fireEvent.click(screen.getByRole("button", { name: /load on scroll/i }))
    await waitFor(() => {
      expect(activeObservers.size).toBeGreaterThan(0)
    })

    triggerIntersection()

    await waitFor(
      () => {
        expect(screen.getByText("Page issue 11")).toBeInTheDocument()
      },
      { timeout: 3000 }
    )
    expect(screen.getByText("Page issue 1")).toBeInTheDocument()
    expect(screen.getByText("20 total issues")).toBeInTheDocument()
  })
})
