from __future__ import annotations

import argparse
import logging
import os
import re
import threading
import time

from confluent_kafka import TopicPartition

from app.db import init_db
from app.engine import claim_job, clear_assignment, get_job, heartbeat, list_steps, process_job
from app.kafka_bus import decode, ensure_topics, make_consumer, publish_result
from app.security import redact
from app.settings import Settings
from app.workflow import resolve_agent

log = logging.getLogger("crashproof.worker")


class _Redact(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact(record.msg, limit=None)
        return True


def run(worker_id: str) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger().addFilter(_Redact())
    settings = Settings.from_env()
    init_db(settings)
    pid = os.getpid()
    log.info("%s started pid %s", worker_id, pid)
    state: dict[str, str | None] = {"job_id": None}
    lock = threading.Lock()
    stop = threading.Event()

    def pulse() -> None:
        while not stop.is_set():
            with lock:
                job_id = state["job_id"]
            try:
                heartbeat(settings, worker_id, pid, job_id)
            except Exception:
                log.exception("heartbeat failed")
            stop.wait(max(0.2, settings.heartbeat_interval))

    threading.Thread(target=pulse, name=f"{worker_id}-heartbeat", daemon=True).start()

    consumer = None
    while consumer is None and not stop.is_set():
        try:
            ensure_topics(settings)
            consumer = make_consumer(settings, settings.kafka_worker_group, [settings.kafka_tasks_topic])
        except Exception:
            log.exception("waiting for Kafka")
            time.sleep(1)
    if consumer is None:
        return

    try:
        while not stop.is_set():
            message = consumer.poll(0.4)
            payload = decode(message)
            if payload is None:
                continue
            job_id = str(payload.get("job_id") or "")
            step_index = int(payload.get("step_index") or 0)
            if not job_id or step_index < 1:
                consumer.commit(message, asynchronous=False)
                continue
            handled = _handle_task(settings, worker_id, pid, job_id, step_index, state, lock)
            if handled:
                consumer.commit(message, asynchronous=False)
            else:
                consumer.seek(TopicPartition(message.topic(), message.partition(), message.offset()))
                time.sleep(0.2)
    finally:
        stop.set()
        consumer.close()


def _handle_task(
    settings: Settings,
    worker_id: str,
    pid: int,
    job_id: str,
    step_index: int,
    state: dict[str, str | None],
    lock: threading.Lock,
) -> bool:
    try:
        job = get_job(settings, job_id)
    except KeyError:
        return True
    if job["status"] in {"completed", "halted", "dead_letter"}:
        return True
    steps = list_steps(settings, job_id)
    current = next((step for step in steps if int(step["step_index"]) == step_index), None)
    if current is not None and current["status"] == "completed":
        publish_result(
            settings,
            job_id=job_id,
            step_index=step_index,
            status="completed",
            worker_id=worker_id,
            name=str(current["name"]),
        )
        return True
    claimed = claim_job(settings, worker_id, pid, only_id=job_id)
    if claimed is None:
        return False
    with lock:
        state["job_id"] = job_id
    try:
        agent = resolve_agent(claimed, settings)
        outcome = process_job(settings, job_id, worker_id, pid, agent, once=True)
        log.info("%s job %s step %s -> %s", worker_id, job_id, step_index, outcome)
        if outcome in {"advanced", "completed", "halted", "dead_letter"}:
            status = "completed" if outcome in {"advanced", "completed"} else outcome
            publish_result(
                settings,
                job_id=job_id,
                step_index=step_index,
                status=status,
                worker_id=worker_id,
            )
            return True
        return False
    except Exception:
        log.exception("job %s failed in %s", job_id, worker_id)
        return False
    finally:
        with lock:
            state["job_id"] = None
        try:
            clear_assignment(settings, worker_id, pid)
        except Exception:
            log.exception("could not clear assignment")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Crashproof worker loop")
    parser.add_argument("--id", required=True)
    args = parser.parse_args(argv)
    if not re.fullmatch(r"worker-\d+", args.id):
        raise SystemExit(2)
    run(args.id)


if __name__ == "__main__":
    main()
