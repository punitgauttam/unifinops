"""Thin HTTP layer. Finance rules live in services; role checks happen here at the boundary."""

from __future__ import annotations

import datetime as dt
import hashlib
import time
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Header, HTTPException, Path, Query, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend import jobs
from backend.api.deps import SessionDep, UserDep, document_store, require_role, workflow_deps
from backend.audit import AuditRecord, SqlAuditSink
from backend.config import Settings, get_settings
from backend.db import models as m
from backend.observability import record_workflow, span
from backend.services import ops
from backend.services.approvals import ApprovalError, Decision, decide
from backend.store import ApprovalRec, SqlStore
from rag.embedder import get_embedder
from rag.retriever import SqlRetriever
from workflows.common import WorkflowResult
from workflows.wf1_invoice import run_wf1
from workflows.wf2_requisition import run_wf2
from workflows.wf3_funds import run_wf3

router = APIRouter()
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
SettingsDep = Annotated[Settings, Depends(get_settings)]
ACCEPTED: dict[int | str, dict[str, Any]] = {
    202: {"model": jobs.JobView, "description": "Queued (WORKFLOW_EXECUTION_MODE=queued)"}
}
JOB_VIEWERS = ("auditor", "finance_approver")


def _reuse(session: Session, key: str) -> WorkflowResult | None:
    existing = SqlStore(session).get_run_by_key(key)
    if existing is not None and existing.result:
        return WorkflowResult.model_validate({**existing.result, "reused": True})
    return None


def _enqueue(
    session: Session,
    settings: Settings,
    workflow: str,
    key: str,
    user_id: str,
    payload: dict[str, Any],
) -> JSONResponse:
    try:
        job, _ = jobs.enqueue(
            session,
            settings,
            workflow=workflow,
            idempotency_key=key,
            requested_by=user_id,
            payload=payload,
        )
    except jobs.QueueFull as exc:
        raise HTTPException(exc.status_code, exc.message, headers={"Retry-After": "5"}) from exc
    body = jobs.view(job)
    return JSONResponse(body.model_dump(mode="json"), status_code=202,
                        headers={"Location": body.status_url})  # fmt: skip


def _inline(workflow: str, run: Callable[[], WorkflowResult]) -> WorkflowResult:
    """Runs a workflow in the request and counts its outcome (error = raised, nothing stored)."""
    try:
        with span("workflow_total", workflow):
            result = run()
    except Exception:
        record_workflow(workflow, "inline", "error")
        raise
    record_workflow(workflow, "inline", "reused" if result.reused else result.outcome)
    return result


class DecisionIn(BaseModel):
    decision: Decision
    note: str | None = Field(default=None, max_length=1000)


@router.get("/me", tags=["auth"])
def me(user: UserDep) -> dict[str, str]:
    return {"id": user.id, "role": user.role}


@router.post("/wf1/invoices", tags=["workflows"], response_model=WorkflowResult, responses=ACCEPTED)
def upload_invoice(
    session: SessionDep,
    user: UserDep,
    settings: SettingsDep,
    file: Annotated[UploadFile, File()],
    idempotency_key: Annotated[str | None, Header(max_length=128)] = None,
) -> WorkflowResult | JSONResponse:
    require_role(user, "ap_officer")
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "file too large")
    if not data.startswith(b"%PDF"):
        raise HTTPException(415, "only PDF invoices are accepted")
    if settings.workflow_execution_mode == "queued":
        key = idempotency_key or f"wf1:{hashlib.sha256(data).hexdigest()}"
        reused = _reuse(session, key)
        if reused is not None:
            return reused
        document_id = document_store(session, settings).put(data)  # same transaction as the job
        return _enqueue(session, settings, "WF1", key, user.id, {"document_id": document_id})
    deps = workflow_deps(session, settings)
    return _inline("WF1", lambda: run_wf1(deps, data, user.id, idempotency_key))


@router.post(
    "/wf2/requisitions/{requisition_id}/check",
    tags=["workflows"],
    response_model=WorkflowResult,
    responses=ACCEPTED,
)
def check_requisition(
    session: SessionDep,
    user: UserDep,
    settings: SettingsDep,
    requisition_id: Annotated[str, Path(pattern=r"^SYN-REQ-[A-Z0-9]{1,12}$")],
    idempotency_key: Annotated[str | None, Header(max_length=128)] = None,
) -> WorkflowResult | JSONResponse:
    """Pre-PO check of a submitted requisition; the decision belongs to a procurement reviewer."""
    require_role(user, "dept_admin", "procurement_reviewer")
    deps = workflow_deps(session, settings)
    if deps.repo.get_requisition(requisition_id) is None:
        raise HTTPException(404, "requisition not found")
    if settings.workflow_execution_mode == "queued":
        key = idempotency_key or f"wf2:{requisition_id}"
        reused = _reuse(session, key)
        if reused is not None:
            return reused
        return _enqueue(session, settings, "WF2", key, user.id, {"requisition_id": requisition_id})
    return _inline("WF2", lambda: run_wf2(deps, requisition_id, user.id, idempotency_key))


