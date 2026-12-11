import { useEffect, useState } from "react"
import { clock } from "../format"
import { useDashboard } from "../dashboard"
import type { StepDetail, StepSummary } from "../types"

function isDetail(step: StepSummary | StepDetail): step is StepDetail {
  return "input" in step
}

export function Inspector() {
  const { selectedJob, detail, selectedStep, setSelectedStep, replay, replaying } = useDashboard()
  const job = selectedJob
  const steps = detail && job && detail.id === job.id ? detail.steps : job?.steps
  const step = steps?.find((item) => item.step_index === selectedStep) ?? steps?.[0]
  const [instructions, setInstructions] = useState("")

  useEffect(() => {
    setInstructions(job?.instructions ?? "")
  }, [job?.id, job?.instructions])

  const blocked = job?.status === "running"
  const full = step && isDetail(step) ? step : null

  return (
    <section className="panel p-4">
      <div className="flex items-baseline justify-between gap-3">
        <h2 className="text-base font-medium">Step inspector</h2>
        <span className="kicker">{step ? step.name : "Nothing selected"}</span>
      </div>
      {!job || !step ? (
        <p className="mt-3 text-sm text-[var(--muted)]">Select a job, then a step, to read its saved input and output.</p>
      ) : (
        <div className="mt-3 grid gap-3">
          <div className="flex flex-wrap gap-1">
            {job.steps.map((item) => (
              <button
                key={item.step_index}
                type="button"
                className="btn"
                aria-pressed={item.step_index === step.step_index}
                onClick={() => setSelectedStep(item.step_index)}
              >
                {item.step_index}
              </button>
            ))}
          </div>
          <p className="kicker">
            started {clock(step.started_at)} · finished {clock(step.finished_at)} · attempt {step.attempt_count}
          </p>
          <div>
            <p className="kicker mb-1">Input</p>
            <pre className="json">{JSON.stringify(full?.input ?? { topic: job.topic }, null, 2)}</pre>
          </div>
          <div>
            <p className="kicker mb-1">Output</p>
            <pre className="json">
              {full?.output
                ? JSON.stringify(full.output, null, 2)
                : step.status === "completed"
                  ? "Loading checkpoint…"
                  : "No checkpoint yet."}
            </pre>
          </div>
          <form
            className="grid gap-2"
            onSubmit={(event) => {
              event.preventDefault()
              void replay(step.step_index, instructions)
            }}
          >
            <label className="grid gap-1">
              <span className="kicker">Prompt tweak</span>
              <textarea
                className="area"
                maxLength={500}
                value={instructions}
                onChange={(event) => setInstructions(event.target.value)}
                placeholder="Optional note applied from this step forward"
              />
            </label>
            <button className="btn" type="submit" disabled={blocked || replaying}>
              {replaying ? "Replaying" : `Replay from step ${step.step_index}`}
            </button>
            <p className="text-sm text-[var(--muted)]">
              {blocked
                ? "This job still holds a lease. Replay opens once the run finishes or the lease expires."
                : "Earlier checkpoints stay as they are. Only this step and the ones after it run again."}
            </p>
          </form>
        </div>
      )}
    </section>
  )
}
