import { useState, type FormEvent } from "react"
import { useDashboard } from "../dashboard"
import type { AgentKind, Mode } from "../types"

const RESEARCH_EXAMPLES: Array<[string, string]> = [
  ["WAL crashes", "How write-ahead logging makes SQLite survive crashes"],
  ["Grid batteries", "What limits solid-state batteries for grid storage"],
  ["CrowdStrike", "Why the 2024 CrowdStrike outage spread so fast"],
  ["Small reactors", "Economics of small modular nuclear reactors"],
  ["Heartbeat leases", "How heartbeat leases prevent split-brain workers"],
]

const MEETING_EXAMPLE = `Launch sync
Alex will ship the dashboard by Friday.
Priya will review the API contract.
When do we freeze the release?`

type Preset = "full" | "tight" | "cap"

export function Launcher() {
  const { snapshot, startJob, starting } = useDashboard()
  const liveAvailable = snapshot?.meta.live_available ?? false
  const [agent, setAgent] = useState<AgentKind>("research")
  const [topic, setTopic] = useState(RESEARCH_EXAMPLES[0][1])
  const [mode, setMode] = useState<Mode>("demo")
  const [maxSteps, setMaxSteps] = useState(4)
  const [tokenBudget, setTokenBudget] = useState(20000)
  const [cost, setCost] = useState(1)

  function selectAgent(next: AgentKind) {
    setAgent(next)
    if (next === "meeting_notes") {
      setTopic(MEETING_EXAMPLE)
      setMaxSteps(3)
      setTokenBudget(20000)
      setCost(1)
    } else {
      setTopic(RESEARCH_EXAMPLES[0][1])
      setMaxSteps(4)
    }
  }

  function applyPreset(preset: Preset) {
    if (preset === "full") {
      setMaxSteps(agent === "meeting_notes" ? 3 : 4)
      setTokenBudget(20000)
      setCost(1)
    } else if (preset === "tight") {
      setMaxSteps(agent === "meeting_notes" ? 3 : 4)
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
      agent,
      max_steps: maxSteps,
      token_budget: tokenBudget,
      cost_budget_usd: cost,
    })
  }

  const stepChoices = agent === "meeting_notes" ? [1, 2, 3] : [1, 2, 3, 4]

  return (
    <section className="panel p-4">
      <div className="flex items-baseline justify-between gap-3">
        <h2 className="text-base font-medium">Job launcher</h2>
        <span className="kicker">{agent === "meeting_notes" ? "langgraph" : "research"}</span>
      </div>
      <form className="mt-3 grid min-w-0 gap-3" onSubmit={onSubmit}>
        <div className="flex flex-wrap gap-1">
          <button type="button" className="btn" aria-pressed={agent === "research"} onClick={() => selectAgent("research")}>
            Research agent
          </button>
          <button
            type="button"
            className="btn"
            aria-pressed={agent === "meeting_notes"}
            onClick={() => selectAgent("meeting_notes")}
          >
            Meeting-notes agent
          </button>
        </div>
        <label className="grid gap-1">
          <span className="kicker">{agent === "meeting_notes" ? "Meeting notes" : "Topic"}</span>
          <textarea
            className="area"
            rows={agent === "meeting_notes" ? 5 : 2}
            value={topic}
            maxLength={4000}
            onChange={(event) => setTopic(event.target.value)}
            placeholder={
              agent === "meeting_notes" ? "Paste messy meeting notes…" : "What should the agent research?"
            }
          />
        </label>
        {agent === "research" ? (
          <div className="flex flex-wrap gap-1.5">
            {RESEARCH_EXAMPLES.map(([label, example]) => (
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
        ) : (
          <p className="text-sm text-[var(--muted)]">
            LangGraph runs three durable tasks: parse notes → extract actions → draft follow-up. Kill a worker mid-way and the next one continues from the last checkpoint.
          </p>
        )}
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
            <span className="kicker">Step cap · stop after this many tasks</span>
            <div className="flex gap-1">
              {stepChoices.map((count) => (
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
              title={liveAvailable ? "Use the configured model" : "Set OPENAI_API_KEY on the server"}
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
          {agent === "meeting_notes"
            ? "Custom agent on a LangGraph task graph. Results travel task → bus → next task."
            : liveAvailable
              ? "Live mode fetches public pages and calls the configured model."
              : "Demo research uses synthetic sources. No API key required."}
        </p>
      </form>
    </section>
  )
}
