"""Thin HTTP layer. Finance rules live in services; role checks happen here at the boundary."""

from __future__ import annotations

import datetime as dt
from typing import Annotated, Any

from fastapi import APIRouter, File, Header, HTTPException, Path, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select

from backend.api.deps import SessionDep, UserDep, require_role, workflow_deps
from backend.audit import AuditRecord, SqlAuditSink
from backend.db import models as m
from backend.services.approvals import ApprovalError, Decision, decide
from backend.store import ApprovalRec, SqlStore
from workflows.common import WorkflowResult
from workflows.wf1_invoice import run_wf1
from workflows.wf2_requisition import run_wf2
from workflows.wf3_funds import run_wf3

router = APIRouter()
MAX_UPLOAD_BYTES = 5 * 1024 * 1024


class DecisionIn(BaseModel):
    decision: Decision
    note: str | None = Field(default=None, max_length=1000)


@router.get("/me", tags=["auth"])
def me(user: UserDep) -> dict[str, str]:
    return {"id": user.id, "role": user.role}


@router.post("/wf1/invoices", tags=["workflows"])
def upload_invoice(
    session: SessionDep,
    user: UserDep,
    file: Annotated[UploadFile, File()],
    idempotency_key: Annotated[str | None, Header(max_length=128)] = None,
) -> WorkflowResult:
    require_role(user, "ap_officer")
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "file too large")
    if not data.startswith(b"%PDF"):
        raise HTTPException(415, "only PDF invoices are accepted")
    return run_wf1(workflow_deps(session), data, user.id, idempotency_key)


@router.post("/wf2/requisitions/{requisition_id}/check", tags=["workflows"])
def check_requisition(
    session: SessionDep,
    user: UserDep,
    requisition_id: Annotated[str, Path(pattern=r"^SYN-REQ-[A-Z0-9]{1,12}$")],
    idempotency_key: Annotated[str | None, Header(max_length=128)] = None,
) -> WorkflowResult:
    """Pre-PO check of a submitted requisition; the decision belongs to a procurement reviewer."""
    require_role(user, "dept_admin", "procurement_reviewer")
    deps = workflow_deps(session)
    if deps.repo.get_requisition(requisition_id) is None:
        raise HTTPException(404, "requisition not found")
    return run_wf2(deps, requisition_id, user.id, idempotency_key)


@router.post("/wf3/scans", tags=["workflows"])
def fund_scan(
    session: SessionDep,
    user: UserDep,
    idempotency_key: Annotated[str | None, Header(max_length=128)] = None,
) -> WorkflowResult:
    """On-demand WF3 scan (the scheduled job runs the same code). Advisory only."""
    require_role(user, "fund_owner", "finance_approver")
    return run_wf3(workflow_deps(session), user.id, idempotency_key=idempotency_key)


@router.get("/runs", tags=["workflows"])
def list_runs(
    session: SessionDep,
    user: UserDep,
    workflow: Annotated[str | None, Query(pattern=r"^WF[123]$")] = None,
    subject_type: Annotated[str | None, Query(max_length=24)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> list[dict[str, Any]]:
    """Recent runs, newest first (summaries; full results via /runs/{id})."""
    return [
        {"id": r.id, "workflow": r.workflow, "subject_type": r.subject_type,
         "subject_id": r.subject_id, "state": r.state, "outcome": r.outcome,
         "correlation_id": r.correlation_id}
        for r in SqlStore(session).list_runs(workflow, subject_type, limit)
    ]  # fmt: skip


@router.get("/runs/{run_id}", tags=["workflows"])
def get_run(run_id: str, session: SessionDep, user: UserDep) -> dict[str, Any]:
    run = SqlStore(session).get_run(run_id)
    if run is None:
        raise HTTPException(404, "run not found")
    return run.model_dump(mode="json")


@router.get("/approvals", tags=["approvals"])
def list_approvals(
    session: SessionDep, user: UserDep, status: str | None = None
) -> list[ApprovalRec]:
    return SqlStore(session).list_approvals(status)


@router.get("/approvals/{approval_id}", tags=["approvals"])
def get_approval(approval_id: str, session: SessionDep, user: UserDep) -> ApprovalRec:
    approval = SqlStore(session).get_approval(approval_id)
    if approval is None:
        raise HTTPException(404, "approval not found")
    return approval


@router.post("/approvals/{approval_id}/decision", tags=["approvals"])
def decide_approval(
    approval_id: str, body: DecisionIn, session: SessionDep, user: UserDep
) -> ApprovalRec:
    store = SqlStore(session)
    approval = store.get_approval(approval_id)
    if approval is None:
        raise HTTPException(404, "approval not found")
    run = store.get_run(approval.workflow_run_id)
    audit = SqlAuditSink(session)
    try:
        updated = decide(approval, user, body.decision, body.note, dt.datetime.now(dt.UTC))
    except ApprovalError as exc:
        audit.record(
            AuditRecord(
                correlation_id=run.correlation_id if run else approval.workflow_run_id,
                actor=f"user:{user.id}", actor_type="user", action="human_decision_refused",
                subject_type=approval.subject_type, subject_id=approval.subject_id,
                payload={"approval_id": approval.id, "decision": body.decision, "reason": exc.message},
            )
        )  # fmt: skip
        session.commit()
        raise HTTPException(exc.status_code, exc.message) from exc
    store.record_decision(updated)
    audit.record(
        AuditRecord(
            correlation_id=run.correlation_id if run else approval.workflow_run_id,
            actor=f"user:{user.id}",
            actor_type="user",
            action="human_decision",
            subject_type=approval.subject_type,
            subject_id=approval.subject_id,
            payload={
                "approval_id": approval.id,
                "decision": body.decision,
                "role": user.role,
                "agent_recommendation": approval.recommendation,
                "note": updated.decision_note,
            },
            evidence_refs=[f"approval:{approval.id}"],
        )
    )
    return updated


@router.get("/audit/{correlation_id}", tags=["audit"])
def audit_trail(correlation_id: str, session: SessionDep, user: UserDep) -> list[dict[str, Any]]:
    require_role(user, "auditor", "finance_approver", "ap_officer")
    rows = session.scalars(
        select(m.AuditEvent)
        .where(m.AuditEvent.correlation_id == correlation_id)
        .order_by(m.AuditEvent.id)
    )
    return [
        {
            "id": r.id,
            "occurred_at": r.occurred_at.isoformat(),
            "actor": r.actor,
            "actor_type": r.actor_type,
            "action": r.action,
            "payload": r.payload,
            "evidence_refs": r.evidence_refs,
            "model_version": r.model_version,
            "prompt_sha256": r.prompt_sha256,
            "config_sha256": r.config_sha256,
        }
        for r in rows
    ]
