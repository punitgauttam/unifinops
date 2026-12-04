from __future__ import annotations

from pydantic import BaseModel, Field


class Assessment(BaseModel):
    topic: str = Field(max_length=120)
    related_finding: str | None = Field(default=None, max_length=60)
    explanation: str = Field(max_length=1200)
    citations: list[str] = Field(default_factory=list, max_length=8)


class PolicyOutput(BaseModel):
    summary: str = Field(max_length=1500)
    assessments: list[Assessment] = Field(default_factory=list, max_length=10)
