from __future__ import annotations

import json
import time
import uuid
from typing import Any

from app import bus, clock
from app.db import connection, init_db, transaction
from app.errors import CrashInterrupt, JobBusy, LostLease, StepAlreadyDone
from app.protocol import ResearchAgent, StepContext, StepResult
from app.security import redact
from app.settings import Settings
from app.steps import STEP_DEFS, STEP_NAMES, STEP_SUMMARIES


class _Abort(Exception):
    """Roll the open transaction back and report a lost checkpoint race."""


def backoff_delay(attempt: int, settings: Settings) -> float:
    power = max(0, attempt - 1)
    raw = settings.backoff_base_seconds * (2**power)
    return min(settings.backoff_max_seconds, raw)


def create_job(
    settings: Settings,
    *,
    topic: str,
    mode: str,
    max_steps: int,
    token_budget: int,
    cost_budget_micro_usd: int,
    steps: list[tuple[int, str]] | None = None,
    config: dict | None = None,
) -> dict[str, Any]:
    init_db(settings)
    job_id = str(uuid.uuid4())
    created = clock.now()
    step_rows = steps if steps is not None else [(int(step["index"]), str(step["name"])) for step in STEP_DEFS]
    with connection(settings) as conn:
        with transaction(conn):
            conn.execute(
                """
                INSERT INTO jobs (
                    id, topic, mode, status, max_steps, token_budget, cost_budget_micro_usd,
                    max_attempts, config_json, created_at, updated_at
                ) VALUES (?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    topic,
                    mode,
                    max_steps,
                    token_budget,
                    cost_budget_micro_usd,
                    settings.max_attempts,
                    json.dumps(config or {}),
                    created,
                    created,
                ),
            )
            for index, name in step_rows:
                conn.execute(
                    """
                    INSERT INTO steps (job_id, step_index, name, status)
                    VALUES (?, ?, ?, 'pending')
                    """,
                    (job_id, index, name),
                )
                bus.emit(
                    conn,
                    kind=bus.TASK_QUEUED,
                    message=f"Task queued · {name}",
                    job_id=job_id,
                    step_index=index,
                    payload={"task": name},
                )
            _event(conn, job_id, None, "job.created", f"Queued “{topic[:80]}” ({mode})")
    return get_job(settings, job_id)


def get_job(settings: Settings, job_id: str) -> dict[str, Any]:
    with connection(settings) as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if row is None:
        raise KeyError(job_id)
    return _job_from_row(row)


def list_steps(settings: Settings, job_id: str) -> list[dict[str, Any]]:
    with connection(settings) as conn:
        rows = conn.execute(
            "SELECT * FROM steps WHERE job_id = ? ORDER BY step_index",
            (job_id,),
        ).fetchall()
    return [_step_from_row(row) for row in rows]


def list_events(settings: Settings, limit: int = 40) -> list[dict[str, Any]]:
    with connection(settings) as conn:
        rows = conn.execute(
            "SELECT * FROM events ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


def list_dead_letters(settings: Settings, limit: int = 20) -> list[dict[str, Any]]:
    with connection(settings) as conn:
        rows = conn.execute(
            "SELECT * FROM dead_letters ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        item["payload"] = _loads(item.pop("payload_json"), {})
        items.append(item)
    return items


def clear_history(settings: Settings) -> dict[str, int]:
    """Delete finished and queued jobs. Live running jobs are left alone."""
    init_db(settings)
    now = clock.now()
    with connection(settings) as conn:
        with transaction(conn):
            rows = conn.execute(
                """
                SELECT id FROM jobs
                WHERE status IN ('pending', 'completed', 'halted', 'dead_letter')
                """
            ).fetchall()
            ids = [row["id"] for row in rows]
            if not ids:
                return {"deleted": 0}
            placeholders = ",".join("?" for _ in ids)
            conn.execute(f"DELETE FROM steps WHERE job_id IN ({placeholders})", ids)
            conn.execute(f"DELETE FROM dead_letters WHERE job_id IN ({placeholders})", ids)
            conn.execute(f"DELETE FROM events WHERE job_id IN ({placeholders})", ids)
            conn.execute(f"DELETE FROM jobs WHERE id IN ({placeholders})", ids)
            conn.execute(
                """
                INSERT INTO events (job_id, worker_id, kind, message, created_at)
                VALUES (NULL, NULL, 'history.cleared', ?, ?)
                """,
                (f"Cleared {len(ids)} job(s) from history", now),
            )
            conn.execute(
                """
                UPDATE workers
                SET current_job_id = NULL, current_step = NULL
                WHERE current_job_id IN ({placeholders})
                """.format(placeholders=placeholders),
                ids,
            )
    return {"deleted": len(ids)}


def claim_job(
    settings: Settings,
    worker_id: str,
    pid: int,
    *,
    only_id: str | None = None,
) -> dict[str, Any] | None:
    """Atomically take the oldest job whose lease is free."""
    init_db(settings)
    now = clock.now()
    job_id: str | None = None
    with connection(settings) as conn:
        try:
            with transaction(conn):
                query = """
                    SELECT * FROM jobs
                    WHERE status IN ('pending', 'running')
                      AND (lease_expires_at IS NULL OR lease_expires_at < ?)
                """
                params: list[Any] = [now]
                if only_id is not None:
                    query += " AND id = ?"
                    params.append(only_id)
                query += " ORDER BY created_at LIMIT 1"
                row = conn.execute(query, params).fetchone()
                if row is None:
                    raise _Abort()
                completed = conn.execute(
                    """
                    SELECT COUNT(*) AS n FROM steps
                    WHERE job_id = ? AND status = 'completed'
                    """,
                    (row["id"],),
                ).fetchone()["n"]
                previous = row["worker_id"]
                previous_pid = row["owner_pid"]
                takeover = previous is not None and (previous != worker_id or previous_pid != pid)
                recovered_now = 1 if takeover and completed else 0
                lease = now + settings.lease_seconds
                cur = conn.execute(
                    """
                    UPDATE jobs
                    SET status = 'running',
                        worker_id = ?,
                        owner_pid = ?,
                        lease_expires_at = ?,
                        updated_at = ?,
                        started_at = COALESCE(started_at, ?),
                        recovered = CASE WHEN ? = 1 THEN 1 ELSE recovered END,
                        recovery_count = recovery_count + ?
                    WHERE id = ?
                      AND status IN ('pending', 'running')
                      AND (lease_expires_at IS NULL OR lease_expires_at < ?)
                    """,
                    (
                        worker_id,
                        pid,
                        lease,
                        now,
                        now,
                        recovered_now,
                        recovered_now,
                        row["id"],
                        now,
                    ),
                )
                if cur.rowcount != 1:
                    raise _Abort()
                conn.execute(
                    """
                    UPDATE workers
                    SET current_job_id = ?, heartbeat_at = ?, status = 'alive', pid = ?
                    WHERE id = ?
                    """,
                    (row["id"], now, pid, worker_id),
                )
                if recovered_now:
                    _event(
                        conn,
                        row["id"],
                        worker_id,
                        "job.recovered",
                        f"{worker_id} reclaimed the job and will skip {completed} checkpointed step(s)",
                    )
                else:
                    _event(conn, row["id"], worker_id, "job.claimed", f"{worker_id} claimed the job")
                job_id = row["id"]
        except _Abort:
            return None
    if job_id is None:
        return None
    return get_job(settings, job_id)


def heartbeat(settings: Settings, worker_id: str, pid: int, job_id: str | None) -> None:
    """Refresh a worker pulse. A new pid cannot extend a lease it does not own."""
    now = clock.now()
    with connection(settings) as conn:
        with transaction(conn):
            cur = conn.execute(
                """
                UPDATE workers
                SET heartbeat_at = ?, pid = ?, status = 'alive'
                WHERE id = ? AND status != 'killed'
                """,
                (now, pid, worker_id),
            )
            if job_id and cur.rowcount == 1:
                conn.execute(
                    """
                    UPDATE jobs
                    SET lease_expires_at = ?, updated_at = ?
                    WHERE id = ? AND worker_id = ? AND owner_pid = ? AND status = 'running'
                    """,
                    (now + settings.lease_seconds, now, job_id, worker_id, pid),
                )


def expire_running_leases(settings: Settings) -> None:
    """Drop live leases after workers have been stopped so a restart can reclaim."""
    with connection(settings) as conn:
        conn.execute(
            "UPDATE jobs SET lease_expires_at = ? WHERE status = 'running'",
            (clock.now() - 1,),
        )


def clear_assignment(settings: Settings, worker_id: str, pid: int) -> None:
    with connection(settings) as conn:
        conn.execute(
            """
            UPDATE workers
            SET current_job_id = NULL, current_step = NULL
            WHERE id = ? AND pid = ?
            """,
            (worker_id, pid),
        )


def replay_job(settings: Settings, job_id: str, from_step: int, instructions: str | None) -> dict[str, Any]:
    now = clock.now()
    with connection(settings) as conn:
        with transaction(conn):
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                raise KeyError(job_id)
            lease = row["lease_expires_at"]
            if row["status"] == "running" and lease is not None and lease >= now:
                raise JobBusy()
            steps = conn.execute(
                "SELECT * FROM steps WHERE job_id = ? ORDER BY step_index",
                (job_id,),
            ).fetchall()
            tokens = int(row["tokens_used"])
            cost = int(row["cost_micro_usd"])
            for step in steps:
                if int(step["step_index"]) < from_step:
                    continue
                tokens -= int(step["tokens_used"])
                cost -= int(step["cost_micro_usd"])
                conn.execute(
                    """
                    UPDATE steps
                    SET status = 'pending',
                        output_json = NULL,
                        input_json = NULL,
                        attempt_count = 0,
                        tokens_used = 0,
                        cost_micro_usd = 0,
                        progress = 0,
                        progress_note = NULL,
                        worker_id = NULL,
                        error = NULL,
                        started_at = NULL,
                        finished_at = NULL
                    WHERE job_id = ? AND step_index = ?
                    """,
                    (job_id, step["step_index"]),
                )
            config = _loads(row["config_json"], {})
            if not isinstance(config, dict):
                config = {}
            if instructions:
                config["instructions"] = instructions
            else:
                config.pop("instructions", None)
            conn.execute(
                """
                UPDATE jobs
                SET status = 'pending',
                    worker_id = NULL,
                    owner_pid = NULL,
                    lease_expires_at = NULL,
                    tokens_used = ?,
                    cost_micro_usd = ?,
                    config_json = ?,
                    report_json = NULL,
                    halt_reason = NULL,
                    error = NULL,
                    finished_at = NULL,
                    updated_at = ?,
                    recovered = 0
                WHERE id = ?
                """,
                (
                    max(0, tokens),
                    max(0, cost),
                    json.dumps(config, ensure_ascii=False),
                    now,
                    job_id,
                ),
            )
            note = instructions or "prompt unchanged"
            _event(conn, job_id, None, "job.replayed", f"Replay from step {from_step} ({note[:120]})")
    return get_job(settings, job_id)


def release_lease(settings: Settings, job_id: str, worker_id: str, pid: int) -> None:
    """Drop ownership after one checkpointed node so the next Kafka task can be claimed."""
    now = clock.now()
    with connection(settings) as conn:
        with transaction(conn):
            conn.execute(
                """
                UPDATE jobs
                SET worker_id = NULL,
                    owner_pid = NULL,
                    lease_expires_at = NULL,
                    updated_at = ?
                WHERE id = ? AND worker_id = ? AND owner_pid = ? AND status = 'running'
                """,
                (now, job_id, worker_id, pid),
            )
            conn.execute(
                """
                UPDATE workers
                SET current_job_id = NULL, current_step = NULL
                WHERE id = ? AND pid = ?
                """,
                (worker_id, pid),
            )


def process_job(
    settings: Settings,
    job_id: str,
    worker_id: str,
    pid: int,
    agent: ResearchAgent,
    *,
    once: bool = False,
) -> str:
    """Run every step that does not already have a checkpoint.

    When once=True, run only the next unfinished node, then release the lease
    so the orchestrator can publish the following Kafka task.
    """
    ran = 0
    while True:
        if not still_owner(settings, job_id, worker_id, pid):
            return "lost"
        job = get_job(settings, job_id)
        steps = list_steps(settings, job_id)
        nxt = next((step for step in steps if step["status"] != "completed"), None)
        if nxt is None:
            return _try_finish(settings, job_id, worker_id, pid)
        if int(nxt["step_index"]) > int(job["max_steps"]):
            return _try_halt(settings, job_id, worker_id, pid, "step_cap")
        ctx = _context(job, nxt, steps)
        try:
            estimated = agent.estimate(int(nxt["step_index"]), ctx)
            est_tokens = max(0, int(estimated[0]))
            est_cost = max(0, int(estimated[1]))
        except Exception as exc:
            return _try_dead_letter(
                settings,
                job_id,
                worker_id,
                pid,
                int(nxt["step_index"]),
                redact(str(exc)) or "estimate failed",
                int(nxt["attempt_count"]),
            )
        if int(job["tokens_used"]) + est_tokens > int(job["token_budget"]):
            return _try_halt(settings, job_id, worker_id, pid, "token_budget")
        if int(job["cost_micro_usd"]) + est_cost > int(job["cost_budget_micro_usd"]):
            return _try_halt(settings, job_id, worker_id, pid, "cost_budget")

        while True:
            if not still_owner(settings, job_id, worker_id, pid):
                return "lost"
            try:
                attempt = begin_step(settings, job_id, int(nxt["step_index"]), worker_id, pid, ctx)
            except LostLease:
                return "lost"
            except StepAlreadyDone:
                break
            progress = _make_progress(settings, job_id, int(nxt["step_index"]), worker_id, pid)
            try:
                result = agent.run(int(nxt["step_index"]), ctx, progress)
            except LostLease:
                return "lost"
            except CrashInterrupt:
                return "crashed"
            except Exception as exc:
                transient = bool(getattr(exc, "transient", True))
                message = redact(str(exc)) or exc.__class__.__name__
                if not transient or attempt >= settings.max_attempts:
                    return _try_dead_letter(
                        settings,
                        job_id,
                        worker_id,
                        pid,
                        int(nxt["step_index"]),
                        message,
                        attempt,
                    )
                _mark_retry(settings, job_id, int(nxt["step_index"]), worker_id, attempt, message)
                try:
                    _sleep_backoff(settings, attempt, job_id, worker_id, pid)
                except LostLease:
                    return "lost"
                continue
            if not isinstance(result, StepResult) or not isinstance(result.output, dict):
                return _try_dead_letter(
                    settings,
                    job_id,
                    worker_id,
                    pid,
                    int(nxt["step_index"]),
                    "Step returned an invalid result",
                    attempt,
                )
            try:
                saved = complete_step(
                    settings,
                    job_id,
                    int(nxt["step_index"]),
                    worker_id,
                    pid,
                    result.output,
                    max(0, int(result.tokens)),
                    max(0, int(result.cost_micro_usd)),
                )
            except LostLease:
                return "lost"
            if not saved:
                return "lost"
            break
        ran += 1
        if once:
            steps = list_steps(settings, job_id)
            remaining = next((step for step in steps if step["status"] != "completed"), None)
            if remaining is None:
                return _try_finish(settings, job_id, worker_id, pid)
            job = get_job(settings, job_id)
            if int(remaining["step_index"]) > int(job["max_steps"]):
                return _try_halt(settings, job_id, worker_id, pid, "step_cap")
            release_lease(settings, job_id, worker_id, pid)
            return "advanced"


def still_owner(settings: Settings, job_id: str, worker_id: str, pid: int) -> bool:
    now = clock.now()
    with connection(settings) as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return _lease_ok(row, worker_id, pid, now)


def begin_step(
    settings: Settings,
    job_id: str,
    step_index: int,
    worker_id: str,
    pid: int,
    ctx: StepContext,
) -> int:
    now = clock.now()
    payload = json.dumps(
        {
            "topic": ctx.topic,
            "mode": ctx.mode,
            "instructions": ctx.instructions,
            "prior_steps": sorted(ctx.prior.keys()),
        },
        ensure_ascii=False,
    )
    with connection(settings) as conn:
        with transaction(conn):
            job = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if not _lease_ok(job, worker_id, pid, now):
                raise LostLease()
            step = conn.execute(
                "SELECT status, attempt_count, name FROM steps WHERE job_id = ? AND step_index = ?",
                (job_id, step_index),
            ).fetchone()
            if step is None:
                raise LostLease()
            if step["status"] == "completed":
                raise StepAlreadyDone()
            attempt = int(step["attempt_count"]) + 1
            cur = conn.execute(
                """
                UPDATE steps
                SET status = 'running',
                    attempt_count = ?,
                    worker_id = ?,
                    error = NULL,
                    progress = 0,
                    progress_note = 'Started',
                    started_at = ?,
                    finished_at = NULL,
                    input_json = ?
                WHERE job_id = ? AND step_index = ? AND status != 'completed'
                """,
                (attempt, worker_id, now, payload, job_id, step_index),
            )
            if cur.rowcount != 1:
                raise LostLease()
            conn.execute(
                """
                UPDATE jobs
                SET lease_expires_at = ?, updated_at = ?
                WHERE id = ? AND worker_id = ? AND owner_pid = ?
                """,
                (now + settings.lease_seconds, now, job_id, worker_id, pid),
            )
            conn.execute(
                """
                UPDATE workers
                SET current_job_id = ?, current_step = ?, heartbeat_at = ?
                WHERE id = ?
                """,
                (job_id, step_index, now, worker_id),
            )
            name = step["name"] or STEP_NAMES.get(step_index, f"Step {step_index}")
            bus.emit(
                conn,
                kind=bus.TASK_STARTED,
                message=f"Task started · {name} · attempt {attempt}",
                job_id=job_id,
                worker_id=worker_id,
                step_index=step_index,
                payload={"task": name, "attempt": attempt},
            )
    return attempt


def complete_step(
    settings: Settings,
    job_id: str,
    step_index: int,
    worker_id: str,
    pid: int,
    output: dict,
    tokens: int,
    cost: int,
) -> bool:
    now = clock.now()
    raw = json.dumps(output, ensure_ascii=False)
    if len(raw) > 200_000:
        output = {"truncated": True, "preview": raw[:20_000]}
        raw = json.dumps(output, ensure_ascii=False)
    try:
        with connection(settings) as conn:
            with transaction(conn):
                cur = conn.execute(
                    """
                    UPDATE steps
                    SET status = 'completed',
                        output_json = ?,
                        tokens_used = ?,
                        cost_micro_usd = ?,
                        progress = 100,
                        progress_note = 'Checkpointed',
                        finished_at = ?,
                        error = NULL
                    WHERE job_id = ? AND step_index = ? AND status = 'running' AND worker_id = ?
                    """,
                    (raw, tokens, cost, now, job_id, step_index, worker_id),
                )
                if cur.rowcount != 1:
                    raise _Abort()
                cur = conn.execute(
                    """
                    UPDATE jobs
                    SET tokens_used = tokens_used + ?,
                        cost_micro_usd = cost_micro_usd + ?,
                        updated_at = ?
                    WHERE id = ? AND worker_id = ? AND owner_pid = ? AND status = 'running'
                    """,
                    (tokens, cost, now, job_id, worker_id, pid),
                )
                if cur.rowcount != 1:
                    raise _Abort()
                step = conn.execute(
                    "SELECT name FROM steps WHERE job_id = ? AND step_index = ?",
                    (job_id, step_index),
                ).fetchone()
                name = (step["name"] if step else None) or STEP_NAMES.get(step_index, f"Step {step_index}")
                bus.emit(
                    conn,
                    kind=bus.TASK_COMPLETED,
                    message=f"Task result · {name} checkpointed · {tokens} tokens",
                    job_id=job_id,
                    worker_id=worker_id,
                    step_index=step_index,
                    payload={"task": name, "tokens": tokens, "cost_micro_usd": cost},
                )
                nxt = conn.execute(
                    """
                    SELECT step_index, name FROM steps
                    WHERE job_id = ? AND status != 'completed'
                    ORDER BY step_index LIMIT 1
                    """,
                    (job_id,),
                ).fetchone()
                if nxt is not None:
                    bus.emit(
                        conn,
                        kind=bus.RUN_ADVANCED,
                        message=f"Master advanced · next task {nxt['name']}",
                        job_id=job_id,
                        worker_id=worker_id,
                        step_index=int(nxt["step_index"]),
                        payload={"next_task": nxt["name"]},
                    )
    except _Abort:
        return False
    return True


def build_snapshot(settings: Settings) -> dict[str, Any]:
    init_db(settings)
    now = clock.now()
    with connection(settings) as conn:
        jobs = conn.execute(
            "SELECT * FROM jobs ORDER BY created_at DESC LIMIT 25"
        ).fetchall()
        workers = conn.execute("SELECT * FROM workers ORDER BY id").fetchall()
        events = conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT 40").fetchall()
        letters = conn.execute(
            "SELECT * FROM dead_letters ORDER BY id DESC LIMIT 20"
        ).fetchall()
        job_ids = [row["id"] for row in jobs]
        steps_by_job: dict[str, list] = {job_id: [] for job_id in job_ids}
        if job_ids:
            placeholders = ",".join("?" for _ in job_ids)
            step_rows = conn.execute(
                f"SELECT * FROM steps WHERE job_id IN ({placeholders}) ORDER BY step_index",
                job_ids,
            ).fetchall()
            for row in step_rows:
                steps_by_job[row["job_id"]].append(row)
    worker_rows = [dict(row) for row in workers]
    by_worker = {row["id"]: row for row in worker_rows}
    public_jobs = []
    for row in jobs:
        job = _job_from_row(row)
        owner = by_worker.get(job["worker_id"] or "")
        stale = False
        if job["status"] == "running":
            heartbeat_at = owner.get("heartbeat_at") if owner else None
            if owner is None or owner.get("pid") != job["owner_pid"]:
                stale = True
            elif heartbeat_at is None or now - float(heartbeat_at) > settings.heartbeat_interval * 2.5:
                stale = True
        public_jobs.append(
            {
                **_public_job(job, include_report=False),
                "owner_stale": stale,
                "steps": [_public_step(_step_from_row(step), full=False) for step in steps_by_job.get(job["id"], [])],
            }
        )
    return {
        "server_now": now,
        "meta": {
            "live_available": settings.live_available,
            "model": settings.openai_model if settings.live_available else None,
            "kafka_bootstrap": settings.kafka_bootstrap,
            "lease_seconds": settings.lease_seconds,
            "heartbeat_interval": settings.heartbeat_interval,
            "worker_count": settings.worker_count,
            "demo_beat_seconds": settings.demo_beat_seconds,
        },
        "workers": [_public_worker(row) for row in worker_rows],
        "jobs": public_jobs,
        "events": [_public_event(dict(row)) for row in events],
        "dead_letters": [_public_letter(row) for row in letters],
    }


def public_job_detail(settings: Settings, job_id: str) -> dict[str, Any]:
    job = get_job(settings, job_id)
    steps = list_steps(settings, job_id)
    return {
        **_public_job(job, include_report=True),
        "steps": [_public_step(step, full=True) for step in steps],
    }


def _try_finish(settings: Settings, job_id: str, worker_id: str, pid: int) -> str:
    try:
        _finish(settings, job_id, worker_id, pid)
    except LostLease:
        return "lost"
    return "completed"


def _try_halt(settings: Settings, job_id: str, worker_id: str, pid: int, reason: str) -> str:
    try:
        _halt(settings, job_id, worker_id, pid, reason)
    except LostLease:
        return "lost"
    return "halted"


def _try_dead_letter(
    settings: Settings,
    job_id: str,
    worker_id: str,
    pid: int,
    step_index: int,
    message: str,
    attempt: int,
) -> str:
    try:
        _dead_letter(settings, job_id, worker_id, pid, step_index, message, attempt)
    except LostLease:
        return "lost"
    return "dead_letter"


def _finish(settings: Settings, job_id: str, worker_id: str, pid: int) -> None:
    now = clock.now()
    with connection(settings) as conn:
        with transaction(conn):
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if not _lease_ok(row, worker_id, pid, now):
                fresh = conn.execute("SELECT status FROM jobs WHERE id = ?", (job_id,)).fetchone()
                if fresh is not None and fresh["status"] == "completed":
                    return
                raise LostLease()
            step_rows = conn.execute(
                "SELECT * FROM steps WHERE job_id = ? ORDER BY step_index",
                (job_id,),
            ).fetchall()
            job = _job_from_row(row)
            steps = [_step_from_row(item) for item in step_rows]
            report = report_from_steps(job, steps, None)
            cur = conn.execute(
                """
                UPDATE jobs
                SET status = 'completed',
                    report_json = ?,
                    halt_reason = NULL,
                    error = NULL,
                    finished_at = ?,
                    updated_at = ?,
                    worker_id = NULL,
                    owner_pid = NULL,
                    lease_expires_at = NULL
                WHERE id = ? AND worker_id = ? AND owner_pid = ? AND status = 'running'
                """,
                (json.dumps(report, ensure_ascii=False), now, now, job_id, worker_id, pid),
            )
            if cur.rowcount != 1:
                raise LostLease()
            _event(conn, job_id, worker_id, "job.completed", "Report checkpointed")
            conn.execute(
                "UPDATE workers SET current_job_id = NULL, current_step = NULL WHERE id = ? AND pid = ?",
                (worker_id, pid),
            )


def _halt(settings: Settings, job_id: str, worker_id: str, pid: int, reason: str) -> None:
    now = clock.now()
    messages = {
        "token_budget": "Halted before the next step because the token budget would be exceeded.",
        "cost_budget": "Halted before the next step because the cost budget would be exceeded.",
        "step_cap": "Stopped at the step cap. Checkpointed steps stay saved.",
    }
    message = messages.get(reason, "Halted.")
    with connection(settings) as conn:
        with transaction(conn):
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if not _lease_ok(row, worker_id, pid, now):
                raise LostLease()
            step_rows = conn.execute(
                "SELECT * FROM steps WHERE job_id = ? ORDER BY step_index",
                (job_id,),
            ).fetchall()
            job = _job_from_row(row)
            steps = [_step_from_row(item) for item in step_rows]
            if reason == "step_cap":
                message = (
                    f"Stopped at the step cap ({job['max_steps']}). Checkpointed steps stay saved."
                )
            report = report_from_steps(job, steps, reason)
            cur = conn.execute(
                """
                UPDATE jobs
                SET status = 'halted',
                    halt_reason = ?,
                    report_json = ?,
                    error = NULL,
                    finished_at = ?,
                    updated_at = ?,
                    worker_id = NULL,
                    owner_pid = NULL,
                    lease_expires_at = NULL
                WHERE id = ? AND worker_id = ? AND owner_pid = ? AND status = 'running'
                """,
                (reason, json.dumps(report, ensure_ascii=False), now, now, job_id, worker_id, pid),
            )
            if cur.rowcount != 1:
                raise LostLease()
            _event(conn, job_id, worker_id, "job.halted", message)
            conn.execute(
                "UPDATE workers SET current_job_id = NULL, current_step = NULL WHERE id = ? AND pid = ?",
                (worker_id, pid),
            )


def _dead_letter(
    settings: Settings,
    job_id: str,
    worker_id: str,
    pid: int,
    step_index: int,
    message: str,
    attempt: int,
) -> None:
    now = clock.now()
    name = STEP_NAMES.get(step_index, f"Step {step_index}")
    reason = f"{name} failed after {attempt} attempt(s): {message}"
    with connection(settings) as conn:
        with transaction(conn):
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if not _lease_ok(row, worker_id, pid, now):
                raise LostLease()
            job = _job_from_row(row)
            conn.execute(
                """
                UPDATE steps
                SET status = 'failed', error = ?, finished_at = ?, progress_note = 'Failed'
                WHERE job_id = ? AND step_index = ? AND status != 'completed'
                """,
                (message, now, job_id, step_index),
            )
            report = {
                "title": job["topic"],
                "mode": job["mode"],
                "simulated": job["mode"] == "demo",
                "halted": False,
                "dead_letter": True,
                "summary": reason,
                "sections": [],
                "facts": [],
                "citations": [],
            }
            cur = conn.execute(
                """
                UPDATE jobs
                SET status = 'dead_letter',
                    error = ?,
                    report_json = ?,
                    finished_at = ?,
                    updated_at = ?,
                    worker_id = NULL,
                    owner_pid = NULL,
                    lease_expires_at = NULL
                WHERE id = ? AND worker_id = ? AND owner_pid = ? AND status = 'running'
                """,
                (reason, json.dumps(report, ensure_ascii=False), now, now, job_id, worker_id, pid),
            )
            if cur.rowcount != 1:
                raise LostLease()
            payload = {
                "topic": job["topic"],
                "mode": job["mode"],
                "step_index": step_index,
                "step_name": name,
                "error": message,
                "attempts": attempt,
            }
            conn.execute(
                """
                INSERT INTO dead_letters (job_id, step_index, reason, attempts, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (job_id, step_index, reason, attempt, json.dumps(payload, ensure_ascii=False), now),
            )
            _event(conn, job_id, worker_id, "job.dead_letter", reason[:300])
            conn.execute(
                "UPDATE workers SET current_job_id = NULL, current_step = NULL WHERE id = ? AND pid = ?",
                (worker_id, pid),
            )


def _mark_retry(
    settings: Settings,
    job_id: str,
    step_index: int,
    worker_id: str,
    attempt: int,
    message: str,
) -> None:
    delay = backoff_delay(attempt, settings)
    with connection(settings) as conn:
        with transaction(conn):
            conn.execute(
                """
                UPDATE steps
                SET error = ?, progress_note = ?
                WHERE job_id = ? AND step_index = ? AND status = 'running'
                """,
                (message, f"Retrying in {delay:.1f}s", job_id, step_index),
            )
            _event(
                conn,
                job_id,
                worker_id,
                "step.retry",
                f"Attempt {attempt} failed ({message}). Backing off {delay:.1f}s",
            )


def _sleep_backoff(settings: Settings, attempt: int, job_id: str, worker_id: str, pid: int) -> None:
    delay = backoff_delay(attempt, settings)
    if delay <= 0:
        if not _touch_lease(settings, job_id, worker_id, pid):
            raise LostLease()
        return
    deadline = time.time() + delay
    while True:
        remaining = deadline - time.time()
        if remaining <= 0:
            break
        if not _touch_lease(settings, job_id, worker_id, pid):
            raise LostLease()
        time.sleep(min(0.2, remaining))


def _touch_lease(settings: Settings, job_id: str, worker_id: str, pid: int) -> bool:
    now = clock.now()
    with connection(settings) as conn:
        cur = conn.execute(
            """
            UPDATE jobs
            SET lease_expires_at = ?, updated_at = ?
            WHERE id = ? AND worker_id = ? AND owner_pid = ? AND status = 'running'
            """,
            (now + settings.lease_seconds, now, job_id, worker_id, pid),
        )
        return cur.rowcount == 1


def _make_progress(settings: Settings, job_id: str, step_index: int, worker_id: str, pid: int):
    def progress(pct: int, note: str) -> None:
        if not _touch_lease(settings, job_id, worker_id, pid):
            raise LostLease()
        bounded = max(0, min(99, int(pct)))
        with connection(settings) as conn:
            conn.execute(
                """
                UPDATE steps
                SET progress = ?, progress_note = ?
                WHERE job_id = ? AND step_index = ? AND status = 'running' AND worker_id = ?
                """,
                (bounded, str(note)[:180], job_id, step_index, worker_id),
            )

    return progress


def report_from_steps(job: dict[str, Any], steps: list[dict[str, Any]], reason: str | None) -> dict[str, Any]:
    by_index = {int(step["step_index"]): step for step in steps}
    chosen = by_index.get(4)
    if chosen is None and reason is None and by_index:
        chosen = by_index[max(by_index)]
    output = chosen.get("output") if chosen else None
    if (
        reason is None
        and chosen
        and chosen["status"] == "completed"
        and isinstance(output, dict)
        and "summary" in output
    ):
        report = dict(output)
        report["mode"] = job["mode"]
        if "simulated" not in report:
            report["simulated"] = False
        report["halted"] = False
        return report
    return _partial_report(job, steps, reason)


def _partial_report(job: dict[str, Any], steps: list[dict[str, Any]], reason: str | None) -> dict[str, Any]:
    facts: list[dict] = []
    citations: list[dict] = []
    completed = 0
    for step in steps:
        if step["status"] != "completed":
            continue
        completed += 1
        output = step.get("output") or {}
        if not isinstance(output, dict):
            continue
        for fact in output.get("facts") or []:
            if isinstance(fact, dict) and fact.get("text"):
                facts.append(fact)
        for source in (output.get("sources") or []) + (output.get("citations") or []):
            if isinstance(source, dict) and source.get("title"):
                citations.append(source)
    summaries = {
        "token_budget": "Halted before the next step because the token budget would be exceeded.",
        "cost_budget": "Halted before the next step because the cost budget would be exceeded.",
        "step_cap": f"Stopped at the step cap ({job['max_steps']}). Earlier checkpoints are saved.",
    }
    return {
        "title": job["topic"],
        "mode": job["mode"],
        "simulated": job["mode"] == "demo",
        "halted": reason is not None,
        "halt_reason": reason,
        "summary": summaries.get(reason or "", "Halted before a report was written."),
        "sections": [
            {
                "heading": "What was checkpointed",
                "body": (
                    f"{completed} step(s) finished. Replay and crash recovery both leave those "
                    "outputs untouched."
                ),
            }
        ],
        "facts": facts[:8],
        "citations": _dedupe_citations(citations)[:8],
    }


def _dedupe_citations(items: list[dict]) -> list[dict]:
    seen: set[str] = set()
    chosen: list[dict] = []
    for item in items:
        key = str(item.get("url") or item.get("title"))
        if key in seen:
            continue
        seen.add(key)
        chosen.append(item)
    return chosen


def _context(job: dict[str, Any], step: dict[str, Any], steps: list[dict[str, Any]]) -> StepContext:
    prior: dict[int, dict] = {}
    for item in steps:
        if (
            item["status"] == "completed"
            and int(item["step_index"]) < int(step["step_index"])
            and isinstance(item.get("output"), dict)
        ):
            prior[int(item["step_index"])] = item["output"]
    config = job.get("config") or {}
    instructions = config.get("instructions") if isinstance(config, dict) else ""
    if not isinstance(instructions, str):
        instructions = ""
    return StepContext(
        job_id=job["id"],
        topic=job["topic"],
        mode=job["mode"],
        step_index=int(step["step_index"]),
        max_steps=int(job["max_steps"]),
        instructions=instructions,
        prior=prior,
    )


def _lease_ok(row, worker_id: str, pid: int, now: float) -> bool:
    if row is None or row["status"] != "running":
        return False
    if row["worker_id"] != worker_id or row["owner_pid"] != pid:
        return False
    lease = row["lease_expires_at"]
    return lease is not None and float(lease) >= now


def _event(conn, job_id: str | None, worker_id: str | None, kind: str, message: str) -> None:
    conn.execute(
        """
        INSERT INTO events (job_id, worker_id, kind, message, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (job_id, worker_id, kind, message[:500], clock.now()),
    )
    conn.execute(
        """
        DELETE FROM events
        WHERE id < (SELECT COALESCE(MAX(id), 0) FROM events) - 500
        """
    )


def _loads(raw: str | None, fallback):
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return fallback


def _job_from_row(row) -> dict[str, Any]:
    config = _loads(row["config_json"], {})
    if not isinstance(config, dict):
        config = {}
    report = _loads(row["report_json"], None)
    return {
        "id": row["id"],
        "topic": row["topic"],
        "mode": row["mode"],
        "status": row["status"],
        "max_steps": row["max_steps"],
        "token_budget": row["token_budget"],
        "cost_budget_micro_usd": row["cost_budget_micro_usd"],
        "tokens_used": row["tokens_used"],
        "cost_micro_usd": row["cost_micro_usd"],
        "worker_id": row["worker_id"],
        "owner_pid": row["owner_pid"],
        "lease_expires_at": row["lease_expires_at"],
        "recovered": bool(row["recovered"]),
        "recovery_count": row["recovery_count"],
        "max_attempts": row["max_attempts"],
        "config": config,
        "report": report,
        "halt_reason": row["halt_reason"],
        "error": row["error"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
    }


def _step_from_row(row) -> dict[str, Any]:
    return {
        "job_id": row["job_id"],
        "step_index": row["step_index"],
        "name": row["name"],
        "status": row["status"],
        "input": _loads(row["input_json"], None),
        "output": _loads(row["output_json"], None),
        "attempt_count": row["attempt_count"],
        "tokens_used": row["tokens_used"],
        "cost_micro_usd": row["cost_micro_usd"],
        "progress": row["progress"],
        "progress_note": row["progress_note"],
        "worker_id": row["worker_id"],
        "error": row["error"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
    }


def _public_job(job: dict[str, Any], *, include_report: bool) -> dict[str, Any]:
    data = {
        "id": job["id"],
        "topic": job["topic"],
        "mode": job["mode"],
        "status": job["status"],
        "max_steps": job["max_steps"],
        "token_budget": job["token_budget"],
        "tokens_used": job["tokens_used"],
        "cost_budget_micro_usd": job["cost_budget_micro_usd"],
        "cost_micro_usd": job["cost_micro_usd"],
        "worker_id": job["worker_id"],
        "owner_pid": job["owner_pid"],
        "lease_expires_at": job["lease_expires_at"],
        "recovered": job["recovered"],
        "recovery_count": job["recovery_count"],
        "max_attempts": job["max_attempts"],
        "instructions": (job.get("config") or {}).get("instructions") or "",
        "halt_reason": job["halt_reason"],
        "error": job["error"],
        "created_at": job["created_at"],
        "updated_at": job["updated_at"],
        "started_at": job["started_at"],
        "finished_at": job["finished_at"],
    }
    if include_report:
        data["report"] = job["report"]
    return data


def _public_step(step: dict[str, Any], *, full: bool) -> dict[str, Any]:
    data = {
        "step_index": step["step_index"],
        "name": step["name"],
        "summary": STEP_SUMMARIES.get(int(step["step_index"]), ""),
        "status": step["status"],
        "attempt_count": step["attempt_count"],
        "tokens_used": step["tokens_used"],
        "cost_micro_usd": step["cost_micro_usd"],
        "progress": step["progress"],
        "progress_note": step["progress_note"],
        "worker_id": step["worker_id"],
        "error": step["error"],
        "started_at": step["started_at"],
        "finished_at": step["finished_at"],
    }
    if full:
        data["input"] = step["input"]
        data["output"] = step["output"]
    return data


def _public_worker(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "pid": row["pid"],
        "status": row["status"],
        "heartbeat_at": row["heartbeat_at"],
        "current_job_id": row["current_job_id"],
        "current_step": row["current_step"],
        "started_at": row["started_at"],
        "killed_at": row["killed_at"],
        "respawn_count": row["respawn_count"],
    }


def _public_event(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "job_id": row["job_id"],
        "worker_id": row["worker_id"],
        "kind": row["kind"],
        "message": row["message"],
        "created_at": row["created_at"],
    }


def _public_letter(row) -> dict[str, Any]:
    payload = _loads(row["payload_json"], {})
    return {
        "id": row["id"],
        "job_id": row["job_id"],
        "step_index": row["step_index"],
        "reason": row["reason"],
        "attempts": row["attempts"],
        "payload": payload,
        "created_at": row["created_at"],
    }
