export function money(micro: number): string {
  const usd = micro / 1_000_000
  if (usd === 0) return "$0"
  if (usd < 0.01) return `$${usd.toFixed(4)}`
  return `$${usd.toFixed(3)}`
}

export function tokens(value: number): string {
  return new Intl.NumberFormat("en-US").format(value)
}

export function duration(start: number | null, end: number | null, now: number): string {
  if (!start) return "—"
  const stop = end ?? now
  const ms = Math.max(0, (stop - start) * 1000)
  if (ms < 1000) return `${Math.round(ms)}ms`
  return `${(ms / 1000).toFixed(1)}s`
}

export function clock(ts: number | null): string {
  if (!ts) return "—"
  return new Date(ts * 1000).toLocaleTimeString([], {
    hour12: false,
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  })
}

export function remain(lease: number | null, now: number): string {
  if (lease == null) return "—"
  return `${Math.max(0, lease - now).toFixed(1)}s`
}

export function heartbeatAge(ts: number | null, now: number): string {
  if (ts == null) return "no pulse"
  const seconds = Math.max(0, now - ts)
  if (seconds < 10) return `${seconds.toFixed(1)}s ago`
  return `${Math.round(seconds)}s ago`
}

export function statusLabel(status: string): string {
  switch (status) {
    case "pending":
      return "Pending"
    case "running":
      return "Running"
    case "completed":
      return "Checkpointed"
    case "failed":
      return "Failed"
    case "halted":
      return "Halted"
    case "dead_letter":
      return "Dead letter"
    default:
      return status
  }
}

export function haltCopy(reason: string | null): string {
  if (reason === "token_budget") return "Halted before the next step. The token budget would have been exceeded."
  if (reason === "cost_budget") return "Halted before the next step. The cost budget would have been exceeded."
  if (reason === "step_cap") return "Stopped at the step cap. Checkpointed steps stay saved."
  return ""
}

export function safeHref(url: string | undefined): string | null {
  if (!url) return null
  try {
    const parsed = new URL(url)
    if (parsed.protocol === "https:" || parsed.protocol === "http:") return parsed.toString()
  } catch {
    return null
  }
  return null
}