@router.post("/wf3/scans", tags=["workflows"], response_model=WorkflowResult, responses=ACCEPTED)
def fund_scan(
    session: SessionDep,
    user: UserDep,
    settings: SettingsDep,
    idempotency_key: Annotated[str | None, Header(max_length=128)] = None,
) -> WorkflowResult | JSONResponse:
    """On-demand WF3 scan (the scheduled job runs the same code). Advisory only."""
    require_role(user, "fund_owner", "finance_approver")
    deps = workflow_deps(session, settings)
    if settings.workflow_execution_mode == "queued":
        key = idempotency_key or f"wf3:{deps.repo.as_of().isoformat()}"
        reused = _reuse(session, key)
        if reused is not None:
            return reused
        return _enqueue(session, settings, "WF3", key, user.id, {})
    return _inline("WF3", lambda: run_wf3(deps, user.id, idempotency_key=idempotency_key))


@router.get("/jobs/{job_id}", tags=["workflows"])
def get_job(job_id: str, session: SessionDep, user: UserDep) -> jobs.JobView:
    """Status of a queued workflow: the requester, an auditor or a finance approver may read it.
    When it has succeeded, `result_url` points to the finished run."""
    job = jobs.get_job(session, job_id)
    if job is None or (job.requested_by != user.id and user.role not in JOB_VIEWERS):
        raise HTTPException(404, "job not found")
    return jobs.view(job)


@router.get("/runs", tags=["workflows"])
def list_runs(
    session: SessionDep,
    user: UserDep,
    workflow: Annotated[str | None, Query(pattern=r"^WF[123]$")] = None,
    subject_type: Annotated[str | None, Query(max_length=24)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> list[dict[str, Any]]:
    """Recent runs, newest first (summaries; full results via /runs/{id})."""
    return ops.recent_runs(session, workflow, subject_type, limit)


@router.get("/runs/{run_id}", tags=["workflows"])
def get_run(run_id: str, session: SessionDep, user: UserDep) -> dict[str, Any]:
    run = SqlStore(session).get_run(run_id)
    row = session.get(m.WorkflowRun, run_id)
    if run is None or row is None:
        raise HTTPException(404, "run not found")
    return {**run.model_dump(mode="json"), "execution": ops.run_execution(session, row)}


@router.get("/ops/summary", tags=["operations"])
def ops_summary(session: SessionDep, user: UserDep, settings: SettingsDep) -> ops.OpsSummary:
    """Aggregate counts and recent workflow latency for the dashboard (no record content)."""
    return ops.summary(session, settings.workflow_execution_mode)


class KnowledgeHit(BaseModel):
    chunk_id: str
    doc_title: str
    source_url: str
    page: int | None
    section: str | None
    retrieved_on: str
    synthetic: bool
    score: float
    vector_rank: int | None
    text_rank: int | None
    excerpt: str


class KnowledgeSearch(BaseModel):
    query: str
    retrieval_ms: float
    embedder: str
    hits: list[KnowledgeHit]
    notice: str = (
        "Retrieval only: these are the stored reference chunks the Policy agent can cite. No answer "
        "is generated here; deterministic rules decide pass/fail inside the workflows."
    )


@router.get("/knowledge/search", tags=["knowledge"])
def knowledge_search(
    session: SessionDep,
    user: UserDep,
    q: Annotated[str, Query(min_length=3, max_length=300)],
    k: Annotated[int, Query(ge=1, le=10)] = 5,
) -> KnowledgeSearch:
    """Hybrid retrieval (pgvector + PostgreSQL full-text, RRF) over the public reference chunks."""
    embedder = get_embedder()
    started = time.perf_counter()
    hits = SqlRetriever(session, embedder).search(q, k)
    elapsed = (time.perf_counter() - started) * 1000
    return KnowledgeSearch(
        query=q, retrieval_ms=round(elapsed, 2), embedder=embedder.name,
        hits=[KnowledgeHit(chunk_id=h.chunk.chunk_id, doc_title=h.chunk.doc_title,
                           source_url=h.chunk.source_url, page=h.chunk.page,
                           section=h.chunk.section, retrieved_on=h.chunk.retrieved_on,
                           synthetic=h.chunk.synthetic, score=round(h.score, 6),
                           vector_rank=h.vector_rank, text_rank=h.text_rank,
                           excerpt=h.chunk.text[:600]) for h in hits],
    )  # fmt: skip


@router.get("/approvals", tags=["approvals"])
def list_approvals(
    session: SessionDep,
    user: UserDep,
    status: Annotated[str | None, Query(pattern=r"^(pending|approved|rejected)$")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> list[ApprovalRec]:
    """Newest first, paged (each request carries its full evidence packet)."""
    return SqlStore(session).list_approvals(status, limit=limit, offset=offset)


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
    with span("approval_persist"):
        store.record_decision(updated)
        _record_decision(audit, run.correlation_id if run else approval.workflow_run_id,
                         user, approval, body, updated)  # fmt: skip
    return updated


def _record_decision(
    audit: SqlAuditSink,
    correlation_id: str,
    user: Any,
    approval: ApprovalRec,
    body: DecisionIn,
    updated: ApprovalRec,
) -> None:
    audit.record(
        AuditRecord(
            correlation_id=correlation_id,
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
