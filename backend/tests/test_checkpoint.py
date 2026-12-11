from __future__ import annotations

from app.agent import DemoAgent
from app.engine import get_job, list_steps, replay_job
from app.errors import JobBusy
from app.protocol import StepResult
from tests.support import CountingAgent, ScriptedAgent, drive, make_job, result


def test_demo_run_checkpoints_every_step(settings):
    make_job(settings)
    agent = CountingAgent(DemoAgent(settings))
    job_id, outcome = drive(settings, agent)
    assert outcome == "completed"
    assert agent.calls == [1, 2, 3, 4]

    steps = list_steps(settings, job_id)
    assert [step["status"] for step in steps] == ["completed"] * 4
    assert [step["attempt_count"] for step in steps] == [1, 1, 1, 1]
    assert all(step["output"] for step in steps)
    assert steps[0]["output"]["simulated"] is True
    assert steps[0]["output"]["note"].startswith("Demo mode")

    job = get_job(settings, job_id)
    assert job["status"] == "completed"
    assert job["report"]["simulated"] is True
    assert job["report"]["citations"]
    assert job["tokens_used"] > 0
    assert job["cost_micro_usd"] > 0

    again = CountingAgent(DemoAgent(settings))
    replay_job(settings, job_id, 4, None)
    drive(settings, again, worker_id="worker-2", pid=5252)
    assert again.calls == [4]
    replayed = list_steps(settings, job_id)
    assert replayed[0]["output"] == steps[0]["output"]
    assert replayed[1]["output"] == steps[1]["output"]
    assert replayed[2]["output"] == steps[2]["output"]
    assert replayed[0]["attempt_count"] == 1
    assert replayed[3]["attempt_count"] == 1


def test_replay_keeps_earlier_steps_and_applies_the_note(settings):
    make_job(settings)
    drive(settings, DemoAgent(settings))
    job_id = make_job(settings, topic="Solid state batteries and grid storage")["id"]
    # The helper above queued a second job; run the one just created by claiming FIFO.
    # The first job is already completed, so the next claim is the new topic.
    drive(settings, DemoAgent(settings), worker_id="worker-2", pid=5252)
    saved = list_steps(settings, job_id)[0]["output"]

    replay_job(settings, job_id, 3, "Emphasize failure modes")
    pending = list_steps(settings, job_id)
    assert pending[0]["status"] == "completed"
    assert pending[0]["output"] == saved
    assert pending[1]["status"] == "completed"
    assert pending[2]["status"] == "pending"
    assert pending[3]["status"] == "pending"
    assert get_job(settings, job_id)["tokens_used"] < get_job(settings, job_id)["token_budget"]

    agent = CountingAgent(DemoAgent(settings))
    _, outcome = drive(settings, agent, worker_id="worker-1", pid=6262)
    assert outcome == "completed"
    assert agent.calls == [3, 4]
    report = get_job(settings, job_id)["report"]
    blob = str(report)
    assert "Emphasize failure modes" in blob
    assert list_steps(settings, job_id)[0]["output"] == saved


def test_replay_rejects_a_live_lease(settings):
    from app.engine import claim_job

    job = make_job(settings)
    assert claim_job(settings, "worker-1", 111)["id"] == job["id"]
    try:
        replay_job(settings, job["id"], 2, None)
    except JobBusy:
        return
    raise AssertionError("expected a live lease to block replay")


def test_scripted_checkpoint_output_is_stable(settings):
    make_job(settings, topic="Checkpoint marker")

    def fn(step, _ctx):
        return result(step, marker=f"step-{step}")

    job_id, outcome = drive(settings, ScriptedAgent(fn))
    assert outcome == "completed"
    outputs = [step["output"]["marker"] for step in list_steps(settings, job_id)]
    assert outputs == ["step-1", "step-2", "step-3", "step-4"]


def test_replay_endpoint_resets_only_the_tail(client):
    created = client.post(
        "/api/jobs",
        json={"topic": "Economics of small modular reactors", "mode": "demo"},
    )
    assert created.status_code == 201
    job_id = created.json()["id"]
    from app.agent import DemoAgent
    from tests.support import drive

    drive(client.app.state.settings, DemoAgent(client.app.state.settings))
    before = client.get(f"/api/jobs/{job_id}").json()
    response = client.post(
        f"/api/jobs/{job_id}/replay",
        json={"from_step": 3, "instructions": "Keep the citations"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["steps"][0]["status"] == "completed"
    assert body["steps"][0]["output"] == before["steps"][0]["output"]
    assert body["steps"][2]["status"] == "pending"
    assert body["steps"][2]["output"] is None
    assert body["instructions"] == "Keep the citations"
