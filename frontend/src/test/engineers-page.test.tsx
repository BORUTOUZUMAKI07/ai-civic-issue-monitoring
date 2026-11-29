import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { describe, expect, it } from "vitest"
import { http, HttpResponse } from "msw"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import EngineersPage from "@/app/(authenticated)/engineers/page"
import { server } from "./mocks/server"
import { mockEngineer } from "./mocks/handlers"

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>
}

describe("EngineersPage", () => {
  it("does not probe admin users while the add-engineer dialog is closed", async () => {
    let adminUserCalls = 0

    server.use(
      http.get("/api/proxy/auth/me", () =>
        HttpResponse.json({
          id: 7,
          email: "worker@example.com",
          full_name: "Field Worker",
          role: "field_worker",
          is_active: true,
          created_at: "2024-01-01T00:00:00Z",
        })
      ),
      http.get("/api/proxy/engineers/list", () =>
        HttpResponse.json({ items: [mockEngineer], total: 1 })
      ),
      http.get("/api/proxy/admin/users", () => {
        adminUserCalls += 1
        return HttpResponse.json({ detail: "Forbidden" }, { status: 403 })
      })
    )

    render(<EngineersPage />, { wrapper })

    await waitFor(() => {
      expect(screen.getByText("Team member #1")).toBeInTheDocument()
    })
    expect(adminUserCalls).toBe(0)
    expect(screen.queryByText("Add Engineer")).not.toBeInTheDocument()
    expect(screen.getByRole("combobox", { name: "Specialization filter" })).toBeInTheDocument()
    expect(screen.getByRole("combobox", { name: "Availability filter" })).toBeInTheDocument()
  })

  it("loads eligible users when an admin opens the add-engineer dialog", async () => {
    let adminUserCalls = 0

    server.use(
      http.get("/api/proxy/engineers/list", () =>
        HttpResponse.json({ items: [mockEngineer], total: 1 })
      ),
      http.get("/api/proxy/admin/users", () => {
        adminUserCalls += 1
        return HttpResponse.json({
          items: [
            {
              id: 99,
              email: "new@example.com",
              full_name: "New Engineer",
              role: "viewer",
              is_active: true,
              created_at: "2024-01-01T00:00:00Z",
            },
          ],
          total: 1,
        })
      })
    )

    render(<EngineersPage />, { wrapper })

    const addButton = await screen.findByRole("button", { name: /add engineer/i })
    fireEvent.click(addButton)

    await waitFor(() => {
      expect(adminUserCalls).toBeGreaterThan(0)
    })
    expect(screen.getByText(/Assign an existing user as a field engineer/)).toBeInTheDocument()
  })
})
