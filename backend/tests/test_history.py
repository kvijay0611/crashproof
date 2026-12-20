from __future__ import annotations

from app.agents.research import ResearchGraphAgent
from app.engine import clear_history, get_job, list_steps
from tests.support import drive, make_job


def test_clear_history_removes_finished_jobs(settings):
    first = make_job(settings, topic="Keep this out of history")
    drive(settings, ResearchGraphAgent(settings))
    assert get_job(settings, first["id"])["status"] == "completed"
    assert list_steps(settings, first["id"])

    queued = make_job(settings, topic="Also clear pending")
    result = clear_history(settings)
    assert result["deleted"] == 2
    try:
        get_job(settings, first["id"])
        raise AssertionError("finished job should be gone")
    except KeyError:
        pass
    try:
        get_job(settings, queued["id"])
        raise AssertionError("pending job should be gone")
    except KeyError:
        pass


def test_clear_history_endpoint(client):
    created = client.post("/api/jobs", json={"topic": "Clear me from the dashboard"})
    assert created.status_code == 201
    drive(client.app.state.settings, ResearchGraphAgent(client.app.state.settings))
    response = client.post("/api/history/clear")
    assert response.status_code == 200
    assert response.json()["deleted"] >= 1
    assert client.get("/api/snapshot").json()["jobs"] == []
