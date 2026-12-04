"""Tool registry. Tools are read-only or prepare-only. Permissions are enforced here and in
agents/base.py, never by prompt text."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from backend.audit import AuditSink
from backend.documents import DocumentStore
from backend.domain.findings import Finding, Outcome
from backend.domain.models import InvoiceData
from backend.repository.base import FinanceRepository
from backend.services.policy_config import PolicyConfig
from backend.store import WorkflowStore
from rag.retriever import Retriever

# No tool that could approve, pay, transfer money, or change bank details may ever be registered.
FORBIDDEN_NAME = re.compile(
    r"(^|_)(approve|approves|approved|pay|payment|payments|transfer|wire|bank|release|"
    r"disburse|refund|edit_vendor|update_vendor|change_vendor)(_|$)"
)


class ForbiddenToolError(ValueError):
    pass


@dataclass
class ToolContext:
    """What tools may touch. Facts that decide outcomes (the validated invoice, the deterministic
    outcome) come from here, never from model-supplied arguments."""

    correlation_id: str
    repo: FinanceRepository
    cfg: PolicyConfig
    audit: AuditSink
    subject_type: str | None = None
    subject_id: str | None = None
    workflow: str | None = None
    workflow_run_id: str | None = None
    retriever: Retriever | None = None
    store: WorkflowStore | None = None
    documents: DocumentStore | None = None
    invoice: InvoiceData | None = None
    deterministic_outcome: Outcome | None = None
    findings: list[Finding] = field(default_factory=list)
    required_role: str | None = None
    packet_base: dict[str, Any] = field(default_factory=dict)
    extras: dict[str, Any] = field(default_factory=dict)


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
