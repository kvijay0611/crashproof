"""One LangGraph research agent.

Nodes:
  1. search_web
  2. read_top_pages
  3. extract_key_facts
  4. write_cited_report

Crashproof runs one node per Kafka task and checkpoints the node output.
"""

from __future__ import annotations

import json
import re
import time
from html.parser import HTMLParser
from typing import TypedDict
from urllib.parse import quote

from langgraph.graph import END, START, StateGraph

from app.errors import StepFailed
from app.model import chat_json
from app.protocol import ProgressFn, StepContext, StepResult
from app.settings import Settings
from app.ssrf import UnsafeURL, safe_get, validate_url
from app.steps import STEP_NAMES

NODE_ORDER = ["search_web", "read_top_pages", "extract_key_facts", "write_cited_report"]
_LIVE_ESTIMATES = {1: (700, 0), 2: (1800, 0), 3: (2200, 2_000), 4: (3200, 4_000)}


class ResearchState(TypedDict, total=False):
    topic: str
    instructions: str
    sources: list[dict]
    pages: list[dict]
    facts: list[dict]
    conflicts: list[str]
    gaps: list[str]
    report: dict


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in {"script", "style", "noscript"}:
            self._skip += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript"} and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        text = data.strip()
        if text:
            self.parts.append(text)


def _html_to_text(raw: str, limit: int = 3500) -> str:
    parser = _TextExtractor()
    try:
        parser.feed(raw)
        parser.close()
    except Exception as exc:
        raise StepFailed("Page could not be read", transient=True) from exc
    text = re.sub(r"\s+", " ", " ".join(parser.parts)).strip()
    return text[:limit]


def search_web(state: ResearchState, settings: Settings) -> ResearchState:
    topic = state.get("topic") or ""
    if settings.test_model:
        sources = [
            {
                "n": 1,
                "title": f"{topic} — test source",
                "url": "https://example.com/crashproof-test-source",
                "outlet": "Example",
                "kind": "encyclopedia",
                "blurb": f"Public test page for {topic}",
                "simulated": False,
            }
        ]
        return {**state, "sources": sources}
    url = (
        "https://en.wikipedia.org/w/api.php?action=opensearch"
        f"&search={quote(topic)}&limit=5&namespace=0&format=json"
    )
    try:
        raw = safe_get(url, settings)
        data = json.loads(raw)
    except (StepFailed, json.JSONDecodeError) as exc:
        if isinstance(exc, StepFailed):
            raise
        raise StepFailed("Search response was not readable", transient=True) from exc
    titles = data[1] if isinstance(data, list) and len(data) > 1 else []
    blurbs = data[2] if isinstance(data, list) and len(data) > 2 else []
    urls = data[3] if isinstance(data, list) and len(data) > 3 else []
    sources: list[dict] = []
    for index, title in enumerate(titles):
        page_url = urls[index] if index < len(urls) else ""
        if not isinstance(page_url, str):
            continue
        try:
            validate_url(page_url)
        except UnsafeURL:
            continue
        sources.append(
            {
                "n": len(sources) + 1,
                "title": str(title)[:180],
                "url": page_url,
                "outlet": "Wikipedia",
                "kind": "encyclopedia",
                "blurb": str(blurbs[index])[:300] if index < len(blurbs) else "",
                "simulated": False,
            }
        )
    if not sources:
        raise StepFailed("No public sources passed the URL checks", transient=True)
    return {**state, "sources": sources}


