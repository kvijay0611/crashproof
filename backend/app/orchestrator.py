"""Consume Kafka results and publish the next LangGraph node task."""

from __future__ import annotations

import logging
import threading
import time

from app.engine import get_job, list_steps
from app.kafka_bus import decode, ensure_topics, make_consumer, publish_task
from app.settings import Settings
from app.steps import STEP_NAMES

log = logging.getLogger("crashproof.orchestrator")


class Orchestrator:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="orchestrator", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3)

    def _run(self) -> None:
        consumer = None
        while not self._stop.is_set():
            try:
                ensure_topics(self.settings)
                consumer = make_consumer(
                    self.settings,
                    self.settings.kafka_orchestrator_group,
                    [self.settings.kafka_results_topic],
                )
                break
            except Exception:
                log.exception("orchestrator waiting for Kafka")
                time.sleep(1)
        if consumer is None:
            return
        try:
            while not self._stop.is_set():
                message = consumer.poll(0.4)
                payload = decode(message)
                if payload is None:
                    continue
                try:
                    self._advance(payload)
                    consumer.commit(message, asynchronous=False)
                except Exception:
                    log.exception("orchestrator failed to advance %s", payload.get("job_id"))
        finally:
            consumer.close()

    def _advance(self, payload: dict) -> None:
        job_id = str(payload.get("job_id") or "")
        if not job_id:
            return
        if str(payload.get("status") or "") != "completed":
            return
        try:
            job = get_job(self.settings, job_id)
        except KeyError:
            return
        if job["status"] not in {"pending", "running"}:
            return
        steps = list_steps(self.settings, job_id)
        nxt = next((step for step in steps if step["status"] != "completed"), None)
        if nxt is None:
            return
        if int(nxt["step_index"]) > int(job["max_steps"]):
            return
        name = str(nxt["name"] or STEP_NAMES.get(int(nxt["step_index"]), "step"))
        publish_task(self.settings, job_id, int(nxt["step_index"]), name)
        log.info("advanced %s to step %s", job_id, nxt["step_index"])
