from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.db import connection
from app.main import create_app
from app.errors import StepFailed
from app.settings import Settings
from app.ssrf import UnsafeURL, safe_get, validate_url


def _public(_host: str, _port: int) -> list[str]:
    return ["93.184.216.34"]


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "gopher://example.com/",
        "http://127.0.0.1/",
        "http://127.0.0.1:80/",
        "http://localhost/",
        "http://localhost.localdomain/",
        "http://169.254.169.254/latest/meta-data/",
        "http://169.254.169.254/",
        "http://10.1.2.3/",
        "http://192.168.1.20/admin",
        "http://172.16.4.4/",
        "http://[::1]/",
        "http://0.0.0.0/",
        "http://2130706433/",
        "http://0177.0.0.1/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://user:pass@example.com/",
        "http://example.com:22/",
        "http://example.com@127.0.0.1/",
        "javascript:alert(1)",
    ],
)
def test_ssrf_blocks_unsafe_urls(url):
    with pytest.raises(UnsafeURL):
        validate_url(url, resolve=_public)


def test_ssrf_blocks_public_name_that_resolves_private():
    with pytest.raises(UnsafeURL):
        validate_url("https://rebind.example/secret", resolve=lambda _host, _port: ["10.0.0.8"])


def test_ssrf_allows_public_http_and_https():
    assert validate_url("https://example.com/a", resolve=_public).startswith("https://example.com/")
    assert validate_url("http://93.184.216.34/a") == "http://93.184.216.34/a"


def test_safe_get_blocks_redirects_to_loopback(tmp_path):
    settings = Settings(database_path=tmp_path / "fetch.db", workers_enabled=False, max_fetch_bytes=1000)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "example.com"
        return httpx.Response(302, headers={"location": "http://127.0.0.1/secret"})

    with pytest.raises(UnsafeURL):
        safe_get(
            "https://example.com/start",
            settings,
            resolve=_public,
            transport=httpx.MockTransport(handler),
        )


def test_safe_get_reads_a_public_body_and_rejects_oversize(tmp_path):
    settings = Settings(database_path=tmp_path / "fetch.db", workers_enabled=False, max_fetch_bytes=64)

    def ok(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="hello research", headers={"content-type": "text/plain"})

    assert (
        safe_get("https://example.com/ok", settings, resolve=_public, transport=httpx.MockTransport(ok))
        == "hello research"
    )

    def huge(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="x" * 200, headers={"content-type": "text/plain"})

    with pytest.raises(StepFailed):
        safe_get("https://example.com/big", settings, resolve=_public, transport=httpx.MockTransport(huge))


def test_security_headers_and_health(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    policy = response.headers["content-security-policy"]
    assert "default-src 'self'" in policy
    assert "frame-ancestors 'none'" in policy
    assert response.headers["cache-control"] == "no-store"


def test_input_validation(client):
    assert client.post("/api/jobs", json={"topic": "ab"}).status_code == 422
    assert client.post("/api/jobs", json={"topic": "x" * 201}).status_code == 422
    assert client.post("/api/jobs", json={"topic": "valid topic", "max_steps": 0}).status_code == 422
    assert client.post("/api/jobs", json={"topic": "valid topic", "max_steps": 9}).status_code == 422
    assert client.post("/api/jobs", json={"topic": "valid topic", "token_budget": 10}).status_code == 422
    assert client.post("/api/jobs", json={"topic": "valid topic", "cost_budget_usd": 0}).status_code == 422
    assert client.post("/api/jobs", json={"topic": "valid topic", "agent": "nope"}).status_code == 422
    extra = client.post("/api/jobs", json={"topic": "valid topic", "api_key": "sk-nope"})
    assert extra.status_code == 422
    demo = client.post("/api/jobs", json={"topic": "valid topic", "mode": "demo"})
    assert demo.status_code == 422


def test_sql_injection_topic_is_stored_as_data(client):
    topic = "'; DROP TABLE jobs; --"
    response = client.post("/api/jobs", json={"topic": topic})
    assert response.status_code == 201
    assert response.json()["topic"] == topic
    settings = client.app.state.settings
    with connection(settings) as conn:
        tables = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        assert "jobs" in tables
        stored = conn.execute("SELECT topic FROM jobs").fetchone()["topic"]
    assert stored == topic


def test_script_topic_stays_json(client):
    topic = "<script>alert(1)</script> batteries"
    response = client.post("/api/jobs", json={"topic": topic})
    assert response.status_code == 201
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["topic"] == topic
    assert "<html" not in response.text.lower()


def test_rate_limit(tmp_path):
    settings = Settings(
        database_path=tmp_path / "rate.db",
        workers_enabled=False,
        rate_limit=2,
        rate_window_seconds=60,
        test_model=True,
        kafka_bootstrap="127.0.0.1:9092",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        body = {"topic": "Rate limit probe"}
        assert client.post("/api/jobs", json=body).status_code == 201
        assert client.post("/api/jobs", json=body).status_code == 201
        blocked = client.post("/api/jobs", json=body)
        assert blocked.status_code == 429


def test_oversized_body_is_rejected(client):
    raw = json.dumps({"topic": "a" * 20_000}).encode()
    response = client.post("/api/jobs", content=raw, headers={"content-type": "application/json"})
    assert response.status_code == 413


def test_api_key_is_not_persisted(client, monkeypatch):
    secret = "sk-test-secret-value"
    monkeypatch.setenv("OPENAI_API_KEY", secret)
    response = client.post("/api/jobs", json={"topic": "Live mode storage check", "mode": "live"})
    assert response.status_code == 201
    settings = client.app.state.settings
    with connection(settings) as conn:
        conn.execute("PRAGMA wal_checkpoint(FULL)")
        topics = " ".join(row["topic"] for row in conn.execute("SELECT topic FROM jobs"))
        messages = " ".join(row["message"] for row in conn.execute("SELECT message FROM events"))
        configs = " ".join(row["config_json"] for row in conn.execute("SELECT config_json FROM jobs"))
    assert secret not in topics
    assert secret not in messages
    assert secret not in configs
    blob = settings.database_path.read_bytes()
    wal = settings.database_path.with_name(settings.database_path.name + "-wal")
    if wal.exists():
        blob += wal.read_bytes()
    assert secret.encode() not in blob
    assert client.post("/api/workers/worker-1/kill").status_code == 503

