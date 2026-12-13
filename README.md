# Crashproof

A crash-proof AI job runner. Every job is a sequence of durable tasks. Each finished task is checkpointed in SQLite. Two worker processes heartbeat a lease. Kill one mid-task and the other claims the job, skips what is already saved, and continues from the left checkpoint.

The dashboard ships two agents:

- **Research agent** — four-step Web Research & Report pipeline (Search → Read → Extract → Write).
- **Meeting-notes agent** — a LangGraph graph (`parse_notes` → `extract_actions` → `draft_followup`). Each node is one durable task on the same runner.

Demo mode is the default and needs no API key. Live mode is optional.

## Run it

```bash
./scripts/demo.sh
```

Open [http://localhost:8000](http://localhost:8000). There is no login.

### Free deploy on Render

Use a **Web Service** from this repo. Set the language to Python and pin **3.12** (the repo includes `runtime.txt`).

- **Build command:** `./scripts/render-build.sh`
- **Start command:** `./scripts/render-start.sh`
- Leave environment variables empty for Demo mode.

Free instances sleep when idle and do not keep a disk, so jobs reset after sleep. That is enough for a portfolio click-through.

### Try a crash

1. Pick **Research agent** or **Meeting-notes agent**, leave **Full run**, press **Start job**.
2. Wait until a middle step says Running.
3. Press **Kill worker** on the worker that owns the job.
4. The other worker reclaims the lease within a few seconds. Earlier steps stay checkpointed. The job badge reads **Recovered from checkpoint**.
5. If you kill both workers, use **Spawn worker** to bring one back. It resumes from the last checkpoint.
6. Use **Clear history** when you want a clean dashboard.

Other presets:

- **Tight budget** stops the job before a later step would exceed the token or cost cap.
- **Two-step cap** checkpoints two tasks and stops on purpose.

`./scripts/test.sh` runs the backend suite, including a real two-process failover.

## How the task bus works

Creating a job emits `task.queued` for each step. A worker emits `task.started`, then `task.completed` with the checkpointed result. The master emits `run.advanced` so the next incomplete task can run.

That is the same shape as a Kafka job/result loop, implemented here on SQLite so the free demo stays simple. Events are stored in `task_bus` and mirrored into the activity log.

## Agents

| Agent | Tasks | Notes |
| --- | --- | --- |
| Research | `search_web` → `read_top_pages` → `extract_key_facts` → `write_cited_report` | Synthetic sources in Demo. Live mode can search/fetch/call a model. |
| Meeting notes (LangGraph) | `parse_notes` → `extract_actions` → `draft_followup` | Paste messy notes. Demo needs no key. Live can draft the follow-up with OpenAI when a key is set. |

Pick the agent in the Job launcher. Kill a worker mid-graph and recovery still works — completed LangGraph nodes are not re-run.

## Use it with your own AI agent

Register plain Python functions as steps. Checkpointing, heartbeats, crash recovery, retries, budget caps, and replay apply the same way.

Run this from the `backend` directory (`PYTHONPATH` is the current directory there):

```python
from app.workflow import Workflow

digest = Workflow("digest")

@digest.step
def fetch_data(ctx):
    return {"rows": ["alpha", "beta", ctx.topic]}

@digest.step
def analyze(ctx):
    return {"count": len(ctx.prior[1]["rows"])}

@digest.step
def send_summary(ctx):
    return {"summary": f"{ctx.prior[2]['count']} rows ready"}

print(digest.run("weekly metrics")["status"])
```

Earlier steps are available as `ctx.prior[1]`, `ctx.prior[2]`, and so on. A finished step is not run again. Import the module that defines the workflow in the worker process when you want the pool to resume it after a crash.

## Architecture

```mermaid
flowchart LR
  UI["React dashboard"] -->|REST + SSE| API["FastAPI"]
  API --> DB[("SQLite WAL")]
  API --> Bus["task_bus events"]
  Bus --> DB
  W1["Worker 1"] --> DB
  W2["Worker 2"] --> DB
  API -->|SIGKILL / Spawn| W1
  W2 -->|claim expired lease| DB
  LG["LangGraph meeting agent"] --> W1
  Research["Research agent"] --> W2
```

```mermaid
sequenceDiagram
  participant UI as Dashboard
  participant API as FastAPI
  participant Bus as Task bus
  participant W1 as Worker 1
  participant W2 as Worker 2
  participant DB as SQLite
  UI->>API: Start job (research or meeting_notes)
  API->>DB: Insert job and pending tasks
  API->>Bus: task.queued for each step
  W1->>DB: Claim lease
  W1->>Bus: task.started
  W1->>DB: Checkpoint step 1
  W1->>Bus: task.completed / run.advanced
  UI->>API: Kill worker 1
  API->>W1: SIGKILL (lease expired)
  Note over W1: Heartbeats stop
  W2->>DB: Claim expired lease
  W2->>DB: Skip checkpointed tasks, finish the rest
  W2->>DB: Mark recovered
```

Workers are separate processes. They coordinate only through SQLite in WAL mode. A claim is a single immediate transaction, so two workers cannot own the same job. Each worker extends the lease on its own pid. A respawned process does not inherit that lease. Heartbeats are about every 2 seconds and the lease lasts 6 seconds, so a dead worker is noticed within a few seconds.

Manual kill holds a worker down until you press **Spawn worker**. That avoids unwanted restart loops during demos.

The in-flight task has no checkpoint yet, so it runs again. Tasks that already committed `completed` are not executed again. Model calls in live mode are at-least-once for the task that was in flight. Checkpointed tasks are not repeated.

A failed task retries with exponential backoff. After the attempt cap, the job is copied to the dead-letter queue. Replay resets the chosen step and everything after it, leaves earlier outputs in place, and queues the job again. An optional prompt note is stored on the job and applied from that step forward.

## Live mode

Demo mode never touches the network. Set these on the server process if you want live research or a live follow-up draft:

```bash
export OPENAI_API_KEY=sk-...
export OPENAI_MODEL=gpt-4o-mini   # optional
./scripts/demo.sh
```

Live research searches Wikipedia, fetches pages with the SSRF checks below, and asks the model for facts and the brief. Live meeting-notes can ask the model to draft the follow-up email on the last node. The key is read from the environment at request time. It is not written to SQLite, logs, or browser storage.

Useful tunables: `LEASE_SECONDS`, `HEARTBEAT_INTERVAL`, `DEMO_BEAT_SECONDS`, `MAX_ATTEMPTS`, `RATE_LIMIT`, `CORS_ORIGINS`, `PORT`.

## Security

- Request bodies are validated with Pydantic. Topic/notes length, step cap, agent kind, and budgets are bounded. Unknown fields are rejected.
- SQL uses bound parameters only.
- Live fetches allow `http` and `https` on ports 80 and 443. Loopback, private, link-local, CGNAT, and metadata hosts are rejected, including public names that resolve to those addresses. Redirects are checked again. Responses are size-capped and timed out.
- Responses send `Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and `Referrer-Policy: no-referrer`.
- Browser clients are same-origin unless `CORS_ORIGINS` lists specific origins. Credentials are not allowed.
- Mutating routes are rate-limited per client address. Forwarded headers are not trusted for that key.
- The UI renders text, not HTML. Links are limited to `http` and `https`.

DNS rebinding with a very short TTL is a residual risk: addresses are checked before the connection, and the socket is not pinned to that address.

## Layout

```
backend/app           API, engine, supervisor, task bus
backend/app/agents    LangGraph meeting-notes agent
backend/tests         checkpoint, failover, bus, budget, DLQ, security
frontend              React + TypeScript + Vite + Tailwind
scripts               demo, test, Render build/start
```

## Tests

```bash
./scripts/test.sh
```

The suite covers checkpoint skip after a crash, a real SIGKILL failover across two processes, the LangGraph meeting-notes graph and task-bus events, a custom 3-step workflow, token and cost caps, the step cap, retry then dead-letter, replay, history clear, SSRF rejection, security headers, rate limiting, and that an API key is not stored.
