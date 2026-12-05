export const STATUS_META: Record<
  string,
  { label: string; dot: string; pill: string }
> = {
  reported: {
    label: "Reported",
    dot: "bg-sky-500",
    pill: "bg-sky-50 text-sky-700 ring-sky-600/20 dark:bg-sky-400/10 dark:text-sky-300 dark:ring-sky-400/30",
  },
  assigned: {
    label: "Assigned",
    dot: "bg-cyan-500",
    pill: "bg-cyan-50 text-cyan-700 ring-cyan-600/20 dark:bg-cyan-400/10 dark:text-cyan-300 dark:ring-cyan-400/30",
  },
  in_progress: {
    label: "In Progress",
    dot: "bg-amber-500",
    pill: "bg-amber-50 text-amber-700 ring-amber-600/20 dark:bg-amber-400/10 dark:text-amber-300 dark:ring-amber-400/30",
  },
  resolved: {
    label: "Resolved",
    dot: "bg-emerald-500",
    pill: "bg-emerald-50 text-emerald-700 ring-emerald-600/20 dark:bg-emerald-400/10 dark:text-emerald-300 dark:ring-emerald-400/30",
  },
  verified: {
    label: "Verified",
    dot: "bg-teal-500",
    pill: "bg-teal-50 text-teal-700 ring-teal-600/20 dark:bg-teal-400/10 dark:text-teal-300 dark:ring-teal-400/30",
  },
  rejected: {
    label: "Rejected",
    dot: "bg-rose-500",
    pill: "bg-rose-50 text-rose-700 ring-rose-600/20 dark:bg-rose-400/10 dark:text-rose-300 dark:ring-rose-400/30",
  },
}

export function humanize(value: string): string {
  if (!value) return value
  return value
    .replace(/[_\-]+/g, " ")
    .replace(/\b[a-z]/g, (c) => c.toUpperCase())
}

export function initials(name: string): string {
  return (
    name
      .split(/\s+/)
      .map((w) => w[0])
      .slice(0, 2)
      .join("")
      .toUpperCase() || "U"
  )
}

export function formatDate(iso: string): string {
  if (!iso) return ""
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
  })
}

export function formatDateShort(iso: string): string {
  if (!iso) return ""
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleDateString("en-GB", { day: "numeric", month: "short" })
}

export function timeAgo(iso: string): string {
  if (!iso) return ""
  const then = new Date(iso).getTime()
  if (Number.isNaN(then)) return ""
  const seconds = Math.round((Date.now() - then) / 1000)
  if (seconds < 45) return "just now"
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) return `${minutes}m ago`
  const hours = Math.round(minutes / 60)
  if (hours < 24) return `${hours}h ago`
  const days = Math.round(hours / 24)
  if (days < 7) return `${days}d ago`
  return formatDateShort(iso)
}

export function severityMeta(severity: number): {
  label: string
  pill: string
} {
  if (severity >= 4)
    return {
      label: "High",
      pill: "bg-red-50 text-red-700 ring-red-600/20 dark:bg-red-400/10 dark:text-red-300 dark:ring-red-400/30",
    }
  if (severity === 3)
    return {
      label: "Medium",
      pill: "bg-orange-50 text-orange-700 ring-orange-600/20 dark:bg-orange-400/10 dark:text-orange-300 dark:ring-orange-400/30",
    }
  return {
    label: "Low",
    pill: "bg-emerald-50 text-emerald-700 ring-emerald-600/20 dark:bg-emerald-400/10 dark:text-emerald-300 dark:ring-emerald-400/30",
  }
}

export const STATUS_ORDER = [
  "reported",
  "assigned",
  "in_progress",
  "resolved",
  "verified",
  "rejected",
]

export const TYPE_META: Record<
  string,
  { label: string; chip: string; color: string }
> = {
  pothole: { label: "Pothole", chip: "bg-red-50 text-red-600 dark:bg-red-400/10 dark:text-red-300", color: "#dc2626" },
  garbage: { label: "Garbage", chip: "bg-amber-50 text-amber-600 dark:bg-amber-400/10 dark:text-amber-300", color: "#d97706" },
  debris: { label: "Debris", chip: "bg-teal-50 text-teal-600 dark:bg-teal-400/10 dark:text-teal-300", color: "#0d9488" },
}

export function typeMeta(type: string): { label: string; chip: string; color: string } {
  return (
    TYPE_META[type] ?? {
      label: humanize(type),
      chip: "bg-slate-100 text-slate-600 dark:bg-slate-400/10 dark:text-slate-300",
      color: "#64748b",
    }
  )
}

export const PAGE_TITLES: Record<string, { title: string; subtitle: string }> = {
  "/dashboard": { title: "Dashboard", subtitle: "Live overview of civic issues across Vadodara" },
  "/issues": { title: "Issue Reports", subtitle: "Track, review, and manage reported issues" },
  "/map": { title: "City Map", subtitle: "Geospatial view of active issues" },
  "/engineers": { title: "Field Teams", subtitle: "Workload and availability of field engineers" },
  "/admin/review": { title: "Review Queue", subtitle: "Approve, reject, or reclassify AI-flagged issues" },
  "/admin/users": { title: "Users", subtitle: "View and manage all registered accounts" },
  "/settings": { title: "Settings", subtitle: "Manage your account and preferences" },
}
