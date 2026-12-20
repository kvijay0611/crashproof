# Crashproof

Crash-safe execution for a multi-step LangGraph agent.

The product is one research agent with four nodes: Search Web, Read Top Pages, Extract Key Facts, Write Cited Report. Kafka carries each node as a task and carries the result back. SQLite stores the checkpoint. If a worker dies, another worker continues from the last saved node. A finished node is not run again.

Viewers do not paste an API key. The server needs `OPENAI_API_KEY`. Search and read use public Wikipedia pages. Extract and write call the model.

## What you need

- Apache Kafka on `KAFKA_BOOTSTRAP_SERVERS` (default `127.0.0.1:9092`)
- `OPENAI_API_KEY` on the server
- A persistent disk or database if jobs must survive a host restart

Render Free cannot honestly host this: it has no Kafka broker and no durable disk.

## Run it

Install Apache Kafka, then:

```bash
export KAFKA_HOME=$HOME/kafka
./scripts/start-kafka.sh
export OPENAI_API_KEY=sk-...
export KAFKA_BOOTSTRAP_SERVERS=127.0.0.1:9092
./scripts/demo.sh
```

Open [http://localhost:8000](http://localhost:8000).

Try a crash:

1. Press **Start job**.
2. Wait until a middle node says Running.
3. Press **Kill worker** on the worker that owns the job.
4. The other worker consumes the unfinished Kafka task, skips checkpointed nodes, and continues.
5. If both workers are killed, checkpoints stay in SQLite. Press **Spawn worker** to resume.

## How a job moves

1. The dashboard starts a job. The API writes the job and publishes `crashproof.tasks` for node 1.
2. A worker consumes the task, claims a lease, and runs one LangGraph node.
3. The node output is checkpointed in SQLite.
4. The worker publishes `crashproof.results`.
5. The orchestrator reads the result and publishes the next task.
6. Repeat until the graph is done.

Kill one worker: the lease expires and Kafka redelivers the unfinished task. Kill both: nothing runs, memory stays in SQLite, Spawn resumes from the last checkpoint. The node that was in flight runs again. Completed nodes stay skipped.

## Architecture

```mermaid
flowchart LR
  UI["Dashboard"] --> API["FastAPI"]
  API --> DB[("SQLite checkpoints")]
  API --> KT["Kafka tasks"]
  KT --> W1["Worker 1"]
  KT --> W2["Worker 2"]
  W1 --> LG["LangGraph node"]
  W2 --> LG
  LG --> DB
  W1 --> KR["Kafka results"]
  W2 --> KR
  KR --> ORCH["Orchestrator"]
  ORCH --> KT
```

## Tests

```bash
./scripts/start-kafka.sh
./scripts/test.sh
```

Automated tests use a test-only model stand-in (`CRASHPROOF_TEST_MODEL`). The product path calls the real model and public pages.

## Security

- Request bodies are validated. Unknown fields are rejected.
- SQL uses bound parameters only.
- Page fetches allow public `http` and `https` only. Loopback, private, and metadata hosts are rejected.
- The model key is read from the environment and is not written to SQLite, logs, or the browser.
- The UI renders text, not HTML.
