from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class CreateJobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topic: str = Field(min_length=3, max_length=4000)
    mode: Literal["demo", "live"] = "demo"
    agent: Literal["research", "meeting_notes"] = "research"
    max_steps: int = Field(default=4, ge=1, le=4)
    token_budget: int = Field(default=20_000, ge=200, le=200_000)
    cost_budget_usd: float = Field(default=1.0, ge=0.01, le=25)

    @field_validator("topic")
    @classmethod
    def clean_topic(cls, value: str) -> str:
        if any((ord(ch) < 32 and ch not in "\n\t") or ord(ch) == 127 for ch in value):
            raise ValueError("must not contain control characters")
        # Keep newlines for meeting notes; collapse only horizontal whitespace runs.
        cleaned = "\n".join(" ".join(line.split()) for line in value.splitlines()).strip()
        if len(cleaned) < 3:
            raise ValueError("must be at least 3 characters")
        if len(cleaned) > 4000:
            raise ValueError("must be at most 4000 characters")
        return cleaned


class ReplayRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    from_step: int = Field(ge=1, le=4)
    instructions: str | None = None

    @field_validator("instructions")
    @classmethod
    def clean_instructions(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if any(ord(ch) < 32 and ch not in "\n\t" for ch in value):
            raise ValueError("contains control characters")
        cleaned = value.strip()
        if len(cleaned) > 500:
            raise ValueError("must be at most 500 characters")
        return cleaned or None
