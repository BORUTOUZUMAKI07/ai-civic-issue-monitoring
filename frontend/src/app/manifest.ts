import type { MetadataRoute } from "next"

/**
 * Web app manifest (served at `/manifest.webmanifest`).
 *
 * This is what makes CivicPulse installable as a shortcut/app on Android,
 * Chrome/Edge desktop, and (via Safari's "Add to Home Screen") iOS. Values are
 * intentionally static so the route is cached at build time: a manifest that
 * changes per request breaks browser installability checks.
 */
export default function manifest(): MetadataRoute.Manifest {
  return {
    id: "/",
    name: "CivicPulse — AI Urban Issue Intelligence",
    short_name: "CivicPulse",
    description:
      "Report, classify, and track civic issues in your city with AI-assisted monitoring and resolution workflows.",
    lang: "en",
    dir: "ltr",
    start_url: "/",
    scope: "/",
    display: "standalone",
    display_override: ["window-controls-overlay", "standalone", "minimal-ui"],
    background_color: "#ffffff",
    theme_color: "#0c8c5e",
    categories: ["government", "utilities", "productivity"],
    icons: [
      {
        src: "/icons/icon-192.png",
        sizes: "192x192",
        type: "image/png",
        purpose: "any",
      },
      {
        src: "/icons/icon-512.png",
        sizes: "512x512",
        type: "image/png",
        purpose: "any",
      },
      {
        src: "/icons/maskable-512.png",
        sizes: "512x512",
        type: "image/png",
        purpose: "maskable",
      },
    ],
    shortcuts: [
      {
        name: "Dashboard",
        short_name: "Dashboard",
        description: "Open the live civic issue dashboard",
        url: "/dashboard",
      },
      {
        name: "Issues",
        short_name: "Issues",
        description: "Browse and report civic issues",
        url: "/issues",
      },
    ],
  }
}
