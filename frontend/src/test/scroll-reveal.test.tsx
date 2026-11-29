import { beforeEach, describe, expect, it, vi } from "vitest"
import { render, screen } from "@testing-library/react"

type CapturedProps = {
  initial: Record<string, unknown>
  animate: Record<string, unknown>
  whileInView: Record<string, unknown>
  viewport: Record<string, unknown>
  transition: Record<string, unknown>
}

const captured: CapturedProps[] = []

vi.mock("motion/react", () => ({
  motion: {
    div: ({ children, ...props }: CapturedProps & { children: React.ReactNode }) => {
      captured.push(props)
      return <div data-testid="reveal">{children}</div>
    },
  },
}))

import { ScrollReveal } from "@/components/shared/ScrollReveal"

describe("ScrollReveal", () => {
  beforeEach(() => {
    captured.length = 0
  })

  it("replays the reveal every time the element re-enters the viewport", () => {
    render(<ScrollReveal>Reveal me</ScrollReveal>)

    expect(screen.getByTestId("reveal")).toBeInTheDocument()
    expect(captured).toHaveLength(1)
    expect(captured[0].viewport).toEqual({ once: false, margin: "-80px" })
    expect(captured[0].initial).toEqual({ opacity: 0, y: 20 })
    // Explicit `animate` is the state Motion returns to when the element
    // leaves the viewport; without it the next entry stays revealed.
    expect(captured[0].animate).toEqual({ opacity: 0, y: 20 })
    expect(captured[0].whileInView).toEqual({ opacity: 1, y: 0 })
  })
})
