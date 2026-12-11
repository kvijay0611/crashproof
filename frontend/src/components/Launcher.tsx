import { useState, type FormEvent } from "react"
import { useDashboard } from "../dashboard"
import type { Mode } from "../types"

const EXAMPLES: Array<[string, string]> = [
  ["WAL crashes", "How write-ahead logging makes SQLite survive crashes"],
  ["Grid batteries", "What limits solid-state batteries for grid storage"],
  ["CrowdStrike", "Why the 2024 CrowdStrike outage spread so fast"],
  ["Small reactors", "Economics of small modular nuclear reactors"],
  ["Heartbeat leases", "How heartbeat leases prevent split-brain workers"],
]

type Preset = "full" | "tight" | "cap"

export function Launcher() {
  const { snapshot, startJob, starting } = useDashboard()
  const liveAvailable = snapshot?.meta.live_available ?? false
  const [topic, setTopic] = useState(EXAMPLES[0][1])
  const [mode, setMode] = useState<Mode>("demo")
  const [maxSteps, setMaxSteps] = useState(4)
  const [tokenBudget, setTokenBudget] = useState(20000)
  const [cost, setCost] = useState(1)

  function applyPreset(preset: Preset) {
    if (preset === "full") {
      setMaxSteps(4)
      setTokenBudget(20000)
      setCost(1)
    } else if (preset === "tight") {
      setMaxSteps(4)
      setTokenBudget(1500)
      setCost(0.05)
    } else {
      setMaxSteps(2)
      setTokenBudget(20000)
      setCost(1)
    }
  }

  async function onSubmit(event: FormEvent) {
    event.preventDefault()
    await startJob({
      topic,
      mode,
      max_steps: maxSteps,
      token_budget: tokenBudget,
      cost_budget_usd: cost,
    })
  }

  return (
    <section className="panel p-4">
      <div className="flex items-baseline justify-between gap-3">
        <h2 className="text-base font-medium">Job launcher</h2>
        <span className="kicker">{mode === "live" ? "live" : "demo"}</span>
      </div>
      <form className="mt-3 grid min-w-0 gap-3" onSubmit={onSubmit}>
        <label className="grid gap-1">
          <span className="kicker">Topic</span>
          <textarea
            className="area"
            rows={2}
            value={topic}
            maxLength={200}
            onChange={(event) => setTopic(event.target.value)}
            placeholder="What should the agent research?"
          />
        </label>
        <div className="flex flex-wrap gap-1.5">
          {EXAMPLES.map(([label, example]) => (
            <button
              key={example}
              type="button"
              className="chip"
              aria-pressed={topic === example}
              onClick={() => setTopic(example)}
            >
              {label}
            </button>
          ))}
        </div>
        <div className="flex flex-wrap gap-1.5">
          <button type="button" className="btn" onClick={() => applyPreset("full")}>
            Full run
          </button>
          <button type="button" className="btn" onClick={() => applyPreset("tight")}>
            Tight budget
          </button>
          <button type="button" className="btn" onClick={() => applyPreset("cap")}>
            Two-step cap
          </button>
        </div>
        <div className="grid gap-2">
          <div className="grid gap-1">
            <span className="kicker">Step cap · stop after this many steps</span>
            <div className="flex gap-1">
              {[1, 2, 3, 4].map((count) => (
                <button
                  key={count}
                  type="button"
                  className="btn px-3"
                  aria-pressed={maxSteps === count}
                  onClick={() => setMaxSteps(count)}
                >
                  {count}
                </button>
              ))}
            </div>
            <p className="text-sm text-[var(--muted)]">
              Cap 2 runs only Search and Read. Cap 4 runs the full research pipeline.
            </p>
          </div>
          <div className="grid grid-cols-2 gap-2">
            <label className="grid gap-1">
              <span className="kicker">Tokens</span>
              <input
                className="field"
                type="number"
                min={200}
                max={200000}
                value={tokenBudget}
                onChange={(event) => setTokenBudget(Number(event.target.value))}
              />
            </label>
            <label className="grid gap-1">
              <span className="kicker">Cost $</span>
              <input
                className="field"
                type="number"
                min={0.01}
                max={25}
                step={0.01}
                value={cost}
                onChange={(event) => setCost(Number(event.target.value))}
              />
            </label>
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex gap-1">
            <button type="button" className="btn" aria-pressed={mode === "demo"} onClick={() => setMode("demo")}>
              Demo
            </button>
            <button
              type="button"
              className="btn"
              aria-pressed={mode === "live"}
              disabled={!liveAvailable}
              title={liveAvailable ? "Use the configured model and public web" : "Set OPENAI_API_KEY on the server"}
              onClick={() => setMode("live")}
            >
              Live
            </button>
          </div>
          <button className="btn-primary" type="submit" disabled={starting || topic.trim().length < 3}>
            {starting ? "Starting" : "Start job"}
          </button>
        </div>
        <p className="text-sm text-[var(--muted)]">
          {liveAvailable
            ? "Live mode fetches public pages and calls the configured model. Keys stay in the server environment."
            : "Demo mode is on. Sources are synthetic, so a recruiter can run this with zero API keys."}
        </p>
      </form>
    </section>
  )
}
