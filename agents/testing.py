"""Helpers for agent and workflow tests: scenario access and LLM overrides."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from agents.llm import LLMClient, LLMResponse, Policy, ScriptedLLM
from agents.mock_policies import COOPERATIVE, MOCK_MODEL
from backend.config import get_settings


def scenario(sid: str) -> dict[str, Any]:
    data = json.loads((get_settings().synthetic_data_dir / "scenarios.json").read_text("utf-8"))
    found: dict[str, Any] = next(s for s in data if s["id"] == sid)
    return found


def scenario_pdf(sid: str) -> bytes:
    path: str = scenario(sid)["input"]["path"]
    return (get_settings().synthetic_data_dir / path).read_bytes()


def llm_with(overrides: dict[str, Policy]) -> Callable[[str], LLMClient]:
    """Cooperative mock for every agent except the overridden ones."""

    def factory(agent: str) -> LLMClient:
        return ScriptedLLM(policy=overrides.get(agent, COOPERATIVE[agent]), model=MOCK_MODEL)

    return factory


def wrap_final(policy: Policy, edit: Callable[[dict[str, Any]], dict[str, Any]]) -> Policy:
    """Run a cooperative policy but rewrite its final JSON answer (simulates a misbehaving model)."""

    def wrapped(messages: Any, tools: Any) -> LLMResponse:
        response = policy(messages, tools)
        if response.tool_calls or not response.content:
            return response
        return LLMResponse(content=json.dumps(edit(json.loads(response.content))))

    return wrapped