def read_top_pages(state: ResearchState, settings: Settings, progress: ProgressFn | None = None) -> ResearchState:
    sources = [item for item in state.get("sources") or [] if isinstance(item, dict)]
    pages: list[dict] = []
    if settings.test_model:
        for source in sources[:3]:
            pages.append(
                {
                    "n": source.get("n"),
                    "title": source.get("title"),
                    "outlet": source.get("outlet"),
                    "url": source.get("url"),
                    "excerpt": f"Fetched test passage about {state.get('topic')}.",
                    "simulated": False,
                }
            )
        return {**state, "pages": pages}
    for index, source in enumerate(sources[:3], start=1):
        if progress:
            progress(int(index * 80 / max(1, min(3, len(sources)))), f"Reading {source.get('outlet')}")
        try:
            raw = safe_get(str(source.get("url") or ""), settings)
            excerpt = _html_to_text(raw)
            error = None
        except StepFailed as exc:
            excerpt = ""
            error = str(exc)[:180]
        page = {
            "n": source.get("n"),
            "title": source.get("title"),
            "outlet": source.get("outlet"),
            "url": source.get("url"),
            "excerpt": excerpt,
            "simulated": False,
        }
        if error:
            page["error"] = error
        pages.append(page)
    if not any(page.get("excerpt") for page in pages):
        raise StepFailed("None of the pages could be read", transient=True)
    return {**state, "pages": pages}


def extract_key_facts(state: ResearchState, settings: Settings) -> ResearchState:
    packet = {
        "topic": state.get("topic"),
        "instructions": state.get("instructions") or "",
        "sources": state.get("sources") or [],
        "pages": state.get("pages") or [],
    }
    parsed, _tokens, _cost = chat_json(
        settings,
        [
            {
                "role": "system",
                "content": (
                    "Extract research facts as JSON with keys facts, conflicts, gaps. "
                    "facts is a list of objects with text, citation (integer), and confidence "
                    "(high, medium, or low). Use only the supplied sources. Do not invent URLs."
                ),
            },
            {"role": "user", "content": json.dumps(packet, ensure_ascii=False)[:14000]},
        ],
    )
    return {
        **state,
        "facts": _clean_facts(parsed.get("facts")),
        "conflicts": _clean_strings(parsed.get("conflicts")),
        "gaps": _clean_strings(parsed.get("gaps")),
        "_tokens": _tokens,
        "_cost": _cost,
    }


def write_cited_report(state: ResearchState, settings: Settings) -> ResearchState:
    packet = {
        "topic": state.get("topic"),
        "instructions": state.get("instructions") or "",
        "sources": state.get("sources") or [],
        "pages": state.get("pages") or [],
        "facts": state.get("facts") or [],
    }
    user = json.dumps(packet, ensure_ascii=False)[:14000]
    if state.get("instructions"):
        user = f"{user}\nOperator note: {state['instructions']}"
    parsed, tokens, cost = chat_json(
        settings,
        [
            {
                "role": "system",
                "content": (
                    "Write a short cited brief as JSON with keys title, summary, sections, facts. "
                    "sections is a list of objects with heading and body. Use only the supplied "
                    "sources and facts. Plain text, no HTML."
                ),
            },
            {"role": "user", "content": user},
        ],
    )
    sections = []
    for section in parsed.get("sections") or []:
        if isinstance(section, dict) and section.get("heading") and section.get("body"):
            sections.append({"heading": str(section["heading"])[:160], "body": str(section["body"])[:2000]})
    if state.get("instructions"):
        sections.append({"heading": "Operator note", "body": str(state["instructions"])[:500]})
    report = {
        "title": str(parsed.get("title") or state.get("topic") or "Cited brief")[:200],
        "mode": "live",
        "simulated": False,
        "halted": False,
        "summary": str(parsed.get("summary") or "")[:1200],
        "sections": sections,
        "facts": _clean_facts(parsed.get("facts")) or list(state.get("facts") or []),
        "citations": list(state.get("sources") or []),
    }
    return {**state, "report": report, "_tokens": tokens, "_cost": cost}


