export type StepStatus = "pending" | "running" | "completed" | "failed"
export type JobStatus = "pending" | "running" | "completed" | "halted" | "dead_letter"
export type Mode = "live"
export type AgentKind = "research"

export interface StepSummary {
  step_index: number
  name: string
  summary: string
  status: StepStatus
  attempt_count: number
  tokens_used: number
  cost_micro_usd: number
  progress: number
  progress_note: string | null
  worker_id: string | null
  error: string | null
  started_at: number | null
  finished_at: number | null
}

export interface StepDetail extends StepSummary {
  input: Record<string, unknown> | null
  output: Record<string, unknown> | null
}

export interface ReportFact {
  text: string
  citation?: number
  confidence?: string
}

export interface ReportCitation {
  n?: number
  title?: string
  url?: string
  outlet?: string
  simulated?: boolean
}

export interface ReportSection {
  heading: string
  body: string
}

export interface Report {
  title?: string
  mode?: string
  simulated?: boolean
  halted?: boolean
  dead_letter?: boolean
  halt_reason?: string | null
  summary?: string
  sections?: ReportSection[]
  facts?: ReportFact[]
  citations?: ReportCitation[]
}

export interface JobSummary {
  id: string
  topic: string
  mode: Mode
  status: JobStatus
  max_steps: number
  token_budget: number
  tokens_used: number
  cost_budget_micro_usd: number
  cost_micro_usd: number
  worker_id: string | null
  owner_pid: number | null
  lease_expires_at: number | null
  recovered: boolean
  recovery_count: number
  max_attempts: number
  instructions: string
  halt_reason: string | null
  error: string | null
  created_at: number
  updated_at: number
  started_at: number | null
  finished_at: number | null
  owner_stale: boolean
  steps: StepSummary[]
}

export interface JobDetail extends Omit<JobSummary, "steps" | "owner_stale"> {
  report: Report | null
  steps: StepDetail[]
}

export interface WorkerInfo {
  id: string
  pid: number | null
  status: string
  heartbeat_at: number | null
  current_job_id: string | null
  current_step: number | null
  started_at: number | null
  killed_at: number | null
  respawn_count: number
}

export interface EventRow {
  id: number
  job_id: string | null
  worker_id: string | null
  kind: string
  message: string
  created_at: number
}

export interface DeadLetter {
  id: number
  job_id: string
  step_index: number | null
  reason: string
  attempts: number
  payload: Record<string, unknown>
  created_at: number
}

export interface Snapshot {
  server_now: number
  meta: {
    live_available: boolean
    model: string | null
    lease_seconds: number
    heartbeat_interval: number
    worker_count: number
    demo_beat_seconds: number
    kafka_bootstrap?: string
  }
  workers: WorkerInfo[]
  jobs: JobSummary[]
  events: EventRow[]
  dead_letters: DeadLetter[]
}

export interface CreateJobInput {
  topic: string
  mode: Mode
  agent: AgentKind
  max_steps: number
  token_budget: number
  cost_budget_usd: number
}
