from __future__ import annotations

STEP_DEFS: list[dict[str, object]] = [
    {
        "index": 1,
        "name": "Search Web",
        "summary": "Collect sources for the topic.",
    },
    {
        "index": 2,
        "name": "Read Top Pages",
        "summary": "Read the highest-ranked pages.",
    },
    {
        "index": 3,
        "name": "Extract Key Facts",
        "summary": "Pull claims, numbers, and conflicts.",
    },
    {
        "index": 4,
        "name": "Write Cited Report",
        "summary": "Draft a short report with citations.",
    },
]

STEP_NAMES = {int(step["index"]): str(step["name"]) for step in STEP_DEFS}
STEP_SUMMARIES = {int(step["index"]): str(step["summary"]) for step in STEP_DEFS}
