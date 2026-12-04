from __future__ import annotations

from pathlib import Path

from agents.base import AgentSpec
from agents.intake.schema import IntakeOutput

SPEC = AgentSpec(
    name="intake",
    prompt_path=Path(__file__).with_name("prompt.md"),
    output_model=IntakeOutput,
    allowed_tools=frozenset({"parse_pdf_text", "validate_invoice_schema", "get_requisition"}),
    max_iterations=5,
    max_tool_calls=4,
)
