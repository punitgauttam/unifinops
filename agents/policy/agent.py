from __future__ import annotations

from pathlib import Path

from agents.base import AgentSpec
from agents.policy.schema import PolicyOutput

SPEC = AgentSpec(
    name="policy",
    prompt_path=Path(__file__).with_name("prompt.md"),
    output_model=PolicyOutput,
    allowed_tools=frozenset(
        {"search_policy", "check_bid_threshold", "check_split_purchase", "check_fund_restriction"}
    ),
    max_iterations=6,
    max_tool_calls=8,
)
