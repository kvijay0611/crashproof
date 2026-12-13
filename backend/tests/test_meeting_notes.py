from __future__ import annotations

from app.agents.meeting_notes import GRAPH, MeetingNotesAgent, NODE_ORDER
from app.bus import list_bus
from app.engine import create_job, list_steps
from app.workflow import resolve_agent
from tests.support import drive


NOTES = """
Launch sync
Alex will ship the dashboard by Friday.
Priya will review the API contract.
When do we freeze the release?
"""


def test_langgraph_meeting_notes_checkpoints_each_node(settings):
    assert NODE_ORDER == ["parse_notes", "extract_actions", "draft_followup"]
    # Graph is compiled and runnable end-to-end.
    final = GRAPH.invoke({"notes": NOTES, "mode": "demo", "instructions": ""})
    assert final["followup"]
    assert final["actions"]

    job = create_job(
        settings,
        topic=NOTES,
        mode="demo",
        max_steps=3,
        token_budget=20_000,
        cost_budget_micro_usd=1_000_000,
        steps=[(1, "parse_notes"), (2, "extract_actions"), (3, "draft_followup")],
        config={"agent": "meeting_notes"},
    )
    agent = resolve_agent(job, settings)
    assert isinstance(agent, MeetingNotesAgent)
    job_id, outcome = drive(settings, agent)
    assert outcome == "completed"
    steps = list_steps(settings, job_id)
    assert [step["name"] for step in steps] == NODE_ORDER
    assert [step["status"] for step in steps] == ["completed"] * 3
    assert steps[0]["output"]["sections"]
    assert steps[1]["output"]["actions"]
    assert "Alex" in str(steps[1]["output"])
    assert steps[2]["output"]["followup"]
    assert steps[2]["output"]["summary"]

    kinds = [item["kind"] for item in list_bus(settings, 50)]
    assert "task.queued" in kinds
    assert "task.started" in kinds
    assert "task.completed" in kinds
    assert "run.advanced" in kinds


def test_meeting_notes_job_endpoint(client):
    response = client.post(
        "/api/jobs",
        json={
            "topic": NOTES,
            "mode": "demo",
            "agent": "meeting_notes",
            "max_steps": 3,
            "token_budget": 20000,
            "cost_budget_usd": 1,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert [step["name"] for step in body["steps"]] == NODE_ORDER
