from __future__ import annotations

from pathlib import Path

from agents.base import AgentSpec
from agents.briefing.schema import BriefingOutput

SPEC = AgentSpec(
    name="briefing",
    prompt_path=Path(__file__).with_name("prompt.md"),
    output_model=BriefingOutput,
    allowed_tools=frozenset({"create_approval_request"}),
    max_iterations=3,
    max_tool_calls=2,
)
