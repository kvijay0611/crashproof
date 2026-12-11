from __future__ import annotations

import hashlib
import json
import os
import random
import re
import time
from html.parser import HTMLParser
from urllib.parse import quote

import httpx

from app.errors import StepFailed
from app.protocol import ProgressFn, StepContext, StepResult
from app.settings import Settings
from app.ssrf import UnsafeURL, safe_get, validate_url

_DEMO_RATE = 25
_BASE_TOKENS = {1: 980, 2: 2460, 3: 1640, 4: 2920}
_LIVE_ESTIMATES = {1: (700, 0), 2: (1800, 0), 3: (2200, 2_000), 4: (3200, 4_000)}

_BEATS = {
    1: ("Planning queries", "Scanning the result set", "Ranking sources", "Saving the source list"),
    2: ("Opening the top result", "Reading the second source", "Reading the third source", "Pulling passages"),
    3: ("Clustering claims", "Checking conflicts", "Scoring confidence", "Writing the fact sheet"),
    4: ("Outlining the brief", "Drafting sections", "Attaching citations", "Checkpointing the report"),
}

_OUTLETS = (
    ("Lattice Review", "technical survey"),
    ("Field Notes Quarterly", "field reporting"),
    ("Civic Metrics", "policy brief"),
    ("Northwind Lab", "research note"),
    ("Harbor Economics", "market brief"),
    ("Kiln Dispatch", "operations memo"),
)

_CONSTRAINTS = (
    "deployment practice",
    "measurement",
    "supply chains",
    "operator training",
    "unclear ownership",
)


def make_agent(mode: str, settings: Settings) -> DemoAgent | LiveAgent:
    if mode == "live":
        return LiveAgent(settings)
    return DemoAgent(settings)


