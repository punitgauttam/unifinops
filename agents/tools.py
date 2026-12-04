"""Tool registry. Tools are read-only or prepare-only. Permissions are enforced here and in
agents/base.py, never by prompt text."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from backend.audit import AuditSink
from backend.repository.base import FinanceRepository
from backend.services.policy_config import PolicyConfig

# No tool that could approve, pay, transfer money, or change bank details may ever be registered.
FORBIDDEN_NAME = re.compile(
    r"(^|_)(approve|approves|approved|pay|payment|payments|transfer|wire|bank|release|"
    r"disburse|refund|edit_vendor|update_vendor|change_vendor)(_|$)"
)


class ForbiddenToolError(ValueError):
    pass


@dataclass
class ToolContext:
    correlation_id: str
    repo: FinanceRepository
    cfg: PolicyConfig
    audit: AuditSink
    subject_type: str | None = None
    subject_id: str | None = None
    workflow_run_id: str | None = None
    extras: dict[str, Any] | None = None


ToolFunc = Callable[[ToolContext, Any], BaseModel | dict[str, Any] | list[Any]]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_model: type[BaseModel]
    func: ToolFunc
    creates_state: bool = False

    def schema(self) -> dict[str, Any]:
        params = self.input_model.model_json_schema()
        params.pop("title", None)
        return {
            "type": "function",
            "function": {"name": self.name, "description": self.description, "parameters": params},
        }


class ToolRegistry:
    def __init__(self, tools: Iterable[Tool] = ()) -> None:
        self._tools: dict[str, Tool] = {}
        for tool in tools:
            self.register(tool)

    def register(self, tool: Tool) -> None:
        if FORBIDDEN_NAME.search(tool.name):
            raise ForbiddenToolError(f"tool '{tool.name}' would approve, pay, or edit bank data")
        if tool.name in self._tools:
            raise ValueError(f"tool '{tool.name}' already registered")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def names(self) -> frozenset[str]:
        return frozenset(self._tools)

    def schemas(self, allowed: Iterable[str]) -> list[dict[str, Any]]:
        return [self._tools[n].schema() for n in sorted(allowed) if n in self._tools]
