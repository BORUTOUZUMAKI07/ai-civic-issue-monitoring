import { render, screen, waitFor } from "@testing-library/react"
import { describe, it, expect } from "vitest"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import DashboardPage from "@/app/(authenticated)/dashboard/page"

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>
}

describe("DashboardPage", () => {
  it("renders dashboard stats", async () => {
    render(<DashboardPage />, { wrapper })
    await waitFor(() => {
      expect(screen.getByText("Total Reports")).toBeInTheDocument()
    })
    expect(screen.getByText("Report an issue")).toBeInTheDocument()
    expect(screen.getByText("Issue Status")).toBeInTheDocument()
  })

  it("uses a high-contrast colour for the Recent Issues link", async () => {
    render(<DashboardPage />, { wrapper })
    const link = await screen.findByRole("link", { name: /view all/i })
    expect(link.className).toContain("text-emerald-700")
    expect(link.className).toContain("dark:text-emerald-300")
  })
})
