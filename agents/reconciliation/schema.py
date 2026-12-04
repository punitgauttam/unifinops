from __future__ import annotations

from pydantic import BaseModel, Field


class Issue(BaseModel):
    code: str = Field(max_length=60)
    explanation: str = Field(max_length=600)
    evidence: list[str] = Field(default_factory=list)


class ReconciliationOutput(BaseModel):
    summary: str = Field(max_length=1500)
    issues: list[Issue] = Field(default_factory=list)
    matched: bool
    duplicate_suspected: bool
