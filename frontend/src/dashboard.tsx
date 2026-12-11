import { createContext, useContext } from "react"
import type { CreateJobInput, JobDetail, JobSummary, Snapshot } from "./types"

export interface DashboardValue {
  snapshot: Snapshot | null
  connected: boolean
  selectedId: string | null
  selectedJob: JobSummary | null
  detail: JobDetail | null
  selectedStep: number
  setSelectedStep: (step: number) => void
  selectJob: (id: string) => void
  error: string | null
  dismissError: () => void
  theme: "dark" | "light"
  toggleTheme: () => void
  startJob: (input: CreateJobInput) => Promise<void>
  starting: boolean
  onKill: (id: string) => Promise<void>
  killing: string | null
  onSpawn: (id: string) => Promise<void>
  spawning: string | null
  clearJobs: () => Promise<void>
  clearing: boolean
  replay: (fromStep: number, instructions: string) => Promise<void>
  replaying: boolean
}

export const DashboardContext = createContext<DashboardValue | null>(null)

export function useDashboard(): DashboardValue {
  const value = useContext(DashboardContext)
  if (!value) throw new Error("Dashboard is not ready")
  return value
}
