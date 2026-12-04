"""LLM client protocol, a LiteLLM provider adapter, and a scripted mock for tests and offline demo.

LiteLLM is used only as a transport to a provider. The tool loop lives in agents/base.py.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Sequence
from typing import Any, Protocol

from pydantic import BaseModel, Field

Message = dict[str, Any]


class ToolCall(BaseModel):
    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class LLMResponse(BaseModel):
    content: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)


class LLMClient(Protocol):
    @property
    def model_name(self) -> str: ...

    def complete(
        self, messages: Sequence[Message], tools: Sequence[dict[str, Any]]
    ) -> LLMResponse: ...


class LiteLLMClient:
    """Live provider adapter. Configured only by environment variables; never used in CI."""

    def __init__(
        self,
        model: str | None = None,
        completion: Callable[..., Any] | None = None,
        timeout_s: float | None = None,
    ) -> None:
        self._model = model or os.environ.get("LLM_MODEL", "")
        if not self._model:
            raise RuntimeError("LLM_MODEL is not set; use the mocked LLM or configure a provider")
        self._timeout = timeout_s or float(os.environ.get("LLM_TIMEOUT_SECONDS", "45"))
        if completion is None:
            import litellm

            completion = litellm.completion
        self._completion = completion

    @property
    def model_name(self) -> str:
        return self._model

    def complete(self, messages: Sequence[Message], tools: Sequence[dict[str, Any]]) -> LLMResponse:
        kwargs: dict[str, Any] = {
            "model": self._model,
            "messages": list(messages),
            "temperature": float(os.environ.get("LLM_TEMPERATURE", "0")),
            "timeout": self._timeout,
        }
        if tools:
            kwargs["tools"] = list(tools)
        if os.environ.get("LLM_API_BASE"):
            kwargs["api_base"] = os.environ["LLM_API_BASE"]
        raw = self._completion(**kwargs)
        message = raw["choices"][0]["message"]
        calls = []
        for tc in message.get("tool_calls") or []:
            fn = tc["function"]
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {"__unparseable__": fn.get("arguments")}
            calls.append(
                ToolCall(
                    id=tc["id"], name=fn["name"], arguments=args if isinstance(args, dict) else {}
                )
            )
        return LLMResponse(content=message.get("content"), tool_calls=calls)


Policy = Callable[[Sequence[Message], Sequence[dict[str, Any]]], LLMResponse]


class ScriptedLLM:
    """Deterministic stand-in for an LLM. Either replays a fixed list of responses or delegates to
    a policy function that inspects the conversation. Records every request it receives."""

    def __init__(
        self,
        responses: Sequence[LLMResponse] | None = None,
        policy: Policy | None = None,
        model: str = "mock-llm-v1",
    ) -> None:
        if (responses is None) == (policy is None):
            raise ValueError("give exactly one of responses or policy")
        self._responses = list(responses or [])
        self._policy = policy
        self._model = model
        self.requests: list[tuple[list[Message], list[dict[str, Any]]]] = []

    @property
    def model_name(self) -> str:
        return self._model

    def complete(self, messages: Sequence[Message], tools: Sequence[dict[str, Any]]) -> LLMResponse:
        self.requests.append((list(messages), list(tools)))
        if self._policy is not None:
            return self._policy(messages, tools)
        if not self._responses:
            return LLMResponse(content="")
        return self._responses.pop(0)
