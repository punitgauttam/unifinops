from __future__ import annotations

from pathlib import Path

from agents.base import AgentSpec
from agents.risk.schema import RiskOutput

SPEC = AgentSpec(
    name="risk",
    prompt_path=Path(__file__).with_name("prompt.md"),
    output_model=RiskOutput,
    allowed_tools=frozenset({"get_invoice_risk_score", "get_fund_anomalies"}),
    max_iterations=3,
    max_tool_calls=2,
)
