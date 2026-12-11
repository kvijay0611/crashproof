import { duration, haltCopy, money, remain, statusLabel, tokens } from "../format"
import { useDashboard } from "../dashboard"
import type { JobDetail, JobSummary } from "../types"

function isSummary(job: JobSummary | JobDetail): job is JobSummary {
  return "owner_stale" in job
}

export function Pipeline() {
  const {
    snapshot,
    selectedId,
    selectedJob,
    detail,
    selectJob,
    selectedStep,
    setSelectedStep,
    clearJobs,
    clearing,
  } = useDashboard()
  const jobs = snapshot?.jobs ?? []
  const now = snapshot?.server_now ?? Date.now() / 1000
  const job: JobSummary | JobDetail | null = selectedJob ?? (detail?.id === selectedId ? detail : null)

  return (
    <section className="panel min-w-0 overflow-hidden">
      <div className="flex w-full min-w-0 items-center gap-2 border-b border-[var(--line)] p-3">
        <div className="flex min-w-0 flex-1 gap-2 overflow-x-auto">
          {jobs.length === 0 ? (
            <p className="kicker">No jobs yet</p>
          ) : (
            jobs.map((item) => (
              <button
                key={item.id}
                type="button"
                className="job-pill"
                aria-pressed={item.id === selectedId}
                onClick={() => selectJob(item.id)}
              >
                <span className="status" data-status={item.status}>
                  {statusLabel(item.status)}
                </span>
                <span className="mt-1 block truncate text-sm">{item.topic}</span>
              </button>
            ))
          )}
        </div>
        {jobs.length > 0 ? (
          <button type="button" className="btn shrink-0" disabled={clearing} onClick={() => void clearJobs()}>
            {clearing ? "Clearing" : "Clear history"}
          </button>
        ) : null}
      </div>
      {!job ? (
        <div className="p-5">
          <p className="kicker">Pipeline</p>
          <h2 className="mt-2 font-serif text-2xl italic">Four steps, one checkpoint each</h2>
          <ol className="mt-4 grid gap-2 text-sm text-[var(--muted)]">
            <li>01 Search Web</li>
            <li>02 Read Top Pages</li>
            <li>03 Extract Key Facts</li>
            <li>04 Write Cited Report</li>
          </ol>
          <p className="mt-4 max-w-md text-sm">
            Start a job, wait for step 2 to show Running, then kill the worker that owns it. Step 1 stays checkpointed.
          </p>
        </div>
      ) : (
        <div>
          <div className="flex flex-wrap items-start justify-between gap-3 p-4">
            <div className="min-w-0">
              <p className="kicker">
                {job.mode} · step cap {job.max_steps} of 4
              </p>
              <h2 className="mt-1 text-lg font-medium leading-snug">{job.topic}</h2>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <span className="status" data-status={job.status}>
                  {statusLabel(job.status)}
                </span>
                {job.recovered ? <span className="badge">Recovered from checkpoint</span> : null}
                {isSummary(job) && job.owner_stale && job.status === "running" ? (
                  <span className="badge warn">Heartbeat missed · reclaim in {remain(job.lease_expires_at, now)}</span>
                ) : null}
              </div>
              {job.status === "running" && isSummary(job) ? (
                <p className="mt-2 text-sm text-[var(--muted)]">
                  {job.owner_stale
                    ? `Lease still names pid ${job.owner_pid ?? "—"}.`
                    : `${job.worker_id ?? "worker"} · pid ${job.owner_pid ?? "—"}`}
                </p>
              ) : null}
              {job.halt_reason ? <p className="mt-2 text-sm">{haltCopy(job.halt_reason)}</p> : null}
              {job.error ? <p className="mt-2 text-sm text-[var(--danger)]">{job.error}</p> : null}
            </div>
            <div className="w-full max-w-xs">
              <div className="meter" aria-hidden="true">
                <span style={{ width: `${Math.min(100, (job.tokens_used / Math.max(1, job.token_budget)) * 100)}%` }} />
              </div>
              <p className="kicker mt-2">
                {tokens(job.tokens_used)} / {tokens(job.token_budget)} tokens
              </p>
              <p className="kicker mt-1">
                {money(job.cost_micro_usd)} / {money(job.cost_budget_micro_usd)}
              </p>
            </div>
          </div>
          <ol className="border-t border-[var(--line)]" aria-live="polite">
            {job.steps.map((step) => (
              <li key={step.step_index} className="border-b border-[var(--line)] last:border-b-0">
                <button
                  type="button"
                  className="step"
                  data-active={selectedStep === step.step_index}
                  data-status={step.status}
                  aria-pressed={selectedStep === step.step_index}
                  onClick={() => setSelectedStep(step.step_index)}
                >
                  <span className="font-serif text-3xl italic leading-none tabular-nums">
                    {String(step.step_index).padStart(2, "0")}
                  </span>
                  <span className="min-w-0">
                    <span className="flex flex-wrap items-baseline justify-between gap-2">
                      <span className="font-medium">{step.name}</span>
                      <span className="status" data-status={step.status}>
                        {statusLabel(step.status)}
                      </span>
                    </span>
                    <span className="mt-1 block text-sm text-[var(--muted)]">
                      {step.progress_note || step.summary}
                    </span>
                    <span className="kicker mt-2 block">
                      {duration(step.started_at, step.finished_at, now)} · try {step.attempt_count || "—"} ·{" "}
                      {tokens(step.tokens_used)} tok · {money(step.cost_micro_usd)}
                      {step.worker_id ? ` · ${step.worker_id}` : ""}
                    </span>
                    {step.error ? <span className="mt-1 block text-sm text-[var(--danger)]">{step.error}</span> : null}
                  </span>
                </button>
                {step.status === "running" ? (
                  <div className="progress" aria-hidden="true">
                    <span style={{ width: `${Math.max(4, step.progress)}%` }} />
                  </div>
                ) : null}
              </li>
            ))}
          </ol>
        </div>
      )}
    </section>
  )
}
