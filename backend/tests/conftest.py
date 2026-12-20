from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.db import init_db
from app.kafka_bus import ensure_topics
from app.main import create_app
from app.settings import Settings


@pytest.fixture(autouse=True)
def _no_live_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)


@pytest.fixture()
def settings(tmp_path) -> Settings:
    suffix = uuid.uuid4().hex[:8]
    cfg = Settings(
        database_path=tmp_path / "crashproof.db",
        workers_enabled=False,
        demo_beat_seconds=0,
        backoff_base_seconds=0,
        backoff_max_seconds=0,
        lease_seconds=30,
        heartbeat_interval=5,
        rate_limit=40,
        max_attempts=3,
        test_model=True,
        kafka_bootstrap="127.0.0.1:9092",
        kafka_tasks_topic=f"crashproof.tasks.{suffix}",
        kafka_results_topic=f"crashproof.results.{suffix}",
        kafka_worker_group=f"crashproof-workers-{suffix}",
        kafka_orchestrator_group=f"crashproof-orchestrator-{suffix}",
    )
    init_db(cfg)
    ensure_topics(cfg)
    return cfg


@pytest.fixture()
def client(settings: Settings):
    app = create_app(settings)
    with TestClient(app) as test_client:
        yield test_client
