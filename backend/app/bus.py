"""Thin task/result bus.

Kafka-shaped semantics on SQLite:
  task.queued  → master enqueued a step
  task.started → worker picked it up
  task.completed → result saved (checkpoint)
  task.failed → step failed
  run.advanced → master can start the next task from accumulated results
"""

from __future__ import annotations

import json
from typing import Any

from app import clock

TASK_QUEUED = "task.queued"
TASK_STARTED = "task.started"
TASK_COMPLETED = "task.completed"
TASK_FAILED = "task.failed"
RUN_ADVANCED = "run.advanced"


def emit(
    conn,
    *,
    kind: str,
    message: str,
    job_id: str | None = None,
    worker_id: str | None = None,
    step_index: int | None = None,
    payload: dict[str, Any] | None = None,
) -> None:
    """Write one bus event. Safe inside an open transaction."""
    body = payload or {}
    if step_index is not None:
        body = {**body, "step_index": step_index}
    conn.execute(
        """
        INSERT INTO task_bus (job_id, worker_id, step_index, kind, message, payload_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            job_id,
            worker_id,
            step_index,
            kind,
            message[:500],
            json.dumps(body, ensure_ascii=False),
            clock.now(),
        ),
    )
    # Also mirror into the human event log so the dashboard stays familiar.
    conn.execute(
        """
        INSERT INTO events (job_id, worker_id, kind, message, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (job_id, worker_id, kind, message[:500], clock.now()),
    )
    conn.execute(
        """
        DELETE FROM task_bus
        WHERE id < (SELECT COALESCE(MAX(id), 0) FROM task_bus) - 1000
        """
    )
    conn.execute(
        """
        DELETE FROM events
        WHERE id < (SELECT COALESCE(MAX(id), 0) FROM events) - 500
        """
    )


def list_bus(settings, limit: int = 40) -> list[dict[str, Any]]:
    from app.db import connection

    with connection(settings) as conn:
        rows = conn.execute(
            "SELECT * FROM task_bus ORDER BY id DESC LIMIT ?",
            (max(1, min(limit, 100)),),
        ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        try:
            item["payload"] = json.loads(item.pop("payload_json") or "{}")
        except json.JSONDecodeError:
            item["payload"] = {}
        items.append(item)
    return items