def _rng(*parts: str) -> random.Random:
    digest = hashlib.sha256("\n".join(parts).encode()).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def _slug(topic: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", topic.lower()).strip("-")
    return (slug or "topic")[:48]


def _tokens_for(topic: str, step_index: int) -> int:
    digest = hashlib.sha256(f"{topic}|{step_index}".encode()).hexdigest()
    swing = int(digest[:4], 16) / 0xFFFF
    factor = 0.92 + (swing * 0.16)
    return max(1, int(_BASE_TOKENS[step_index] * factor))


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
        text = " ".join(data.split())
        if text:
            self.parts.append(text)


def _html_to_text(raw: str, limit: int = 3500) -> str:
    parser = _TextExtractor()
    try:
        parser.feed(raw)
        parser.close()
    except Exception as exc:
        raise StepFailed("Page could not be read", transient=True) from exc
    text = " ".join(parser.parts)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


class DemoAgent:
    """Offline research pipeline. Numbers and outlets are synthetic and stable per topic."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def estimate(self, step_index: int, ctx: StepContext) -> tuple[int, int]:
        tokens = _tokens_for(ctx.topic, step_index)
        return tokens, tokens * _DEMO_RATE

    def run(self, step_index: int, ctx: StepContext, progress: ProgressFn) -> StepResult:
        self._pace(step_index, progress)
        if step_index == 1:
            output = self._search(ctx)
        elif step_index == 2:
            output = self._read(ctx)
        elif step_index == 3:
            output = self._extract(ctx)
        elif step_index == 4:
            output = self._write(ctx)
        else:
            raise StepFailed(f"Unknown step {step_index}", transient=False)
        tokens, cost = self.estimate(step_index, ctx)
        return StepResult(output=output, tokens=tokens, cost_micro_usd=cost)

    def _pace(self, step_index: int, progress: ProgressFn) -> None:
        beats = _BEATS[step_index]
        delay = self.settings.demo_beat_seconds
        for index, note in enumerate(beats, start=1):
            progress(int(index * 100 / len(beats)), note)
            if delay > 0:
                time.sleep(delay)

    def _search(self, ctx: StepContext) -> dict:
        rng = _rng(ctx.topic, "search")
        outlets = list(_OUTLETS)
        rng.shuffle(outlets)
        slug = _slug(ctx.topic)
        sources = []
        for index, (outlet, kind) in enumerate(outlets[:5], start=1):
            sources.append(
                {
                    "n": index,
                    "title": f"{ctx.topic}: {kind}",
                    "url": f"https://demo.invalid/sources/{slug}/{index}",
                    "outlet": outlet,
                    "kind": kind,
                    "simulated": True,
                }
            )
        return {
            "queries": [ctx.topic, f"{ctx.topic} limits", f"{ctx.topic} costs"],
            "sources": sources,
            "simulated": True,
            "note": "Demo mode did not contact the network. These sources are synthetic.",
        }

    def _read(self, ctx: StepContext) -> dict:
        sources = _sources_from(ctx)
        rng = _rng(ctx.topic, "read")
        pages = []
        for source in sources[:4]:
            constraint = rng.choice(_CONSTRAINTS)
            pages.append(
                {
                    "n": source["n"],
                    "title": source["title"],
                    "outlet": source["outlet"],
                    "url": source["url"],
                    "simulated": True,
                    "excerpt": (
                        f"{source['outlet']} treats “{ctx.topic}” as a systems question. "
                        f"The passage most relevant here argues that {constraint} decides whether "
                        f"the headline result survives contact with operations."
                    ),
                }
            )
        return {"pages": pages, "simulated": True}

    def _extract(self, ctx: StepContext) -> dict:
        sources = _sources_from(ctx)
        rng = _rng(ctx.topic, "extract", ctx.instructions)
        spread = rng.randint(18, 64)
        year = rng.choice((2023, 2024, 2025))
        cost = rng.choice((4, 7, 11, 16, 24))
        constraint = rng.choice(_CONSTRAINTS)
        second = sources[1]["outlet"] if len(sources) > 1 else "a second source"
        fourth = sources[3]["outlet"] if len(sources) > 3 else "another source"
        last = sources[-1]["outlet"]
        facts = [
            {
                "text": f"The sources frame “{ctx.topic}” as a systems problem, not a single-component win.",
                "citation": 1,
                "confidence": "high",
            },
            {
                "text": (
                    f"A {year} review associated with {second} puts the gap between the optimistic "
                    f"and conservative cases near {spread}%."
                ),
                "citation": 2,
                "confidence": "medium",
            },
            {
                "text": (
                    f"Cost commentary clusters near ${cost} per unit of useful output, "
                    "with no shared baseline."
                ),
                "citation": 3,
                "confidence": "medium",
            },
            {
                "text": f"{fourth} argues the binding constraint is {constraint}.",
                "citation": min(4, len(sources)),
                "confidence": "medium",
            },
            {
                "text": (
                    f"{last} warns that published wins on this topic rarely survive unchanged "
                    "once deployment constraints show up."
                ),
                "citation": len(sources),
                "confidence": "low",
            },
        ]
        if ctx.instructions:
            facts.append(
                {
                    "text": f"Operator emphasis for this run: {ctx.instructions}",
                    "citation": 1,
                    "confidence": "high",
                }
            )
        return {
            "facts": facts,
            "conflicts": [
                f"{second} is more optimistic on timing than {last}.",
            ],
            "gaps": [
                "No source shares a reproducible dataset.",
                "Cost figures use different baselines.",
            ],
            "simulated": True,
        }

    def _write(self, ctx: StepContext) -> dict:
        sources = _sources_from(ctx)
        extracted = ctx.prior.get(3) or {}
        facts = [fact for fact in extracted.get("facts") or [] if isinstance(fact, dict)]
        conflicts = [item for item in extracted.get("conflicts") or [] if isinstance(item, str)]
        gaps = [item for item in extracted.get("gaps") or [] if isinstance(item, str)]
        rng = _rng(ctx.topic, "write", ctx.instructions)
        numbered = _fact_line(facts, 1)
        cost_line = _fact_line(facts, 2)
        takeaway = rng.choice(
            (
                "Treat the headline claim as a hypothesis until the same measurement shows up in two independent sources.",
                "The useful next step is a shared baseline, not another optimistic case study.",
                "A rollout plan should budget for the dissenting source, not the average of the press releases.",
            )
        )
        sections = [
            {
                "heading": "What the sources agree on",
                "body": numbered
                or f"The synthetic corpus agrees that “{ctx.topic}” depends on more than the headline mechanism.",
            },
            {
                "heading": "Numbers worth citing",
                "body": cost_line or "The demo corpus does not share a single cost baseline.",
            },
            {
                "heading": "Disagreements and gaps",
                "body": " ".join(conflicts + gaps)
                or "The sources disagree on timing and do not publish a shared dataset.",
            },
            {"heading": "Practical takeaway", "body": takeaway},
        ]
        if ctx.instructions:
            sections.append(
                {
                    "heading": "Operator note",
                    "body": ctx.instructions,
                }
            )
        return {
            "title": ctx.topic,
            "mode": "demo",
            "simulated": True,
            "halted": False,
            "summary": (
                f"Demo brief on “{ctx.topic}”. Five synthetic sources agree on the shape of the "
                "problem and disagree on timing and cost. Nothing here was fetched from the public web."
            ),
            "sections": sections,
            "facts": facts,
            "citations": sources,
        }


class LiveAgent:
    """Live research: public-web reads under SSRF checks, then an optional model call."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def estimate(self, step_index: int, ctx: StepContext) -> tuple[int, int]:
        return _LIVE_ESTIMATES[step_index]

    def run(self, step_index: int, ctx: StepContext, progress: ProgressFn) -> StepResult:
        if not os.environ.get("OPENAI_API_KEY", "").strip():
            raise StepFailed("Live mode requires OPENAI_API_KEY in the server environment", transient=False)
        if step_index == 1:
            progress(20, "Querying public search")
            output = {"sources": self._search(ctx.topic), "queries": [ctx.topic], "simulated": False}
            progress(100, "Saved sources")
            tokens = max(1, len(json.dumps(output)) // 8)
            return StepResult(output=output, tokens=tokens, cost_micro_usd=0)
        if step_index == 2:
            pages = self._read(ctx, progress)
            output = {"pages": pages, "simulated": False}
            tokens = max(1, sum(len(page.get("excerpt") or "") for page in pages) // 4)
            return StepResult(output=output, tokens=tokens, cost_micro_usd=0)
        if step_index == 3:
            progress(30, "Extracting claims")
            parsed, tokens, cost = _chat(
                self.settings,
                [
                    {
                        "role": "system",
                        "content": (
                            "Extract research facts as JSON with keys facts, conflicts, gaps. "
                            "facts is a list of objects with text, citation (integer), and confidence "
                            "(high, medium, or low). Use only the supplied sources. Do not invent URLs."
                        ),
                    },
                    {"role": "user", "content": _live_prompt(ctx)},
                ],
            )
            output = {
                "facts": _clean_facts(parsed.get("facts")),
                "conflicts": _clean_strings(parsed.get("conflicts")),
                "gaps": _clean_strings(parsed.get("gaps")),
                "simulated": False,
            }
            progress(100, "Fact sheet ready")
            return StepResult(output=output, tokens=tokens, cost_micro_usd=cost)
        if step_index == 4:
            progress(30, "Writing the brief")
            parsed, tokens, cost = _chat(
                self.settings,
                [
                    {
                        "role": "system",
                        "content": (
                            "Write a short cited brief as JSON with keys title, summary, sections, facts. "
                            "sections is a list of objects with heading and body. Use only the supplied "
                            "sources and facts. Plain text, no HTML."
                        ),
                    },
                    {"role": "user", "content": _live_prompt(ctx)},
                ],
            )
            sections = []
            for section in parsed.get("sections") or []:
                if isinstance(section, dict) and section.get("heading") and section.get("body"):
                    sections.append(
                        {
                            "heading": str(section["heading"])[:160],
                            "body": str(section["body"])[:2000],
                        }
                    )
            if ctx.instructions:
                sections.append({"heading": "Operator note", "body": ctx.instructions[:500]})
            output = {
                "title": str(parsed.get("title") or ctx.topic)[:200],
                "mode": "live",
                "simulated": False,
                "halted": False,
                "summary": str(parsed.get("summary") or "")[:1200],
                "sections": sections[:6],
                "facts": _clean_facts(parsed.get("facts")) or _clean_facts((ctx.prior.get(3) or {}).get("facts")),
                "citations": _sources_from(ctx),
            }
            progress(100, "Report checkpointed")
            return StepResult(output=output, tokens=tokens, cost_micro_usd=cost)
        raise StepFailed(f"Unknown step {step_index}", transient=False)

    def _search(self, topic: str) -> list[dict]:
        url = (
            "https://en.wikipedia.org/w/api.php?action=opensearch"
            f"&search={quote(topic)}&limit=5&namespace=0&format=json"
        )
        try:
            raw = safe_get(url, self.settings)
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
        if len(sources) < 1:
            raise StepFailed("No public sources passed the URL checks", transient=True)
        return sources

    def _read(self, ctx: StepContext, progress: ProgressFn) -> list[dict]:
        sources = _sources_from(ctx)
        pages = []
        for index, source in enumerate(sources[:3], start=1):
            progress(int(index * 80 / max(1, min(3, len(sources)))), f"Reading {source['outlet']}")
            try:
                raw = safe_get(str(source["url"]), self.settings)
            except StepFailed as exc:
                pages.append(
                    {
                        "n": source["n"],
                        "title": source["title"],
                        "outlet": source["outlet"],
                        "url": source["url"],
                        "excerpt": "",
                        "error": str(exc)[:180],
                        "simulated": False,
                    }
                )
                continue
            pages.append(
                {
                    "n": source["n"],
                    "title": source["title"],
                    "outlet": source["outlet"],
                    "url": source["url"],
                    "excerpt": _html_to_text(raw),
                    "simulated": False,
                }
            )
        progress(100, "Passages saved")
        if not any(page.get("excerpt") for page in pages):
            raise StepFailed("None of the pages could be read", transient=True)
        return pages


def _sources_from(ctx: StepContext) -> list[dict]:
    search = ctx.prior.get(1) or {}
    sources = [item for item in search.get("sources") or [] if isinstance(item, dict) and item.get("title")]
    if sources:
        return sources
    return [
        {
            "n": 1,
            "title": ctx.topic,
            "url": "https://demo.invalid/sources/missing/1",
            "outlet": "Unknown",
            "simulated": ctx.mode == "demo",
        }
    ]


def _fact_line(facts: list[dict], index: int) -> str:
    if len(facts) <= index:
        return ""
    text = facts[index].get("text")
    return str(text) if text else ""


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


def _live_prompt(ctx: StepContext) -> str:
    packet = {
        "topic": ctx.topic,
        "instructions": ctx.instructions,
        "sources": _sources_from(ctx),
        "pages": (ctx.prior.get(2) or {}).get("pages") or [],
        "facts": (ctx.prior.get(3) or {}).get("facts") or [],
    }
    raw = json.dumps(packet, ensure_ascii=False)
    return raw[:14_000]


def _chat(settings: Settings, messages: list[dict]) -> tuple[dict, int, int]:
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key:
        raise StepFailed("Live mode requires OPENAI_API_KEY", transient=False)
    try:
        response = httpx.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={
                "model": settings.openai_model,
                "temperature": 0.2,
                "response_format": {"type": "json_object"},
                "messages": messages,
            },
            timeout=httpx.Timeout(45.0, connect=5.0),
        )
    except httpx.HTTPError as exc:
        raise StepFailed("Model request failed", transient=True) from exc
    if response.status_code >= 400:
        transient = response.status_code >= 500 or response.status_code == 429
        raise StepFailed(f"Model request failed ({response.status_code})", transient=transient)
    try:
        payload = response.json()
        content = payload["choices"][0]["message"]["content"]
        parsed = json.loads(content)
        usage = payload.get("usage") or {}
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise StepFailed("Model returned unreadable JSON", transient=True) from exc
    if not isinstance(parsed, dict):
        raise StepFailed("Model returned unreadable JSON", transient=True)
    tokens = int(usage.get("total_tokens") or 0)
    if tokens <= 0:
        tokens = max(1, len(content) // 4)
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    usd = (prompt * 0.15 + completion * 0.60) / 1_000_000
    return parsed, tokens, max(0, int(round(usd * 1_000_000)))
