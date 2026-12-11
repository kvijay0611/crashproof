import { safeHref } from "../format"
import { useDashboard } from "../dashboard"
import type { ReportCitation } from "../types"

function Citation({ item, index }: { item: ReportCitation; index: number }) {
  const href = safeHref(item.url)
  const number = item.n ?? index + 1
  return (
    <li className="text-sm">
      <span className="kicker mr-2">[{number}]</span>
      {href ? (
        <a className="underline decoration-[var(--line)] underline-offset-2" href={href} target="_blank" rel="noreferrer">
          {item.title || href}
        </a>
      ) : (
        <span>{item.title || "Untitled source"}</span>
      )}
      {item.outlet ? <span className="text-[var(--muted)]"> — {item.outlet}</span> : null}
      {item.simulated ? <span className="kicker ml-2">simulated</span> : null}
    </li>
  )
}

export function ReportView() {
  const { detail, selectedJob } = useDashboard()
  const report = detail && detail.id === selectedJob?.id ? detail.report : null
  const waiting = selectedJob && !report

  return (
    <section className="panel p-4">
      <div className="flex items-baseline justify-between gap-3">
        <h2 className="text-base font-medium">Report</h2>
        {report?.simulated ? <span className="kicker">synthetic sources</span> : null}
      </div>
      {!selectedJob ? (
        <p className="mt-3 text-sm text-[var(--muted)]">The cited brief lands here when step 4 checkpoints, or earlier if the job halts.</p>
      ) : waiting ? (
        <p className="mt-3 text-sm text-[var(--muted)]">Waiting for a checkpointed report.</p>
      ) : report ? (
        <article className="mt-3 grid gap-4">
          <header>
            <h3 className="font-serif text-2xl italic leading-tight">{report.title || selectedJob.topic}</h3>
            {report.summary ? <p className="mt-2 text-sm leading-relaxed">{report.summary}</p> : null}
          </header>
          {(report.sections ?? []).map((section) => (
            <section key={section.heading}>
              <h4 className="text-sm font-medium">{section.heading}</h4>
              <p className="mt-1 text-sm leading-relaxed text-[var(--muted)]">{section.body}</p>
            </section>
          ))}
          {(report.facts ?? []).length > 0 ? (
            <section>
              <h4 className="kicker">Facts</h4>
              <ul className="mt-2 grid gap-2">
                {(report.facts ?? []).map((fact) => (
                  <li key={fact.text} className="text-sm">
                    {fact.text}{" "}
                    <span className="kicker">
                      [{fact.citation ?? "—"}] {fact.confidence ?? ""}
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          ) : null}
          {(report.citations ?? []).length > 0 ? (
            <section>
              <h4 className="kicker">Citations</h4>
              <ol className="mt-2 grid gap-1.5">
                {(report.citations ?? []).map((item, index) => (
                  <Citation key={`${item.url ?? item.title ?? index}`} item={item} index={index} />
                ))}
              </ol>
            </section>
          ) : null}
        </article>
      ) : null}
    </section>
  )
}
