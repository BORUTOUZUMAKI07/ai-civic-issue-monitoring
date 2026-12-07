import { QueryClient } from "@tanstack/react-query";

/**
 * The app's single QueryClient.
 *
 * It lives outside `Providers` so non-React code (the logout mutation in
 * `queries/index.ts`) can call `queryClient.clear()`. That clear matters: cached
 * `me`, issue, and admin queries are keyed only by query key, so leaving them
 * would render the previous account's data to the next user on this browser.
 * A module-level singleton also stays stable across `Providers` remounts.
 */
export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 30_000,
      gcTime: 10 * 60 * 1000,
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
});
