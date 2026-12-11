import type { CreateJobInput, JobDetail, Snapshot } from "./types"

async function readError(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown }
    if (typeof body.detail === "string" && body.detail.trim()) return body.detail
  } catch {
    /* non-JSON error body */
  }
  return `Request failed (${response.status})`
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: {
      ...(init?.body ? { "Content-Type": "application/json" } : {}),
      ...init?.headers,
    },
  })
  if (!response.ok) throw new Error(await readError(response))
  return (await response.json()) as T
}

export function fetchSnapshot(): Promise<Snapshot> {
  return request<Snapshot>("/api/snapshot")
}

export function createJob(input: CreateJobInput): Promise<JobDetail> {
  return request<JobDetail>("/api/jobs", { method: "POST", body: JSON.stringify(input) })
}

export function fetchJob(id: string): Promise<JobDetail> {
  return request<JobDetail>(`/api/jobs/${id}`)
}

export function replayJob(id: string, fromStep: number, instructions: string): Promise<JobDetail> {
  return request<JobDetail>(`/api/jobs/${id}/replay`, {
    method: "POST",
    body: JSON.stringify({ from_step: fromStep, instructions }),
  })
}

export function killWorker(id: string): Promise<{ signal: string; pid: number; lease_seconds: number }> {
  return request(`/api/workers/${id}/kill`, { method: "POST" })
}

export function spawnWorker(id: string): Promise<{ worker_id: string; pid: number | null; reason: string }> {
  return request(`/api/workers/${id}/spawn`, { method: "POST" })
}

export function clearHistory(): Promise<{ deleted: number }> {
  return request("/api/history/clear", { method: "POST" })
}
