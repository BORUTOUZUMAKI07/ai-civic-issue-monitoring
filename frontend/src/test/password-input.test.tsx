import { createRef } from "react"
import { describe, expect, it } from "vitest"
import { fireEvent, render, screen } from "@testing-library/react"
import { PasswordInput } from "@/components/ui/password-input"

describe("PasswordInput", () => {
  it("masks the value by default", () => {
    render(<PasswordInput aria-label="Password" defaultValue="secret" />)
    expect(screen.getByLabelText("Password")).toHaveAttribute("type", "password")
  })

  it("reveals and re-hides the value with the eye toggle", () => {
    render(<PasswordInput aria-label="Password" defaultValue="secret" />)

    fireEvent.click(screen.getByRole("button", { name: "Show password" }))

    expect(screen.getByLabelText("Password")).toHaveAttribute("type", "text")
    expect(screen.getByRole("button", { name: "Hide password" })).toHaveAttribute(
      "aria-pressed",
      "true",
    )

    fireEvent.click(screen.getByRole("button", { name: "Hide password" }))

    expect(screen.getByLabelText("Password")).toHaveAttribute("type", "password")
  })

  it("uses a button that cannot submit the surrounding form", () => {
    render(<PasswordInput aria-label="Password" />)
    expect(screen.getByRole("button", { name: "Show password" })).toHaveAttribute(
      "type",
      "button",
    )
  })

  it("forwards its ref so form libraries can register the input", () => {
    const ref = createRef<HTMLInputElement>()
    render(<PasswordInput ref={ref} aria-label="Password" />)
    expect(ref.current).toBe(screen.getByLabelText("Password"))
  })
})
