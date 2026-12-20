import { useDashboard } from "../dashboard"

export function Header() {
  const { snapshot, connected, theme, toggleTheme } = useDashboard()
  const live = snapshot?.meta.live_available
  return (
    <header className="border-b border-[var(--line)]">
      <div className="mx-auto flex w-full max-w-[1600px] flex-wrap items-end justify-between gap-4 px-4 py-5 md:px-6 xl:px-8">
        <div>
          <p className="kicker">LangGraph · Kafka · checkpoints</p>
          <h1 className="mt-1 font-serif text-[2rem] italic leading-none tracking-tight">Crashproof</h1>
          <p className="mt-2 max-w-xl text-[var(--muted)]">
            Crash-safe execution for a multi-step LangGraph agent. Kill a worker mid-node. The next worker continues from the last save.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span className="kicker inline-flex items-center gap-2">
            <span className={connected ? "dot live" : "dot"} />
            {connected ? "stream live" : "reconnecting"}
          </span>
          <span className="badge" data-mode={live ? "live" : "demo"}>
            {live ? `Model · ${snapshot?.meta.model}` : "Model key missing"}
          </span>
          <button type="button" className="btn" onClick={toggleTheme}>
            {theme === "dark" ? "Light" : "Dark"}
          </button>
        </div>
      </div>
    </header>
  )
}
