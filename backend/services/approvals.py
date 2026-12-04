"""Human approval decisions. Eligibility and authorization are decided here, in code: an LLM has no
path to this function. Approving a request means "approved for payment processing outside this
system"; nothing here releases money."""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import BaseModel

from backend.store import ApprovalRec

Decision = Literal["approve", "reject"]


class ApprovalError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


class Actor(BaseModel):
    id: str
    role: str


def decide(
    approval: ApprovalRec, actor: Actor, decision: Decision, note: str | None, now: dt.datetime
) -> ApprovalRec:
    if actor.role != approval.required_role:
        raise ApprovalError(
            403, f"role '{actor.role}' cannot decide; requires '{approval.required_role}'"
        )
    assigned = approval.packet.get("assigned_user_id")
    if assigned and actor.id != assigned:
        raise ApprovalError(403, f"this request is assigned to {assigned}")
    if approval.status != "pending":
        raise ApprovalError(409, f"approval already {approval.status}")
    if decision == "approve" and approval.recommendation != "ready_for_human_review":
        raise ApprovalError(
            409, f"not eligible for approval: recommendation is '{approval.recommendation}'"
        )
    return approval.model_copy(
        update={
            "status": "approved" if decision == "approve" else "rejected",
            "decided_by": actor.id,
            "decided_role": actor.role,
            "decided_at": now,
            "decision_note": (note or "")[:1000] or None,
        }
    )
