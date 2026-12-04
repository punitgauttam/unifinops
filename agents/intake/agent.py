from __future__ import annotations

from pathlib import Path

from agents.base import AgentSpec
from agents.intake.schema import IntakeOutput, RequisitionIntakeOutput

SPEC = AgentSpec(
    name="intake",
    prompt_path=Path(__file__).with_name("prompt.md"),
    output_model=IntakeOutput,
    allowed_tools=frozenset({"parse_pdf_text", "validate_invoice_schema", "get_requisition"}),
    max_iterations=5,
    max_tool_calls=4,
)

# The same Intake agent in WF2 mode: it reads a submitted requisition (no document parsing).
REQUISITION_SPEC = AgentSpec(
    name="intake",
    prompt_path=Path(__file__).with_name("prompt.md"),
    output_model=RequisitionIntakeOutput,
    allowed_tools=frozenset({"get_requisition"}),
    max_iterations=3,
    max_tool_calls=2,
)
