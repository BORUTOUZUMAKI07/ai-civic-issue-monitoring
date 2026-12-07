import { AppShell } from "@/components/layout/app-shell"

/**
 * The authenticated shell.
 *
 * Don't wrap `children` in `<Suspense fallback={null}>`: every route already
 * streams behind its own `loading.tsx` boundary, and a null fallback would hide
 * the page until hydration instead of showing that route's skeleton.
 */
export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return <AppShell>{children}</AppShell>
}