def build_graph(settings: Settings):
    graph = StateGraph(ResearchState)
    graph.add_node("search_web", lambda state: search_web(state, settings))
    graph.add_node("read_top_pages", lambda state: read_top_pages(state, settings))
    graph.add_node("extract_key_facts", lambda state: extract_key_facts(state, settings))
    graph.add_node("write_cited_report", lambda state: write_cited_report(state, settings))
    graph.add_edge(START, "search_web")
    graph.add_edge("search_web", "read_top_pages")
    graph.add_edge("read_top_pages", "extract_key_facts")
    graph.add_edge("extract_key_facts", "write_cited_report")
    graph.add_edge("write_cited_report", END)
    return graph.compile()


class ResearchGraphAgent:
    """Runs one LangGraph node per durable step."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.graph = build_graph(settings)

    def estimate(self, step_index: int, ctx: StepContext) -> tuple[int, int]:
        return _LIVE_ESTIMATES.get(step_index, (1000, 1000))

    def run(self, step_index: int, ctx: StepContext, progress: ProgressFn) -> StepResult:
        if step_index < 1 or step_index > 4:
            raise StepFailed(f"Unknown research step {step_index}", transient=False)
        name = NODE_ORDER[step_index - 1]
        progress(15, f"LangGraph node · {name}")
        if self.settings.test_model:
            time.sleep(max(0.0, self.settings.demo_beat_seconds))
        state = _state_from_context(ctx)
        if step_index == 1:
            state = search_web(state, self.settings)
            output = {"sources": state.get("sources") or [], "queries": [ctx.topic], "simulated": False}
            tokens, cost = self.estimate(step_index, ctx)
        elif step_index == 2:
            state = read_top_pages(state, self.settings, progress)
            output = {"pages": state.get("pages") or [], "simulated": False}
            tokens, cost = self.estimate(step_index, ctx)
        elif step_index == 3:
            state = extract_key_facts(state, self.settings)
            output = {
                "facts": state.get("facts") or [],
                "conflicts": state.get("conflicts") or [],
                "gaps": state.get("gaps") or [],
                "simulated": False,
            }
            tokens = int(state.get("_tokens") or self.estimate(step_index, ctx)[0])
            cost = int(state.get("_cost") or 0)
        else:
            state = write_cited_report(state, self.settings)
            output = dict(state.get("report") or {})
            tokens = int(state.get("_tokens") or self.estimate(step_index, ctx)[0])
            cost = int(state.get("_cost") or 0)
        progress(100, f"Checkpointed · {STEP_NAMES.get(step_index, name)}")
        return StepResult(output=output, tokens=max(1, tokens), cost_micro_usd=max(0, cost))


def _state_from_context(ctx: StepContext) -> ResearchState:
    state: ResearchState = {"topic": ctx.topic, "instructions": ctx.instructions}
    search = ctx.prior.get(1) or {}
    read = ctx.prior.get(2) or {}
    extract = ctx.prior.get(3) or {}
    if isinstance(search.get("sources"), list):
        state["sources"] = search["sources"]
    if isinstance(read.get("pages"), list):
        state["pages"] = read["pages"]
    if isinstance(extract.get("facts"), list):
        state["facts"] = extract["facts"]
        state["conflicts"] = extract.get("conflicts") or []
        state["gaps"] = extract.get("gaps") or []
    return state


def _clean_strings(value) -> list[str]:
    if not isinstance(value, list):
        return []
    cleaned = []
    for item in value:
        if isinstance(item, str) and item.strip():
            cleaned.append(item.strip()[:500])
    return cleaned[:6]


def _clean_facts(value) -> list[dict]:
    if not isinstance(value, list):
        return []
    facts = []
    for item in value:
        if not isinstance(item, dict) or not item.get("text"):
            continue
        confidence = str(item.get("confidence") or "medium").lower()
        if confidence not in {"high", "medium", "low"}:
            confidence = "medium"
        try:
            citation = int(item.get("citation") or 1)
        except (TypeError, ValueError):
            citation = 1
        facts.append(
            {
                "text": str(item["text"])[:500],
                "citation": max(1, citation),
                "confidence": confidence,
            }
        )
    return facts[:8]
