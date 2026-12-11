from __future__ import annotations

import os

from app.engine import claim_job, list_steps, process_job, replay_job
from app.workflow import Workflow


def test_custom_three_step_workflow_checkpoints_and_skips_saved_steps(settings):
    calls: list[str] = []
    digest = Workflow("digest")

    @digest.step
    def fetch_data(ctx):
        calls.append("fetch_data")
        return {"rows": ["alpha", "beta", ctx.topic]}

    @digest.step
    def analyze(ctx):
        calls.append("analyze")
        return {"count": len(ctx.prior[1]["rows"])}

    @digest.step
    def send_summary(ctx):
        calls.append("send_summary")
        return {"summary": f"{ctx.prior[2]['count']} rows ready"}

    job = digest.run("weekly metrics", settings=settings)
    assert job["status"] == "completed"
    assert job["report"]["summary"] == "3 rows ready"
    steps = list_steps(settings, job["id"])
    assert [step["name"] for step in steps] == ["fetch_data", "analyze", "send_summary"]
    assert [step["status"] for step in steps] == ["completed", "completed", "completed"]
    assert [step["attempt_count"] for step in steps] == [1, 1, 1]
    assert steps[0]["output"] == {"rows": ["alpha", "beta", "weekly metrics"]}
    assert steps[1]["output"] == {"count": 3}
    assert calls == ["fetch_data", "analyze", "send_summary"]

    saved_fetch = steps[0]["output"]
    saved_analysis = steps[1]["output"]
    calls.clear()
    replay_job(settings, job["id"], 3, None)
    claimed = claim_job(settings, "workflow", os.getpid(), only_id=job["id"])
    assert claimed is not None
    outcome = process_job(settings, job["id"], "workflow", os.getpid(), digest.agent())
    assert outcome == "completed"
    assert calls == ["send_summary"]
    again = list_steps(settings, job["id"])
    assert again[0]["output"] == saved_fetch
    assert again[1]["output"] == saved_analysis
    assert again[0]["attempt_count"] == 1
    assert again[1]["attempt_count"] == 1
    assert again[2]["status"] == "completed"
