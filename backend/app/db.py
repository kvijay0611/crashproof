from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from typing import Iterator

from app.settings import Settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    topic TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('demo', 'live')),
    status TEXT NOT NULL CHECK (status IN ('pending', 'running', 'completed', 'halted', 'dead_letter')),
    max_steps INTEGER NOT NULL CHECK (max_steps BETWEEN 1 AND 4),
    token_budget INTEGER NOT NULL CHECK (token_budget > 0),
    cost_budget_micro_usd INTEGER NOT NULL CHECK (cost_budget_micro_usd > 0),
    tokens_used INTEGER NOT NULL DEFAULT 0,
    cost_micro_usd INTEGER NOT NULL DEFAULT 0,
    worker_id TEXT,
    owner_pid INTEGER,
    lease_expires_at REAL,
    recovered INTEGER NOT NULL DEFAULT 0,
    recovery_count INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL,
    config_json TEXT NOT NULL DEFAULT '{}',
    report_json TEXT,
    halt_reason TEXT,
    error TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL
);

CREATE TABLE IF NOT EXISTS steps (
    job_id TEXT NOT NULL,
    step_index INTEGER NOT NULL,
    name TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'running', 'completed', 'failed')),
    input_json TEXT,
    output_json TEXT,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    tokens_used INTEGER NOT NULL DEFAULT 0,
    cost_micro_usd INTEGER NOT NULL DEFAULT 0,
    progress INTEGER NOT NULL DEFAULT 0,
    progress_note TEXT,
    worker_id TEXT,
    error TEXT,
    started_at REAL,
    finished_at REAL,
    PRIMARY KEY (job_id, step_index),
    FOREIGN KEY (job_id) REFERENCES jobs(id)
);

CREATE TABLE IF NOT EXISTS workers (
    id TEXT PRIMARY KEY,
    pid INTEGER,
    status TEXT NOT NULL,
    heartbeat_at REAL,
    current_job_id TEXT,
    current_step INTEGER,
    started_at REAL,
    killed_at REAL,
    respawn_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT,
    worker_id TEXT,
    kind TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS dead_letters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL,
    step_index INTEGER,
    reason TEXT NOT NULL,
    attempts INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS task_bus (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT,
    worker_id TEXT,
    step_index INTEGER,
    kind TEXT NOT NULL,
    message TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_jobs_claim ON jobs (status, created_at);
CREATE INDEX IF NOT EXISTS idx_events_id ON events (id);
CREATE INDEX IF NOT EXISTS idx_dlq_id ON dead_letters (id);
CREATE INDEX IF NOT EXISTS idx_task_bus_id ON task_bus (id);
"""


@contextmanager
def connection(settings: Settings) -> Iterator[sqlite3.Connection]:
    settings.database_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(
        settings.database_path,
        timeout=8,
        isolation_level=None,
        check_same_thread=False,
    )
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=8000")
        yield conn
    finally:
        conn.close()


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[None]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def init_db(settings: Settings) -> None:
    with connection(settings) as conn:
        conn.executescript(SCHEMA)
        for index in range(1, settings.worker_count + 1):
            conn.execute(
                """
                INSERT OR IGNORE INTO workers (id, status, respawn_count)
                VALUES (?, 'starting', 0)
                """,
                (f"worker-{index}",),
            )
