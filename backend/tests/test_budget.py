from __future__ import annotations

from app.engine import backoff_delay, get_job, list_steps
from app.settings import Settings
from tests.support import ScriptedAgent, drive, make_job, result


def _agent():
    return ScriptedAgent(lambda step, _ctx: result(step))


def test_token_budget_halts_before_the_next_step(settings):
    make_job(settings, topic="Tight token budget", token_budget=2500)
    agent = _agent()
    job_id, outcome = drive(settings, agent)
    assert outcome == "halted"
    assert agent.calls == [1, 2]
    job = get_job(settings, job_id)
    assert job["status"] == "halted"
    assert job["halt_reason"] == "token_budget"
    assert job["report"]["halted"] is True
    steps = list_steps(settings, job_id)
    assert steps[2]["status"] == "pending"
    assert steps[2]["attempt_count"] == 0
    assert steps[0]["status"] == "completed"


def test_cost_budget_halts_before_the_next_step(settings):
    make_job(settings, topic="Tight cost budget", token_budget=100_000, cost_budget_micro_usd=60_000)
    agent = _agent()
    job_id, outcome = drive(settings, agent)
    assert outcome == "halted"
    assert agent.calls == [1, 2]
    job = get_job(settings, job_id)
    assert job["halt_reason"] == "cost_budget"
    assert job["cost_micro_usd"] == 50_000
    assert list_steps(settings, job_id)[2]["attempt_count"] == 0


def test_step_cap_leaves_later_steps_pending(settings):
    make_job(settings, topic="Only two steps", max_steps=2)
    agent = _agent()
    job_id, outcome = drive(settings, agent)
    assert outcome == "halted"
    assert agent.calls == [1, 2]
    job = get_job(settings, job_id)
    assert job["halt_reason"] == "step_cap"
    steps = list_steps(settings, job_id)
    assert [step["status"] for step in steps] == ["completed", "completed", "pending", "pending"]


def test_backoff_schedule(tmp_path):
    settings = Settings(
        database_path=tmp_path / "backoff.db",
        backoff_base_seconds=0.4,
        backoff_max_seconds=8,
        workers_enabled=False,
    )
    assert backoff_delay(1, settings) == 0.4
    assert backoff_delay(2, settings) == 0.8
    assert backoff_delay(3, settings) == 1.6
    assert backoff_delay(8, settings) == 8
