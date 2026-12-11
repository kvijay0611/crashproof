from __future__ import annotations

from app.engine import claim_job, create_job, process_job
from app.errors import StepFailed
from app.protocol import StepContext, StepResult
from app.settings import Settings


def make_job(settings: Settings, **overrides) -> dict:
    params = {
        "topic": "How write-ahead logging survives a crash",
        "mode": "demo",
        "max_steps": 4,
        "token_budget": 20_000,
        "cost_budget_micro_usd": 1_000_000,
    }
    params.update(overrides)
    return create_job(settings, **params)


def result(step: int, **extra) -> StepResult:
    output = {"step": step, "marker": "kept"}
    output.update(extra)
    return StepResult(output=output, tokens=1000, cost_micro_usd=25_000)


class ScriptedAgent:
    def __init__(self, fn, estimate=(1000, 25_000)):
        self.fn = fn
        self._estimate = estimate
        self.calls: list[int] = []

    def estimate(self, step_index: int, ctx: StepContext):
        if callable(self._estimate):
            return self._estimate(step_index, ctx)
        return self._estimate

    def run(self, step_index: int, ctx: StepContext, progress):
        self.calls.append(step_index)
        progress(30, "scripted")
        produced = self.fn(step_index, ctx)
        if isinstance(produced, StepFailed):
            raise produced
        return produced


class CountingAgent:
    def __init__(self, inner):
        self.inner = inner
        self.calls: list[int] = []

    def estimate(self, step_index: int, ctx: StepContext):
        return self.inner.estimate(step_index, ctx)

    def run(self, step_index: int, ctx: StepContext, progress):
        self.calls.append(step_index)
        return self.inner.run(step_index, ctx, progress)


def drive(settings: Settings, agent, worker_id: str = "worker-1", pid: int = 4242):
    job = claim_job(settings, worker_id, pid)
    assert job is not None
    outcome = process_job(settings, job["id"], worker_id, pid, agent)
    return job["id"], outcome
