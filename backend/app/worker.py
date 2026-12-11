from __future__ import annotations

import argparse
import logging
import os
import re
import threading

from app.agent import make_agent
from app.db import init_db
from app.engine import claim_job, clear_assignment, heartbeat, process_job
from app.security import redact
from app.settings import Settings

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
    while not stop.is_set():
        try:
            job = claim_job(settings, worker_id, pid)
        except Exception:
            log.exception("claim failed")
            stop.wait(0.5)
            continue
        if job is None:
            stop.wait(0.2)
            continue
        with lock:
            state["job_id"] = job["id"]
        try:
            agent = make_agent(str(job["mode"]), settings)
            outcome = process_job(settings, job["id"], worker_id, pid, agent)
            log.info("%s job %s -> %s", worker_id, job["id"], outcome)
        except Exception:
            log.exception("job %s failed in %s", job["id"], worker_id)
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
