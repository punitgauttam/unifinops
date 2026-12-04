"""Audit sinks. Every material event (LLM turn, tool call, rejection, outcome, human decision)
is recorded with a correlation ID. The PostgreSQL table is append-only."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Protocol

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.db import models as m


class AuditRecord(BaseModel):
    correlation_id: str
    actor: str
    actor_type: str
    action: str
    subject_type: str | None = None
    subject_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    evidence_refs: list[str] = Field(default_factory=list)
    model_version: str | None = None
    prompt_sha256: str | None = None
    config_sha256: str | None = None


class AuditSink(Protocol):
    def record(self, event: AuditRecord) -> None: ...


class InMemoryAuditSink:
    def __init__(self) -> None:
        self.events: list[AuditRecord] = []

    def record(self, event: AuditRecord) -> None:
        self.events.append(event)

    def actions(self) -> list[str]:
        return [e.action for e in self.events]


class SqlAuditSink:
    """Writes in the caller's transaction so audit rows commit or roll back with the work."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def record(self, event: AuditRecord) -> None:
        self._session.add(m.AuditEvent(**event.model_dump()))
        self._session.flush()


def sha256_json(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()
