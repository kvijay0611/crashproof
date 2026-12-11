from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Protocol


@dataclass
class StepContext:
    job_id: str
    topic: str
    mode: str
    step_index: int
    max_steps: int
    instructions: str
    prior: dict[int, dict] = field(default_factory=dict)


@dataclass
class StepResult:
    output: dict
    tokens: int
    cost_micro_usd: int


ProgressFn = Callable[[int, str], None]


class ResearchAgent(Protocol):
    def estimate(self, step_index: int, ctx: StepContext) -> tuple[int, int]:
        """Return reserved (tokens, cost_micro_usd) before the step runs."""

    def run(self, step_index: int, ctx: StepContext, progress: ProgressFn) -> StepResult:
        """Execute one step. Raise LostLease if the progress callback does."""
