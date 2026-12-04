from __future__ import annotations

from pydantic import BaseModel, Field

from backend.domain.models import InvoiceData


class IntakeOutput(BaseModel):
    invoice: InvoiceData
    field_confidence: dict[str, float] = Field(default_factory=dict)
    low_confidence_fields: list[str] = Field(default_factory=list)
    notes: str = Field(default="", max_length=1000)
