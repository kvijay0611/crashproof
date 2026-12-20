"""Product agent entrypoint. The research workload is a LangGraph graph."""

from __future__ import annotations

from app.agents.research import ResearchGraphAgent
from app.settings import Settings


def make_agent(mode: str, settings: Settings) -> ResearchGraphAgent:
    return ResearchGraphAgent(settings)
