from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import threading
import time
from collections import defaultdict
from pathlib import Path

from app import clock
from app.db import connection, init_db, transaction
from app.engine import expire_running_leases
from app.errors import WorkerUnavailable
from app.settings import Settings

log = logging.getLogger("crashproof.supervisor")

BACKEND_ROOT = Path(__file__).resolve().parents[1]


class Supervisor:
    """Keeps a fixed pool of worker processes alive and can SIGKILL one on purpose."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.procs: dict[str, subprocess.Popen] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._deaths: dict[str, list[float]] = defaultdict(list)

    def start(self) -> None:
        init_db(self.settings)
        for index in range(1, self.settings.worker_count + 1):
            self.spawn(f"worker-{index}", reason="startup")
        self._thread = threading.Thread(target=self._watch, name="supervisor", daemon=True)
        self._thread.start()

    def spawn(self, worker_id: str, reason: str) -> None:
        if self._stop.is_set() and reason != "startup":
            return
        env = os.environ.copy()
        env["DATABASE_PATH"] = str(self.settings.database_path.resolve())
        env["LEASE_SECONDS"] = str(self.settings.lease_seconds)
        env["HEARTBEAT_INTERVAL"] = str(self.settings.heartbeat_interval)
        env["DEMO_BEAT_SECONDS"] = str(self.settings.demo_beat_seconds)
        env["BACKOFF_BASE_SECONDS"] = str(self.settings.backoff_base_seconds)
        env["BACKOFF_MAX_SECONDS"] = str(self.settings.backoff_max_seconds)
        env["MAX_ATTEMPTS"] = str(self.settings.max_attempts)
        env["OPENAI_MODEL"] = self.settings.openai_model
        env["MAX_FETCH_BYTES"] = str(self.settings.max_fetch_bytes)
        env["FETCH_TIMEOUT_SECONDS"] = str(self.settings.fetch_timeout_seconds)
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONPATH"] = str(BACKEND_ROOT)
        env["KAFKA_BOOTSTRAP_SERVERS"] = self.settings.kafka_bootstrap
        env["KAFKA_TASKS_TOPIC"] = self.settings.kafka_tasks_topic
        env["KAFKA_RESULTS_TOPIC"] = self.settings.kafka_results_topic
        env["KAFKA_WORKER_GROUP"] = self.settings.kafka_worker_group
        env["KAFKA_ORCHESTRATOR_GROUP"] = self.settings.kafka_orchestrator_group
        if self.settings.test_model:
            env["CRASHPROOF_TEST_MODEL"] = "1"
        env.pop("CRASHPROOF_DISABLE_WORKERS", None)
        proc = subprocess.Popen(
            [sys.executable, "-m", "app.worker", "--id", worker_id],
            cwd=str(BACKEND_ROOT),
            env=env,
            start_new_session=True,
        )
        now = clock.now()
        with connection(self.settings) as conn:
            with transaction(conn):
                row = conn.execute(
                    "SELECT respawn_count FROM workers WHERE id = ?",
                    (worker_id,),
                ).fetchone()
                count = int(row["respawn_count"]) if row else 0
                if reason != "startup":
                    count += 1
                conn.execute(
                    """
                    UPDATE workers
                    SET pid = ?, status = 'alive', started_at = ?, killed_at = NULL,
                        respawn_count = ?, heartbeat_at = ?
                    WHERE id = ?
                    """,
                    (proc.pid, now, count, now, worker_id),
                )
                kind = "worker.spawned" if reason == "startup" else "worker.respawned"
                conn.execute(
                    """
                    INSERT INTO events (job_id, worker_id, kind, message, created_at)
                    VALUES (NULL, ?, ?, ?, ?)
                    """,
                    (worker_id, kind, f"{worker_id} {reason} · pid {proc.pid}", now),
                )
        with self._lock:
            self.procs[worker_id] = proc
        log.info("spawned %s pid %s (%s)", worker_id, proc.pid, reason)

    def kill(self, worker_id: str) -> dict:
        allowed = {f"worker-{index}" for index in range(1, self.settings.worker_count + 1)}
        if worker_id not in allowed:
            raise KeyError(worker_id)
        with self._lock:
            proc = self.procs.get(worker_id)
        pid: int | None = None
        if proc is not None and proc.poll() is None:
            pid = proc.pid
        if pid is None:
            with connection(self.settings) as conn:
                row = conn.execute("SELECT pid FROM workers WHERE id = ?", (worker_id,)).fetchone()
            if row and row["pid"]:
                pid = int(row["pid"])
        if pid is None or not _is_worker_process(pid):
            raise WorkerUnavailable(f"{worker_id} is not running")
        if pid == os.getpid():
            raise WorkerUnavailable("Refusing to signal the API process")
        os.kill(pid, signal.SIGKILL)
        now = clock.now()
        with connection(self.settings) as conn:
            with transaction(conn):
                conn.execute(
                    """
                    UPDATE workers
                    SET status = 'killed', killed_at = ?, pid = NULL,
                        current_job_id = NULL, current_step = NULL
                    WHERE id = ?
                    """,
                    (now, worker_id),
                )
                # Drop the lease immediately so a live backup can reclaim without waiting.
                conn.execute(
                    """
                    UPDATE jobs
                    SET lease_expires_at = ?
                    WHERE worker_id = ? AND status = 'running'
                    """,
                    (now - 1, worker_id),
                )
                conn.execute(
                    """
                    INSERT INTO events (job_id, worker_id, kind, message, created_at)
                    VALUES (NULL, ?, 'worker.killed', ?, ?)
                    """,
                    (
                        worker_id,
                        f"SIGKILL sent to {worker_id} (pid {pid}). Waiting for Spawn, or a live backup worker.",
                        now,
                    ),
                )
        log.warning("killed %s pid %s", worker_id, pid)
        return {
            "worker_id": worker_id,
            "pid": pid,
            "signal": "SIGKILL",
            "lease_seconds": 0,
        }

    def spawn_now(self, worker_id: str) -> dict:
        """Start a worker that was killed or exited. Used from the dashboard Spawn button."""
        allowed = {f"worker-{index}" for index in range(1, self.settings.worker_count + 1)}
        if worker_id not in allowed:
            raise KeyError(worker_id)
        with self._lock:
            proc = self.procs.get(worker_id)
            if proc is not None and proc.poll() is None:
                raise WorkerUnavailable(f"{worker_id} is already running")
        self.spawn(worker_id, reason="manual")
        with self._lock:
            started = self.procs.get(worker_id)
        return {
            "worker_id": worker_id,
            "pid": started.pid if started is not None else None,
            "reason": "manual",
        }

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        with self._lock:
            procs = list(self.procs.values())
        for proc in procs:
            if proc.poll() is None and proc.pid != os.getpid():
                proc.kill()
        for proc in procs:
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        try:
            expire_running_leases(self.settings)
        except Exception:
            log.exception("could not expire leases during shutdown")

    def _watch(self) -> None:
        while not self._stop.is_set():
            self._stop.wait(0.4)
            if self._stop.is_set():
                return
            with self._lock:
                items = list(self.procs.items())
            for worker_id, proc in items:
                if proc.poll() is None or self._stop.is_set():
                    continue
                code = proc.returncode
                # Drop the dead handle once so we do not spam exit events every tick.
                with self._lock:
                    current = self.procs.get(worker_id)
                    if current is proc:
                        self.procs.pop(worker_id, None)
                self._note_exit(worker_id, code)
                if self._stop.is_set():
                    return
                # Intentional Kill Worker waits for a manual Spawn click.
                with connection(self.settings) as conn:
                    row = conn.execute(
                        "SELECT status FROM workers WHERE id = ?",
                        (worker_id,),
                    ).fetchone()
                if row is not None and row["status"] == "killed":
                    continue
                self._pace_respawn(worker_id)
                if self._stop.is_set():
                    return
                self.spawn(worker_id, reason="respawn")

    def _note_exit(self, worker_id: str, code: int | None) -> None:
        now = clock.now()
        with connection(self.settings) as conn:
            conn.execute(
                """
                INSERT INTO events (job_id, worker_id, kind, message, created_at)
                VALUES (NULL, ?, 'worker.exited', ?, ?)
                """,
                (worker_id, f"{worker_id} exited ({code})", now),
            )

    def _pace_respawn(self, worker_id: str) -> None:
        now = time.time()
        recent = [stamp for stamp in self._deaths[worker_id] if now - stamp < 10]
        recent.append(now)
        self._deaths[worker_id] = recent
        if len(recent) >= 4:
            time.sleep(1)


def _is_worker_process(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return False
    command = raw.replace(b"\x00", b" ").decode(errors="replace")
    return "app.worker" in command
