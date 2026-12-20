from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return float(raw)


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return int(raw)


@dataclass(frozen=True)
class Settings:
    """Runtime configuration.

    The OpenAI key is never copied onto this object. Callers read it from the
    environment at the moment of a live model request and do not persist it.
    """

    database_path: Path
    lease_seconds: float = 6.0
    heartbeat_interval: float = 2.0
    demo_beat_seconds: float = 0.8
    backoff_base_seconds: float = 0.4
    backoff_max_seconds: float = 8.0
    worker_count: int = 2
    workers_enabled: bool = True
    max_attempts: int = 3
    rate_limit: int = 30
    rate_window_seconds: float = 60.0
    cors_origins: tuple[str, ...] = ()
    openai_model: str = "gpt-4o-mini"
    host: str = "0.0.0.0"
    port: int = 8000
    max_fetch_bytes: int = 500_000
    fetch_timeout_seconds: float = 8.0
    kafka_bootstrap: str = "127.0.0.1:9092"
    kafka_tasks_topic: str = "crashproof.tasks"
    kafka_results_topic: str = "crashproof.results"
    kafka_worker_group: str = "crashproof-workers"
    kafka_orchestrator_group: str = "crashproof-orchestrator"
    test_model: bool = False

    @property
    def live_available(self) -> bool:
        return self.test_model or bool(os.environ.get("OPENAI_API_KEY", "").strip())

    @staticmethod
    def from_env() -> Settings:
        backend_dir = Path(__file__).resolve().parents[1]
        default_db = backend_dir / "data" / "crashproof.db"
        origins = tuple(
            item.strip()
            for item in os.environ.get("CORS_ORIGINS", "").split(",")
            if item.strip()
        )
        return Settings(
            database_path=Path(os.environ.get("DATABASE_PATH", str(default_db))),
            lease_seconds=_float("LEASE_SECONDS", 6.0),
            heartbeat_interval=_float("HEARTBEAT_INTERVAL", 2.0),
            demo_beat_seconds=_float("DEMO_BEAT_SECONDS", 0.8),
            backoff_base_seconds=_float("BACKOFF_BASE_SECONDS", 0.4),
            backoff_max_seconds=_float("BACKOFF_MAX_SECONDS", 8.0),
            worker_count=max(1, min(4, _int("WORKER_COUNT", 2))),
            workers_enabled=not _flag("CRASHPROOF_DISABLE_WORKERS"),
            max_attempts=max(1, _int("MAX_ATTEMPTS", 3)),
            rate_limit=max(1, _int("RATE_LIMIT", 30)),
            rate_window_seconds=_float("RATE_WINDOW_SECONDS", 60.0),
            cors_origins=origins,
            openai_model=os.environ.get("OPENAI_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini",
            host=os.environ.get("HOST", "0.0.0.0"),
            port=_int("PORT", 8000),
            max_fetch_bytes=max(1024, _int("MAX_FETCH_BYTES", 500_000)),
            fetch_timeout_seconds=_float("FETCH_TIMEOUT_SECONDS", 8.0),
            kafka_bootstrap=os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "127.0.0.1:9092").strip()
            or "127.0.0.1:9092",
            kafka_tasks_topic=os.environ.get("KAFKA_TASKS_TOPIC", "crashproof.tasks").strip()
            or "crashproof.tasks",
            kafka_results_topic=os.environ.get("KAFKA_RESULTS_TOPIC", "crashproof.results").strip()
            or "crashproof.results",
            kafka_worker_group=os.environ.get("KAFKA_WORKER_GROUP", "crashproof-workers").strip()
            or "crashproof-workers",
            kafka_orchestrator_group=os.environ.get(
                "KAFKA_ORCHESTRATOR_GROUP", "crashproof-orchestrator"
            ).strip()
            or "crashproof-orchestrator",
            test_model=_flag("CRASHPROOF_TEST_MODEL"),
        )
