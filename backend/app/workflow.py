"""Register a custom agent as plain step functions.

The built-in web research agent is unchanged. A workflow registered here runs
through the same checkpoint, lease, retry, budget, and replay engine.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from app.engine import claim_job, create_job, get_job, process_job
from app.errors import StepFailed
from app.protocol import ProgressFn, StepContext, StepResult
from app.settings import Settings

StepFunction = Callable[[StepContext], dict]
REGISTRY: dict[str, Workflow] = {}


class Workflow:
    """A named list of step functions, in registration order."""

    def __init__(self, name: str) -> None:
        cleaned = name.strip()
        if not cleaned:
            raise ValueError("Workflow name is required")
        self.name = cleaned
        self._steps: list[tuple[str, StepFunction]] = []
        REGISTRY[self.name] = self

    def step(self, fn: StepFunction | None = None) -> Callable:
        """Register the next step. Use as `@workflow.step` above a function."""

        def decorate(func: StepFunction) -> StepFunction:
            if len(self._steps) >= 4:
                raise ValueError("A workflow can register at most 4 steps")
            self._steps.append((func.__name__, func))
            return func

        if fn is not None:
            return decorate(fn)
        return decorate

    def agent(self) -> FunctionAgent:
        return FunctionAgent(self)

    def run(self, topic: str, *, settings: Settings | None = None) -> dict[str, Any]:
        """Create a job for this workflow and run it to a checkpointed finish."""
        if not self._steps:
            raise ValueError("Register at least one step before running the workflow")
        settings = settings or Settings.from_env()
        job = create_job(
            settings,
            topic=topic,
            mode="demo",
            max_steps=len(self._steps),
            token_budget=20_000,
            cost_budget_micro_usd=1_000_000,
            steps=[(index, name) for index, (name, _fn) in enumerate(self._steps, start=1)],
            config={"workflow": self.name},
        )
        claimed = claim_job(settings, "workflow", os.getpid(), only_id=job["id"])
        if claimed is None:
            raise RuntimeError("Could not claim the workflow job")
        process_job(settings, job["id"], "workflow", os.getpid(), self.agent())
        return get_job(settings, job["id"])


class FunctionAgent:
    def __init__(self, flow: Workflow) -> None:
        self.flow = flow

    def estimate(self, step_index: int, ctx: StepContext) -> tuple[int, int]:
        return (1, 1)

    def run(self, step_index: int, ctx: StepContext, progress: ProgressFn) -> StepResult:
        name, fn = self.flow._steps[step_index - 1]
        progress(50, name)
        output = fn(ctx)
        if not isinstance(output, dict):
            raise StepFailed(f"{name} must return a dict", transient=False)
        progress(100, name)
        return StepResult(output=output, tokens=1, cost_micro_usd=1)


class MissingWorkflow:
    """Fail a job whose workflow function is not imported in this process."""

    def __init__(self, name: str) -> None:
        self.name = name

    def estimate(self, step_index: int, ctx: StepContext) -> tuple[int, int]:
        return (1, 1)

    def run(self, step_index: int, ctx: StepContext, progress: ProgressFn) -> StepResult:
        raise StepFailed(f"Workflow {self.name} is not registered in this process", transient=False)


def resolve_agent(job: dict[str, Any], settings: Settings):
    """Resolve research, LangGraph meeting-notes, or a registered workflow agent."""
    config = job.get("config") or {}
    agent_name = config.get("agent") or config.get("workflow")
    if not agent_name or agent_name == "research":
        from app.agent import make_agent

        return make_agent(str(job["mode"]), settings)
    if agent_name == "meeting_notes":
        from app.agents.meeting_notes import MeetingNotesAgent

        return MeetingNotesAgent(settings, mode=str(job["mode"]))
    flow = REGISTRY.get(str(agent_name))
    if flow is None:
        return MissingWorkflow(str(agent_name))
    return flow.agent()
