from __future__ import annotations

import threading
import time

from fastapi.testclient import TestClient

from app.db import connection
from app.engine import claim_job, get_job, heartbeat, list_events, list_steps
from app.errors import CrashInterrupt
from app.main import create_app
from app.protocol import StepResult
from app.settings import Settings
from tests.support import ScriptedAgent, drive, make_job, result


def _expire(settings, job_id: str) -> None:
    with connection(settings) as conn:
        conn.execute("UPDATE jobs SET lease_expires_at = ? WHERE id = ?", (0, job_id))


def test_crash_skips_checkpointed_steps(settings):
    make_job(settings, topic="Failover without repeating step one")

    def crash_on_two(step, _ctx):
        if step == 2:
            raise CrashInterrupt()
        return result(step)

    first = ScriptedAgent(crash_on_two)
    job_id, outcome = drive(settings, first, worker_id="worker-1", pid=111)
    assert outcome == "crashed"
    assert first.calls == [1, 2]
    checkpoint = list_steps(settings, job_id)[0]
    assert checkpoint["status"] == "completed"
    assert checkpoint["attempt_count"] == 1
    assert checkpoint["output"]["marker"] == "kept"

    _expire(settings, job_id)
    second = ScriptedAgent(lambda step, _ctx: result(step, marker="resumed"))
    resumed, outcome = drive(settings, second, worker_id="worker-2", pid=222)
    assert resumed == job_id
    assert outcome == "completed"
    assert second.calls == [2, 3, 4]

    steps = list_steps(settings, job_id)
    assert steps[0]["attempt_count"] == 1
    assert steps[0]["output"]["marker"] == "kept"
    assert steps[1]["attempt_count"] == 2
    assert steps[1]["status"] == "completed"
    job = get_job(settings, job_id)
    assert job["status"] == "completed"
    assert job["recovered"] is True
    assert job["recovery_count"] == 1
    kinds = [event["kind"] for event in list_events(settings, 50)]
    assert "job.recovered" in kinds


def test_foreign_pid_cannot_extend_the_lease(settings, monkeypatch):
    current = {"t": 1_000_000.0}
    monkeypatch.setattr("app.clock.now", lambda: current["t"])
    job = make_job(settings, topic="Lease ownership")
    assert claim_job(settings, "worker-1", 111)["id"] == job["id"]
    lease = get_job(settings, job["id"])["lease_expires_at"]
    current["t"] = 1_000_010.0
    heartbeat(settings, "worker-1", 222, job["id"])
    assert get_job(settings, job["id"])["lease_expires_at"] == lease
    heartbeat(settings, "worker-1", 111, job["id"])
    assert get_job(settings, job["id"])["lease_expires_at"] == current["t"] + settings.lease_seconds


def test_claim_is_atomic(settings):
    make_job(settings, topic="Only one worker may own this")
    barrier = threading.Barrier(2)
    found: list[str | None] = []

    def worker(worker_id: str, pid: int) -> None:
        barrier.wait()
        job = claim_job(settings, worker_id, pid)
        found.append(job["id"] if job else None)

    threads = [
        threading.Thread(target=worker, args=("worker-1", 11)),
        threading.Thread(target=worker, args=("worker-2", 22)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    winners = [item for item in found if item]
    assert len(winners) == 1
    assert found.count(None) == 1


def test_process_failover_does_not_rerun_saved_steps(tmp_path):
    settings = Settings(
        database_path=tmp_path / "failover.db",
        workers_enabled=True,
        demo_beat_seconds=0.8,
        lease_seconds=2.5,
        heartbeat_interval=0.4,
        backoff_base_seconds=0.05,
        backoff_max_seconds=0.2,
        rate_limit=100,
        max_attempts=3,
        test_model=True,
        kafka_bootstrap="127.0.0.1:9092",
        kafka_tasks_topic="crashproof.tasks.failover",
        kafka_results_topic="crashproof.results.failover",
        kafka_worker_group="crashproof-workers-failover",
        kafka_orchestrator_group="crashproof-orchestrator-failover",
    )
    app = create_app(settings)
    try:
        with TestClient(app) as client:
            deadline = time.time() + 8
            ready = None
            while time.time() < deadline:
                ready = client.get("/api/snapshot").json()
                if ready["workers"] and all(worker.get("pid") for worker in ready["workers"]):
                    break
                time.sleep(0.1)
            else:
                raise AssertionError(f"workers did not start: {ready}")

            created = client.post(
                "/api/jobs",
                json={
                    "topic": "How write-ahead logging survives a crash",
                    "max_steps": 4,
                    "token_budget": 20000,
                    "cost_budget_usd": 1,
                },
            )
            assert created.status_code == 201, created.text
            job_id = created.json()["id"]

            victim = None
            saved: dict[int, dict] = {}
            observe_until = time.time() + 20
            last = None
            while time.time() < observe_until:
                last = client.get(f"/api/jobs/{job_id}").json()
                completed = [step for step in last["steps"] if step["status"] == "completed"]
                running = [
                    step
                    for step in last["steps"]
                    if step["status"] == "running" and 0 < step["progress"] <= 30 and step["step_index"] >= 2
                ]
                if completed and running:
                    victim = running[0]
                    saved = {step["step_index"]: step for step in completed}
                    break
                if last["status"] in {"completed", "halted", "dead_letter"}:
                    break
                time.sleep(0.05)
            assert victim is not None, f"did not catch a mid-step window: {last}"

            owner = last["worker_id"]
            killed = client.post(f"/api/workers/{owner}/kill")
            assert killed.status_code == 200, killed.text
            assert killed.json()["signal"] == "SIGKILL"

            final = None
            finish_until = time.time() + 40
            while time.time() < finish_until:
                final = client.get(f"/api/jobs/{job_id}").json()
                if final["status"] in {"completed", "halted", "dead_letter"}:
                    break
                time.sleep(0.1)
            assert final is not None
            assert final["status"] == "completed", final
            assert final["recovered"] is True
            by_index = {step["step_index"]: step for step in final["steps"]}
            for index, previous in saved.items():
                current = by_index[index]
                assert current["status"] == "completed"
                assert current["attempt_count"] == previous["attempt_count"]
                assert current["output"] == previous["output"]
            rerun = by_index[victim["step_index"]]
            assert rerun["attempt_count"] >= 2
            kinds = [event["kind"] for event in client.get("/api/events").json()["events"]]
            assert "job.recovered" in kinds
            assert "worker.killed" in kinds
    finally:
        supervisor = getattr(app.state, "supervisor", None)
        if supervisor is not None:
            supervisor.stop()
