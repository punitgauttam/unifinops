from __future__ import annotations

from pathlib import Path

from agents.base import AgentSpec
from agents.budget.schema import BudgetOutput

SPEC = AgentSpec(
    name="budget",
    prompt_path=Path(__file__).with_name("prompt.md"),
    output_model=BudgetOutput,
    allowed_tools=frozenset(
        {"get_fund", "get_budget_position", "get_fund_variance", "get_fund_spend_breakdown"}
    ),
    max_iterations=5,
    max_tool_calls=4,
)
