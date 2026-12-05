"""State-creating operations for workflows: runs, uploaded invoice records, approval requests.

Idempotency keys make retries safe. Approval *decisions* are not here; they live in the API layer
and require an authenticated human with the right role."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db import models as m
from backend.domain.models import InvoiceData

ApprovalStatus = Literal["pending", "approved", "rejected"]


class RunRec(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    workflow: str
    subject_type: str
    subject_id: str
    idempotency_key: str
    correlation_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    state: str = "received"
    outcome: str | None = None
    result: dict[str, Any] = Field(default_factory=dict)


class ApprovalRec(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    workflow_run_id: str
    subject_type: str
    subject_id: str
    recommendation: str
    required_role: str
    packet: dict[str, Any]
    status: ApprovalStatus = "pending"
    idempotency_key: str
    decided_by: str | None = None
    decided_role: str | None = None
    decided_at: dt.datetime | None = None
    decision_note: str | None = None


class WorkflowStore(Protocol):
    def get_run_by_key(self, idempotency_key: str) -> RunRec | None: ...
    def get_run(self, run_id: str) -> RunRec | None: ...
    def list_runs(self, workflow: str | None = None, subject_type: str | None = None,
                  limit: int = 20) -> list[RunRec]: ...  # fmt: skip
    def save_run(self, run: RunRec) -> None: ...
    def save_uploaded_invoice(
        self, invoice_id: str, invoice: InvoiceData, pdf_sha256: str
    ) -> None: ...
    def create_approval(self, approval: ApprovalRec) -> ApprovalRec: ...
    def get_approval(self, approval_id: str) -> ApprovalRec | None: ...
    def list_approvals(
        self, status: str | None = None, limit: int | None = None, offset: int = 0
    ) -> list[ApprovalRec]: ...
    def record_decision(self, approval: ApprovalRec) -> None: ...
    def set_pending_recommendation(
        self, approval_id: str, recommendation: str, packet: dict[str, Any]
    ) -> ApprovalRec: ...


class InMemoryStore:
    def __init__(self) -> None:
        self.runs: dict[str, RunRec] = {}
        self.invoices: dict[str, tuple[InvoiceData, str]] = {}
        self.approvals: dict[str, ApprovalRec] = {}

    def get_run_by_key(self, idempotency_key: str) -> RunRec | None:
        return next((r for r in self.runs.values() if r.idempotency_key == idempotency_key), None)

    def get_run(self, run_id: str) -> RunRec | None:
        return self.runs.get(run_id)

    def list_runs(
        self, workflow: str | None = None, subject_type: str | None = None, limit: int = 20
    ) -> list[RunRec]:
        rows = [r for r in reversed(list(self.runs.values()))
                if (workflow is None or r.workflow == workflow)
                and (subject_type is None or r.subject_type == subject_type)]  # fmt: skip
        return rows[:limit]

    def save_run(self, run: RunRec) -> None:
        self.runs[run.id] = run.model_copy(deep=True)

    def save_uploaded_invoice(self, invoice_id: str, invoice: InvoiceData, pdf_sha256: str) -> None:
        self.invoices[invoice_id] = (invoice, pdf_sha256)

    def create_approval(self, approval: ApprovalRec) -> ApprovalRec:
        existing = next(
            (a for a in self.approvals.values() if a.idempotency_key == approval.idempotency_key),
            None,
        )
        if existing:
            return existing
        self.approvals[approval.id] = approval
        return approval

    def get_approval(self, approval_id: str) -> ApprovalRec | None:
        return self.approvals.get(approval_id)

    def list_approvals(
        self, status: str | None = None, limit: int | None = None, offset: int = 0
    ) -> list[ApprovalRec]:
        rows = [a for a in self.approvals.values() if status is None or a.status == status]
        return rows[offset : None if limit is None else offset + limit]

    def record_decision(self, approval: ApprovalRec) -> None:
        self.approvals[approval.id] = approval

    def set_pending_recommendation(
        self, approval_id: str, recommendation: str, packet: dict[str, Any]
    ) -> ApprovalRec:
        current = self.approvals[approval_id]
        if current.status != "pending":
            raise ValueError(f"approval {approval_id} is already {current.status}")
        updated = current.model_copy(update={"recommendation": recommendation, "packet": packet})
        self.approvals[approval_id] = updated
        return updated


def _approval(row: m.Approval) -> ApprovalRec:
    return ApprovalRec(
        id=row.id,
        workflow_run_id=row.workflow_run_id,
        subject_type=row.subject_type,
        subject_id=row.subject_id,
        recommendation=row.recommendation,
        required_role=row.required_role,
        packet=row.packet,
        status=row.status,  # type: ignore[arg-type]
        idempotency_key=row.idempotency_key,
        decided_by=row.decided_by,
        decided_role=row.decided_role,
        decided_at=row.decided_at,
        decision_note=row.decision_note,
    )


def _run(row: m.WorkflowRun) -> RunRec:
    return RunRec(
        id=row.id,
        workflow=row.workflow,
        subject_type=row.subject_type,
        subject_id=row.subject_id,
        idempotency_key=row.idempotency_key,
        correlation_id=row.correlation_id,
        state=row.state,
        outcome=row.outcome,
        result=row.result,
    )


class SqlStore:
    """Writes in the caller's transaction; the API commits once per request."""

    def __init__(self, session: Session) -> None:
        self._s = session

    def get_run_by_key(self, idempotency_key: str) -> RunRec | None:
        row = self._s.scalar(
            select(m.WorkflowRun).where(m.WorkflowRun.idempotency_key == idempotency_key)
        )
        return _run(row) if row else None

    def get_run(self, run_id: str) -> RunRec | None:
        row = self._s.get(m.WorkflowRun, run_id)
        return _run(row) if row else None

    def list_runs(
        self, workflow: str | None = None, subject_type: str | None = None, limit: int = 20
    ) -> list[RunRec]:
        query = select(m.WorkflowRun).order_by(m.WorkflowRun.created_at.desc()).limit(limit)
        if workflow:
            query = query.where(m.WorkflowRun.workflow == workflow)
        if subject_type:
            query = query.where(m.WorkflowRun.subject_type == subject_type)
        return [_run(r) for r in self._s.scalars(query)]

    def save_run(self, run: RunRec) -> None:
        row = self._s.get(m.WorkflowRun, run.id)
        if row is None:
            self._s.add(m.WorkflowRun(**run.model_dump()))
        else:
            row.state, row.outcome, row.result = run.state, run.outcome, run.result
        self._s.flush()

    def save_uploaded_invoice(self, invoice_id: str, invoice: InvoiceData, pdf_sha256: str) -> None:
        if self._s.get(m.Invoice, invoice_id) is not None:
            return
        self._s.add(
            m.Invoice(
                id=invoice_id,
                vendor_id=invoice.vendor_id
                if invoice.vendor_id and self._s.get(m.Vendor, invoice.vendor_id)
                else None,
                invoice_number=invoice.invoice_number,
                invoice_date=invoice.invoice_date,
                po_id=invoice.po_id
                if invoice.po_id and self._s.get(m.PurchaseOrder, invoice.po_id)
                else None,
                currency=invoice.currency or "UNK",
                subtotal=invoice.subtotal,
                tax=invoice.tax,
                total=invoice.total,
                status="under_review",
                source="upload",
                pdf_sha256=pdf_sha256,
                lines=[
                    m.InvoiceLine(
                        line_no=ln.line_no,
                        description=ln.description,
                        quantity=ln.quantity,
                        unit_price=ln.unit_price,
                        amount=ln.amount,
                    )
                    for ln in invoice.lines
                ],
            )
        )
        self._s.flush()

    def create_approval(self, approval: ApprovalRec) -> ApprovalRec:
        row = self._s.scalar(
            select(m.Approval).where(m.Approval.idempotency_key == approval.idempotency_key)
        )
        if row is not None:
            return _approval(row)
        self._s.add(m.Approval(**approval.model_dump()))
        self._s.flush()
        return approval

    def get_approval(self, approval_id: str) -> ApprovalRec | None:
        row = self._s.get(m.Approval, approval_id)
        return _approval(row) if row else None

    def list_approvals(
        self, status: str | None = None, limit: int | None = None, offset: int = 0
    ) -> list[ApprovalRec]:
        query = select(m.Approval).order_by(m.Approval.requested_at.desc(), m.Approval.id)
        if status:
            query = query.where(m.Approval.status == status)
        if limit is not None:
            query = query.limit(limit).offset(offset)
        return [_approval(r) for r in self._s.scalars(query)]

    def record_decision(self, approval: ApprovalRec) -> None:
        row = self._s.get(m.Approval, approval.id)
        if row is None:
            raise KeyError(approval.id)
        row.status = approval.status
        row.decided_by = approval.decided_by
        row.decided_role = approval.decided_role
        row.decided_at = approval.decided_at
        row.decision_note = approval.decision_note
        self._s.flush()

    def set_pending_recommendation(
        self, approval_id: str, recommendation: str, packet: dict[str, Any]
    ) -> ApprovalRec:
        row = self._s.get(m.Approval, approval_id)
        if row is None:
            raise KeyError(approval_id)
        if row.status != "pending":
            raise ValueError(f"approval {approval_id} is already {row.status}")
        row.recommendation = recommendation
        row.packet = packet
        self._s.flush()
        return _approval(row)
