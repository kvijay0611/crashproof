import { clock } from "../format"
import { useDashboard } from "../dashboard"

export function ActivityLog() {
  const { snapshot, selectJob } = useDashboard()
  const events = snapshot?.events ?? []
  const letters = snapshot?.dead_letters ?? []

  return (
    <section className="panel mt-4 p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-3">
        <h2 className="text-base font-medium">Event log</h2>
        <span className="kicker">{letters.length} dead letter{letters.length === 1 ? "" : "s"}</span>
      </div>
      {letters.length > 0 ? (
        <ul className="mt-3 grid gap-2">
          {letters.map((letter) => (
            <li key={letter.id} className="border border-[var(--danger)] p-3">
              <p className="text-sm">{letter.reason}</p>
              <div className="mt-2 flex items-center justify-between gap-3">
                <span className="kicker">
                  {clock(letter.created_at)} · {letter.attempts} attempts
                </span>
                <button type="button" className="btn" onClick={() => selectJob(letter.job_id)}>
                  Open job
                </button>
              </div>
            </li>
          ))}
        </ul>
      ) : null}
      <div className="mt-3">
        {events.length === 0 ? (
          <p className="text-sm text-[var(--muted)]">Claims, checkpoints, kills, and replays show up here.</p>
        ) : (
          events.map((event) => (
            <div key={event.id} className="log-row">
              <span className="text-[var(--muted)]">{clock(event.created_at)}</span>
              <span>{event.kind}</span>
              <span className="min-w-0">{event.message}</span>
            </div>
          ))
        )}
      </div>
    </section>
  )
}
