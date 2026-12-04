from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, Field


class RiskOutput(BaseModel):
    subject: str = Field(max_length=60)
    available: bool
    model_version: str | None = Field(default=None, max_length=40)
    score: Decimal | None = None
    flagged: bool = False
    signals: list[str] = Field(default_factory=list, max_length=10)
    explanation: str = Field(max_length=1200)
