from __future__ import annotations

from app.engine import list_dead_letters, list_events, list_steps, get_job
from app.errors import StepFailed
from tests.support import ScriptedAgent, drive, make_job


def test_retries_then_dead_letter(settings):
    make_job(settings, topic="Upstream keeps failing")

    def explode(_step, _ctx):
        raise StepFailed("upstream timeout")

    agent = ScriptedAgent(explode)
    job_id, outcome = drive(settings, agent)
    assert outcome == "dead_letter"
    assert agent.calls == [1, 1, 1]
    job = get_job(settings, job_id)
    assert job["status"] == "dead_letter"
    steps = list_steps(settings, job_id)
    assert steps[0]["status"] == "failed"
    assert steps[0]["attempt_count"] == 3
    assert steps[1]["attempt_count"] == 0
    letters = list_dead_letters(settings)
    assert len(letters) == 1
    assert letters[0]["job_id"] == job_id
    assert letters[0]["attempts"] == 3
    assert "upstream timeout" in letters[0]["reason"]
    kinds = [event["kind"] for event in list_events(settings, 20)]
    assert kinds.count("step.retry") == 2
    assert "job.dead_letter" in kinds


def test_permanent_failure_is_dead_lettered_immediately(settings):
    make_job(settings, topic="Permanent configuration error")

    def explode(_step, _ctx):
        raise StepFailed("refusing this input", transient=False)

    agent = ScriptedAgent(explode)
    job_id, outcome = drive(settings, agent)
    assert outcome == "dead_letter"
    assert agent.calls == [1]
    assert get_job(settings, job_id)["status"] == "dead_letter"
    assert list_dead_letters(settings)[0]["attempts"] == 1
