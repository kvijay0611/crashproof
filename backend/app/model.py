"""Server-side model calls. The API key is read from the environment and never stored."""

from __future__ import annotations

import json
import os

import httpx

from app.errors import StepFailed
from app.settings import Settings


def chat_json(settings: Settings, messages: list[dict]) -> tuple[dict, int, int]:
    if settings.test_model:
        return _test_json(messages)
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key:
        raise StepFailed("OPENAI_API_KEY is required on the server", transient=False)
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


def _test_json(messages: list[dict]) -> tuple[dict, int, int]:
    """Deterministic model stand-in for automated tests only."""
    user = ""
    for message in messages:
        if message.get("role") == "user":
            user = str(message.get("content") or "")
    system = str(messages[0].get("content") or "") if messages else ""
    if "Extract research facts" in system:
        return (
            {
                "facts": [
                    {
                        "text": f"Test model extracted a claim from the fetched pages for: {user[:80]}",
                        "citation": 1,
                        "confidence": "high",
                    }
                ],
                "conflicts": [],
                "gaps": ["Automated test model, not a live provider."],
            },
            40,
            100,
        )
    note = ""
    if "Operator note:" in user:
        note = user.split("Operator note:", 1)[1].strip()[:200]
    summary = "Test model wrote a cited brief from the fetched pages."
    if note:
        summary = f"{summary} Operator note: {note}"
    return (
        {
            "title": "Cited brief",
            "summary": summary,
            "sections": [{"heading": "Findings", "body": summary}],
            "facts": [{"text": summary, "citation": 1, "confidence": "medium"}],
        },
        50,
        120,
    )
