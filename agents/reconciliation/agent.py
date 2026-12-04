from __future__ import annotations

from pathlib import Path

from agents.base import AgentSpec
from agents.reconciliation.schema import ReconciliationOutput

SPEC = AgentSpec(
    name="reconciliation",
    prompt_path=Path(__file__).with_name("prompt.md"),
    output_model=ReconciliationOutput,
    allowed_tools=frozenset(
        {"get_vendor", "get_po", "get_grn", "find_duplicates", "run_three_way_match"}
    ),
    max_iterations=6,
    max_tool_calls=8,
)
