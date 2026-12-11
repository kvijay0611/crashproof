import { heartbeatAge } from "../format"
import { useDashboard } from "../dashboard"

export function WorkersPanel() {
  const { snapshot, onKill, killing, onSpawn, spawning } = useDashboard()
  const workers = snapshot?.workers ?? []
  const now = snapshot?.server_now ?? Date.now() / 1000
  const interval = snapshot?.meta.heartbeat_interval ?? 2
  const jobs = snapshot?.jobs ?? []

  return (
    <section className="panel p-4">
      <div className="flex items-baseline justify-between gap-3">
        <h2 className="text-base font-medium">Workers</h2>
        <span className="kicker">
          heartbeat {interval.toFixed(1)}s · lease {snapshot?.meta.lease_seconds ?? 6}s
        </span>
      </div>
      <div className="mt-3 grid gap-3">
        {workers.map((worker) => {
          const ageSeconds =
            worker.heartbeat_at == null ? null : Math.max(0, now - worker.heartbeat_at)
          const live = worker.status === "alive" && ageSeconds != null && ageSeconds < interval * 2.5
          const killed = worker.status === "killed" || (!live && worker.status !== "alive" && !worker.pid)
          const job = jobs.find((item) => item.id === worker.current_job_id)
          const step = job?.steps.find((item) => item.step_index === worker.current_step)
          const killable = live && Boolean(worker.pid)
          const spawnable = !live
          return (
            <article key={worker.id} className="min-w-0 overflow-hidden border border-[var(--line)] p-3">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className={live ? "dot live" : killed ? "dot dead" : "dot"} />
                  <h3 className="font-medium">{worker.id}</h3>
                </div>
                <span className="kicker">pid {worker.pid ?? "—"}</span>
              </div>
              <p className="mt-2 text-sm text-[var(--muted)]">
                {killed
                  ? "Killed · press Spawn to bring it back"
                  : live
                    ? heartbeatAge(worker.heartbeat_at, now)
                    : worker.status}
              </p>
              <p className="mt-2 truncate text-sm">{job ? job.topic : "Idle"}</p>
              <p className="kicker mt-1">{step ? `Step ${step.step_index} · ${step.name}` : "No step"}</p>
              {worker.respawn_count > 0 ? (
                <p className="kicker mt-2">Respawned {worker.respawn_count}×</p>
              ) : null}
              {killable ? (
                <button
                  type="button"
                  className="kill"
                  disabled={killing === worker.id}
                  onClick={() => void onKill(worker.id)}
                >
                  {killing === worker.id ? "Killing" : "Kill worker"}
                </button>
              ) : (
                <button
                  type="button"
                  className="spawn"
                  disabled={!spawnable || spawning === worker.id}
                  onClick={() => void onSpawn(worker.id)}
                >
                  {spawning === worker.id ? "Spawning" : "Spawn worker"}
                </button>
              )}
            </article>
          )
        })}
        {workers.length === 0 ? <p className="text-sm text-[var(--muted)]">Waiting for the worker pool.</p> : null}
      </div>
    </section>
  )
}
