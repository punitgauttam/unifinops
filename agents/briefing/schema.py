from __future__ import annotations

from pydantic import BaseModel, Field

from backend.domain.findings import Outcome


class BriefingOutput(BaseModel):
    headline: str = Field(max_length=200)
    recommendation: Outcome
    summary: str = Field(max_length=2000)
    key_points: list[str] = Field(default_factory=list, max_length=12)
    next_steps: list[str] = Field(default_factory=list, max_length=12)
    approval_request_id: str | None = None
    evidence_refs: list[str] = Field(default_factory=list, max_length=40)
