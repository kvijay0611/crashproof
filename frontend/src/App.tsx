import { useEffect, useMemo, useState } from "react"
import {
  clearHistory,
  createJob,
  fetchJob,
  fetchSnapshot,
  killWorker,
  replayJob,
  spawnWorker,
} from "./api"
import { ActivityLog } from "./components/ActivityLog"
import { Header } from "./components/Header"
import { Inspector } from "./components/Inspector"
import { Launcher } from "./components/Launcher"
import { Pipeline } from "./components/Pipeline"
import { ReportView } from "./components/ReportView"
import { WorkersPanel } from "./components/WorkersPanel"
import { DashboardContext, type DashboardValue } from "./dashboard"
import type { CreateJobInput, JobDetail, Snapshot } from "./types"

const THEME_KEY = "crashproof-theme"

function initialTheme(): "dark" | "light" {
  const current = document.documentElement.getAttribute("data-theme")
  return current === "light" ? "light" : "dark"
}

export function App() {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null)
  const [connected, setConnected] = useState(false)
  const [selectedId, setSelectedId] = useState<string | null>(
    () => new URLSearchParams(window.location.search).get("job"),
  )
  const [stepByJob, setStepByJob] = useState<Record<string, number>>({})
  const [detail, setDetail] = useState<JobDetail | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [theme, setTheme] = useState<"dark" | "light">(initialTheme)
  const [starting, setStarting] = useState(false)
  const [killing, setKilling] = useState<string | null>(null)
  const [spawning, setSpawning] = useState<string | null>(null)
  const [clearing, setClearing] = useState(false)
  const [replaying, setReplaying] = useState(false)

  useEffect(() => {
    let source: EventSource | null = null
    let stopped = false
    let timer = 0
    const connect = () => {
      source = new EventSource("/api/stream")
      source.addEventListener("snapshot", (event) => {
        try {
          const next = JSON.parse((event as MessageEvent).data) as Snapshot
          if (!next.jobs) return
          setSnapshot(next)
          setConnected(true)
        } catch {
          setConnected(false)
        }
      })
      source.onerror = () => {
        setConnected(false)
        source?.close()
        if (!stopped) timer = window.setTimeout(connect, 1000)
      }
    }
    void fetchSnapshot()
      .then((next) => {
        setSnapshot(next)
        setConnected(true)
      })
      .catch(() => setConnected(false))
    connect()
    return () => {
      stopped = true
      window.clearTimeout(timer)
      source?.close()
    }
  }, [])

  const selectedJob = snapshot?.jobs.find((job) => job.id === selectedId) ?? null
  const signature = useMemo(() => {
    if (!selectedJob) return selectedId ?? ""
    return selectedJob.steps
      .map((step) => `${step.status}:${step.attempt_count}:${step.finished_at ?? ""}:${step.error ?? ""}`)
      .join("|")
  }, [selectedJob, selectedId])

  useEffect(() => {
    if (!selectedId) {
      setDetail(null)
      return
    }
    let cancel = false
    fetchJob(selectedId)
      .then((job) => {
        if (!cancel) setDetail(job)
      })
      .catch((err: unknown) => {
        if (!cancel) setError(err instanceof Error ? err.message : "Could not load the job")
      })
    return () => {
      cancel = true
    }
  }, [selectedId, signature])

  function selectJob(id: string) {
    setSelectedId(id)
    const url = new URL(window.location.href)
    url.searchParams.set("job", id)
    window.history.replaceState({}, "", url)
  }

  function clearSelection() {
    setSelectedId(null)
    setDetail(null)
    const url = new URL(window.location.href)
    url.searchParams.delete("job")
    window.history.replaceState({}, "", url)
  }

  const selectedStep = (() => {
    if (!selectedId) return 1
    const chosen = stepByJob[selectedId]
    if (chosen) return chosen
    const steps = selectedJob?.steps ?? []
    const running = steps.find((step) => step.status === "running")
    const done = [...steps].reverse().find((step) => step.status === "completed")
    return (running ?? done ?? steps[0])?.step_index ?? 1
  })()

  function setSelectedStep(step: number) {
    if (!selectedId) return
    setStepByJob((current) => ({ ...current, [selectedId]: step }))
  }

  function toggleTheme() {
    const next = theme === "dark" ? "light" : "dark"
    setTheme(next)
    document.documentElement.setAttribute("data-theme", next)
    try {
      localStorage.setItem(THEME_KEY, next)
    } catch {
      /* storage is optional */
    }
  }

  async function startJob(input: CreateJobInput) {
    setError(null)
    setStarting(true)
    try {
      const job = await createJob(input)
      selectJob(job.id)
      setDetail(job)
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Could not start the job")
    } finally {
      setStarting(false)
    }
  }

  async function onKill(id: string) {
    setError(null)
    setKilling(id)
    try {
      await killWorker(id)
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Could not kill the worker")
    } finally {
      setKilling(null)
    }
  }

  async function onSpawn(id: string) {
    setError(null)
    setSpawning(id)
    try {
      await spawnWorker(id)
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Could not spawn the worker")
    } finally {
      setSpawning(null)
    }
  }

  async function clearJobs() {
    setError(null)
    setClearing(true)
    try {
      await clearHistory()
      clearSelection()
      const next = await fetchSnapshot()
      setSnapshot(next)
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Could not clear history")
    } finally {
      setClearing(false)
    }
  }

  async function replay(fromStep: number, instructions: string) {
    if (!selectedId) return
    setError(null)
    setReplaying(true)
    try {
      const job = await replayJob(selectedId, fromStep, instructions)
      setDetail(job)
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Could not replay the job")
    } finally {
      setReplaying(false)
    }
  }

  const value: DashboardValue = {
    snapshot,
    connected,
    selectedId,
    selectedJob,
    detail,
    selectedStep,
    setSelectedStep,
    selectJob,
    error,
    dismissError: () => setError(null),
    theme,
    toggleTheme,
    startJob,
    starting,
    onKill,
    killing,
    onSpawn,
    spawning,
    clearJobs,
    clearing,
    replay,
    replaying,
  }

  return (
    <DashboardContext.Provider value={value}>
      <div className="app-shell">
        <Header />
        <main className="mx-auto w-full max-w-[1600px] px-4 py-4 md:px-6 md:py-6 xl:px-8">
          {error ? (
            <div className="mb-4 flex items-start justify-between gap-3 border border-[var(--danger)] px-3 py-2 text-sm" role="alert">
              <p>{error}</p>
              <button type="button" className="btn" onClick={() => setError(null)}>
                Dismiss
              </button>
            </div>
          ) : null}
          <div className="grid items-start gap-4 xl:grid-cols-[minmax(18rem,22rem)_minmax(0,1fr)]">
            <div className="grid min-w-0 gap-4 overflow-x-hidden">
              <Launcher />
            </div>
            <div className="min-w-0">
              <Pipeline />
            </div>
          </div>
          <div className="mt-4 grid items-start gap-4 md:grid-cols-2">
            <WorkersPanel />
            <ReportView />
          </div>
          <div className="mt-4 grid items-start gap-4 xl:grid-cols-2">
            <Inspector />
            <ActivityLog />
          </div>
          <p className="kicker mt-4">SQLite WAL · two workers · checkpoint after every step · demo sources are synthetic</p>
        </main>
      </div>
    </DashboardContext.Provider>
  )
}
