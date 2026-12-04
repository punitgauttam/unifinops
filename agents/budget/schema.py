from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field


class Driver(BaseModel):
    ref: str = Field(max_length=60, pattern=r"^(category|ledger|po):[A-Za-z0-9_\-]+$")
    amount: Decimal
    note: str = Field(max_length=300)


class BudgetOutput(BaseModel):
    fund_id: str = Field(max_length=20)
    risk_level: Literal["at_risk", "watch", "ok"]
    summary: str = Field(max_length=1500)
    drivers: list[Driver] = Field(default_factory=list, max_length=8)
    follow_ups: list[str] = Field(default_factory=list, max_length=6)
    evidence_refs: list[str] = Field(default_factory=list, max_length=30)
