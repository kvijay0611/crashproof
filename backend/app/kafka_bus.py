"""Kafka task/result bus.

Tasks and results move through Apache Kafka. SQLite stores checkpoints only.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from confluent_kafka import Consumer, KafkaException, Producer
from confluent_kafka.admin import AdminClient, NewTopic

from app.settings import Settings

log = logging.getLogger("crashproof.kafka")

TASK_QUEUED = "task.queued"
TASK_STARTED = "task.started"
TASK_COMPLETED = "task.completed"
TASK_FAILED = "task.failed"
RUN_ADVANCED = "run.advanced"


def _producer(settings: Settings) -> Producer:
    return Producer(
        {
            "bootstrap.servers": settings.kafka_bootstrap,
            "acks": "all",
            "enable.idempotence": True,
            "message.timeout.ms": 10000,
        }
    )


def ensure_topics(settings: Settings) -> None:
    admin = AdminClient({"bootstrap.servers": settings.kafka_bootstrap})
    metadata = admin.list_topics(timeout=8)
    needed = []
    for name in (settings.kafka_tasks_topic, settings.kafka_results_topic):
        if name not in metadata.topics:
            needed.append(NewTopic(name, num_partitions=2, replication_factor=1))
    if not needed:
        return
    futures = admin.create_topics(needed, request_timeout=10)
    for topic, future in futures.items():
        try:
            future.result()
        except Exception as exc:
            if "already exists" not in str(exc).lower():
                raise KafkaException(str(exc)) from exc
            log.info("topic %s already exists", topic)


def kafka_ready(settings: Settings) -> bool:
    try:
        admin = AdminClient({"bootstrap.servers": settings.kafka_bootstrap})
        admin.list_topics(timeout=3)
        return True
    except Exception:
        return False


def publish(settings: Settings, topic: str, key: str, payload: dict[str, Any]) -> None:
    producer = _producer(settings)
    errors: list[str] = []

    def _acked(err, _msg) -> None:
        if err is not None:
            errors.append(str(err))

    producer.produce(
        topic,
        key=key.encode("utf-8"),
        value=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        on_delivery=_acked,
    )
    producer.flush(10)
    if errors:
        raise RuntimeError(errors[0])


def publish_task(settings: Settings, job_id: str, step_index: int, name: str) -> None:
    publish(
        settings,
        settings.kafka_tasks_topic,
        job_id,
        {
            "kind": TASK_QUEUED,
            "job_id": job_id,
            "step_index": step_index,
            "name": name,
        },
    )


def publish_result(
    settings: Settings,
    *,
    job_id: str,
    step_index: int,
    status: str,
    worker_id: str | None = None,
    name: str | None = None,
) -> None:
    publish(
        settings,
        settings.kafka_results_topic,
        job_id,
        {
            "kind": TASK_COMPLETED if status == "completed" else status,
            "job_id": job_id,
            "step_index": step_index,
            "status": status,
            "worker_id": worker_id,
            "name": name,
        },
    )


def make_consumer(settings: Settings, group: str, topics: list[str]) -> Consumer:
    consumer = Consumer(
        {
            "bootstrap.servers": settings.kafka_bootstrap,
            "group.id": group,
            "enable.auto.commit": False,
            "auto.offset.reset": "earliest",
            "session.timeout.ms": 10000,
            "max.poll.interval.ms": 300000,
        }
    )
    consumer.subscribe(topics)
    return consumer


def decode(message) -> dict[str, Any] | None:
    if message is None or message.error():
        return None
    raw = message.value()
    if not raw:
        return None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None
