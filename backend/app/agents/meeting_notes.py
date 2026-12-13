"""Meeting-notes agent as a LangGraph task graph.

Each graph node is one durable step on the crashproof runner:
  1. parse_notes
  2. extract_actions
  3. draft_followup

Demo mode needs no API key. Live mode can call OpenAI when a key is present.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from typing import TypedDict

import httpx
from langgraph.graph import END, START, StateGraph

from app.errors import StepFailed
from app.protocol import ProgressFn, StepContext, StepResult
from app.settings import Settings

STEP_DEFS = [
    (1, "parse_notes", "Split messy notes into clean sections."),
    (2, "extract_actions", "Pull owners, deadlines, and open questions."),
    (3, "draft_followup", "Write a short follow-up email from the actions."),
]


class MeetingState(TypedDict, total=False):
    notes: str
    mode: str
    instructions: str
    sections: list[str]
    actions: list[dict]
    questions: list[str]
    followup: str
    summary: str


def _lines(notes: str) -> list[str]:
    return [line.strip(" -*\t") for line in notes.splitlines() if line.strip()]


def parse_notes(state: MeetingState) -> MeetingState:
    notes = state.get("notes") or ""
    chunks = _lines(notes)
    if not chunks:
        chunks = [notes.strip() or "Empty notes"]
    sections: list[str] = []
    bucket: list[str] = []
    for line in chunks:
        if line.endswith(":") and len(line) < 40 and bucket:
            sections.append(" ".join(bucket))
            bucket = [line]
        else:
            bucket.append(line)
    if bucket:
        sections.append(" ".join(bucket))
    return {
        **state,
        "sections": sections[:8],
        "summary": f"Parsed {len(sections)} section(s) from the notes.",
    }


def extract_actions(state: MeetingState) -> MeetingState:
    sections = state.get("sections") or []
    text = " ".join(sections)
    actions: list[dict] = []
    questions: list[str] = []
    owner_pat = re.compile(
        r"(?P<owner>[A-Z][a-z]+(?:\s[A-Z][a-z]+)?)\s+(?:will|to)\s+(?P<task>[^.!?\n]{8,120})",
    )
    for match in owner_pat.finditer(text):
        actions.append(
            {
                "owner": match.group("owner"),
                "task": match.group("task").strip(),
                "due": "unspecified",
            }
        )
    for line in sections:
        if "?" in line:
            questions.append(line if line.endswith("?") else f"{line}?")
    if not actions:
        digest = hashlib.sha256(text.encode()).hexdigest()
        actions = [
            {
                "owner": "Team",
                "task": "Confirm next steps from the meeting notes",
                "due": "this week",
                "seed": digest[:8],
            }
        ]
    if state.get("instructions"):
        actions.append(
            {
                "owner": "Operator",
                "task": str(state["instructions"])[:160],
                "due": "asap",
            }
        )
    return {
        **state,
        "actions": actions[:8],
        "questions": questions[:6],
        "summary": f"Extracted {len(actions)} action(s) and {len(questions)} question(s).",
    }


def draft_followup(state: MeetingState) -> MeetingState:
    actions = state.get("actions") or []
    questions = state.get("questions") or []
    bullets = "\n".join(
        f"- {item.get('owner', 'Team')}: {item.get('task', '')}" + (f" (due {item['due']})" if item.get("due") else "")
        for item in actions
    )
    q = "\n".join(f"- {item}" for item in questions) or "- None captured"
    body = (
        "Hi team,\n\n"
        "Thanks for the discussion. Here is what I captured:\n\n"
        f"Actions:\n{bullets}\n\n"
        f"Open questions:\n{q}\n\n"
        "Reply if I missed anything.\n"
    )
    return {
        **state,
        "followup": body,
        "summary": body.split("\n\n")[1] if "\n\n" in body else body[:240],
    }


def build_graph():
    graph = StateGraph(MeetingState)
    graph.add_node("parse_notes", parse_notes)
    graph.add_node("extract_actions", extract_actions)
    graph.add_node("draft_followup", draft_followup)
    graph.add_edge(START, "parse_notes")
    graph.add_edge("parse_notes", "extract_actions")
    graph.add_edge("extract_actions", "draft_followup")
    graph.add_edge("draft_followup", END)
    return graph.compile()


GRAPH = build_graph()
NODE_ORDER = ["parse_notes", "extract_actions", "draft_followup"]
NODE_FNS = {
    "parse_notes": parse_notes,
    "extract_actions": extract_actions,
    "draft_followup": draft_followup,
}


class MeetingNotesAgent:
    """Runs one LangGraph node per durable step."""

    def __init__(self, settings: Settings, mode: str = "demo") -> None:
        self.settings = settings
        self.mode = mode

    def estimate(self, step_index: int, ctx: StepContext) -> tuple[int, int]:
        if self.mode == "live" and step_index == 3:
            return (1200, 2_000)
        return (400 * step_index, 8_000 * step_index)

    def run(self, step_index: int, ctx: StepContext, progress: ProgressFn) -> StepResult:
        if step_index < 1 or step_index > 3:
            raise StepFailed(f"Unknown meeting-notes step {step_index}", transient=False)
        name = NODE_ORDER[step_index - 1]
        progress(20, f"LangGraph node · {name}")
        state = _state_from_context(ctx)
        if self.mode == "live" and step_index == 3 and os.environ.get("OPENAI_API_KEY", "").strip():
            output = _live_followup(self.settings, state)
        else:
            output = NODE_FNS[name](state)
        progress(100, f"Checkpointed · {name}")
        # Keep a report-shaped payload on the last step for the dashboard.
        if step_index == 3:
            report = {
                "title": "Meeting follow-up",
                "mode": self.mode,
                "simulated": self.mode == "demo",
                "summary": output.get("summary") or "Follow-up drafted.",
                "sections": [
                    {"heading": "Follow-up email", "body": output.get("followup") or ""},
                    {
                        "heading": "Actions",
                        "body": "\n".join(
                            f"{a.get('owner')}: {a.get('task')}" for a in (state.get("actions") or output.get("actions") or [])
                        )
                        or "None",
                    },
                ],
                "facts": [
                    {"text": f"{a.get('owner')}: {a.get('task')}", "citation": 1, "confidence": "high"}
                    for a in (output.get("actions") or state.get("actions") or [])[:6]
                ],
                "citations": [],
            }
            output = {**output, **report}
        tokens, cost = self.estimate(step_index, ctx)
        return StepResult(output=dict(output), tokens=tokens, cost_micro_usd=cost)


def _state_from_context(ctx: StepContext) -> MeetingState:
    state: MeetingState = {
        "notes": ctx.topic,
        "mode": ctx.mode,
        "instructions": ctx.instructions,
    }
    for index in sorted(ctx.prior.keys()):
        prior = ctx.prior[index]
        if not isinstance(prior, dict):
            continue
        for key in ("sections", "actions", "questions", "followup", "summary"):
            if key in prior:
                state[key] = prior[key]  # type: ignore[literal-required]
    return state


def _live_followup(settings: Settings, state: MeetingState) -> MeetingState:
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key:
        return draft_followup(state)
    prompt = {
        "sections": state.get("sections") or [],
        "actions": state.get("actions") or [],
        "questions": state.get("questions") or [],
        "instructions": state.get("instructions") or "",
    }
    try:
        response = httpx.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={
                "model": settings.openai_model,
                "temperature": 0.2,
                "response_format": {"type": "json_object"},
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "Write a concise meeting follow-up email as JSON with keys "
                            "followup and summary. Plain text only."
                        ),
                    },
                    {"role": "user", "content": json.dumps(prompt)[:8000]},
                ],
            },
            timeout=httpx.Timeout(45.0, connect=5.0),
        )
    except httpx.HTTPError as exc:
        raise StepFailed("Model request failed", transient=True) from exc
    if response.status_code >= 400:
        raise StepFailed(f"Model request failed ({response.status_code})", transient=True)
    try:
        content = response.json()["choices"][0]["message"]["content"]
        parsed = json.loads(content)
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise StepFailed("Model returned unreadable JSON", transient=True) from exc
    return {
        **state,
        "followup": str(parsed.get("followup") or draft_followup(state)["followup"]),
        "summary": str(parsed.get("summary") or "Follow-up drafted."),
    }
