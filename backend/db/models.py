"""SQLAlchemy models. PostgreSQL is the source of truth for every operational fact.

All operational rows are synthetic and carry ``synthetic=True``.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

MONEY = Numeric(14, 2)


class Base(DeclarativeBase):
    type_annotation_map = {
        Decimal: MONEY,
        dict[str, Any]: JSONB,
        list[str]: JSONB,
        list[Any]: JSONB,
    }


def _synthetic() -> Mapped[bool]:
    return mapped_column(Boolean, nullable=False, default=True, server_default="true")


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(40))
    token_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    synthetic: Mapped[bool] = _synthetic()


class Vendor(Base):
    __tablename__ = "vendors"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    status: Mapped[str] = mapped_column(String(16))
    approved: Mapped[bool] = mapped_column(Boolean)
    small_business: Mapped[bool] = mapped_column(Boolean)
    onboarded_on: Mapped[dt.date] = mapped_column(Date)
    synthetic: Mapped[bool] = _synthetic()


class Fund(Base):
    __tablename__ = "funds"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    category: Mapped[str] = mapped_column(String(40))
    department: Mapped[str] = mapped_column(String(80))
    owner_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    federal: Mapped[bool] = mapped_column(Boolean)
    restricted: Mapped[bool] = mapped_column(Boolean)
    allowed_expense_categories: Mapped[list[str]]
    synthetic: Mapped[bool] = _synthetic()


class Budget(Base):
    __tablename__ = "budgets"
    __table_args__ = (UniqueConstraint("fund_id", "fiscal_year"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    fund_id: Mapped[str] = mapped_column(ForeignKey("funds.id"))
    fiscal_year: Mapped[str] = mapped_column(String(9))
    fy_start: Mapped[dt.date] = mapped_column(Date)
    fy_end: Mapped[dt.date] = mapped_column(Date)
    budget_amount: Mapped[Decimal]
    synthetic: Mapped[bool] = _synthetic()


class LedgerEntry(Base):
    __tablename__ = "ledger_entries"
    __table_args__ = (Index("ix_ledger_fund_posted", "fund_id", "posted_on"),)

    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    fund_id: Mapped[str] = mapped_column(ForeignKey("funds.id"))
    posted_on: Mapped[dt.date] = mapped_column(Date)
    amount: Mapped[Decimal]
    expense_category: Mapped[str] = mapped_column(String(40))
    description: Mapped[str] = mapped_column(String(200))
    source_ref: Mapped[str | None] = mapped_column(String(40))
    synthetic: Mapped[bool] = _synthetic()


class Requisition(Base):
    __tablename__ = "requisitions"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    department: Mapped[str] = mapped_column(String(80))
    fund_id: Mapped[str] = mapped_column(ForeignKey("funds.id"))
    vendor_id: Mapped[str] = mapped_column(ForeignKey("vendors.id"))
    description: Mapped[str] = mapped_column(Text)
    expense_category: Mapped[str] = mapped_column(String(40))
    amount: Mapped[Decimal]
    quote_count: Mapped[int] = mapped_column(Integer)
    sole_source_justification: Mapped[str | None] = mapped_column(Text)
    cost_analysis_attached: Mapped[bool] = mapped_column(Boolean)
    requested_on: Mapped[dt.date] = mapped_column(Date)
    requester_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(20))
    synthetic: Mapped[bool] = _synthetic()


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    vendor_id: Mapped[str] = mapped_column(ForeignKey("vendors.id"))
    fund_id: Mapped[str] = mapped_column(ForeignKey("funds.id"))
    requisition_id: Mapped[str | None] = mapped_column(ForeignKey("requisitions.id"))
    expense_category: Mapped[str] = mapped_column(String(40))
    issued_on: Mapped[dt.date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16))
    total_amount: Mapped[Decimal]
    bid_reference: Mapped[str | None] = mapped_column(String(40))
    synthetic: Mapped[bool] = _synthetic()

    lines: Mapped[list[PoLine]] = relationship(order_by="PoLine.line_no")


class PoLine(Base):
    __tablename__ = "po_lines"
    __table_args__ = (UniqueConstraint("po_id", "line_no"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    po_id: Mapped[str] = mapped_column(ForeignKey("purchase_orders.id"))
    line_no: Mapped[int] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(String(200))
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[Decimal]


class Grn(Base):
    __tablename__ = "grns"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    po_id: Mapped[str] = mapped_column(ForeignKey("purchase_orders.id"), index=True)
    received_on: Mapped[dt.date] = mapped_column(Date)
    synthetic: Mapped[bool] = _synthetic()

    lines: Mapped[list[GrnLine]] = relationship(order_by="GrnLine.po_line_no")


class GrnLine(Base):
    __tablename__ = "grn_lines"
    __table_args__ = (UniqueConstraint("grn_id", "po_line_no"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    grn_id: Mapped[str] = mapped_column(ForeignKey("grns.id"))
    po_line_no: Mapped[int] = mapped_column(Integer)
    quantity_received: Mapped[int] = mapped_column(Integer)


class Invoice(Base):
    """An invoice record. No uniqueness on (vendor, number): duplicates must be storable so the
    duplicate check can find them; detection is a service, not a constraint."""

    __tablename__ = "invoices"
    __table_args__ = (Index("ix_invoice_vendor_number", "vendor_id", "invoice_number"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    vendor_id: Mapped[str | None] = mapped_column(ForeignKey("vendors.id"))
    invoice_number: Mapped[str | None] = mapped_column(String(40))
    invoice_date: Mapped[dt.date | None] = mapped_column(Date)
    po_id: Mapped[str | None] = mapped_column(ForeignKey("purchase_orders.id"))
    currency: Mapped[str] = mapped_column(String(3))
    subtotal: Mapped[Decimal | None]
    tax: Mapped[Decimal | None]
    total: Mapped[Decimal | None]
    status: Mapped[str] = mapped_column(String(32))
    source: Mapped[str] = mapped_column(String(16))
    pdf_sha256: Mapped[str | None] = mapped_column(String(64))
    synthetic: Mapped[bool] = _synthetic()

    lines: Mapped[list[InvoiceLine]] = relationship(order_by="InvoiceLine.line_no")


class InvoiceLine(Base):
    __tablename__ = "invoice_lines"
    __table_args__ = (UniqueConstraint("invoice_id", "line_no"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invoice_id: Mapped[str] = mapped_column(ForeignKey("invoices.id"))
    line_no: Mapped[int] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(String(200))
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[Decimal]
    amount: Mapped[Decimal]


class WorkflowRun(Base):
    __tablename__ = "workflow_runs"
    # Run lists are newest-first (GET /runs, dashboard); see reports/performance/raw/explain_*.txt.
    __table_args__ = (Index("ix_workflow_runs_created_at", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workflow: Mapped[str] = mapped_column(String(8))
    subject_type: Mapped[str] = mapped_column(String(24))
    subject_id: Mapped[str] = mapped_column(String(40))
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True)
    correlation_id: Mapped[str] = mapped_column(String(36))
    state: Mapped[str] = mapped_column(String(32))
    outcome: Mapped[str | None] = mapped_column(String(32))
    result: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Approval(Base):
    """A request for a human decision. Agents can only create these; deciding is an API action by
    an authenticated user with the right role."""

    __tablename__ = "approvals"
    __table_args__ = (Index("ix_approvals_status_requested_at", "status", "requested_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workflow_run_id: Mapped[str] = mapped_column(ForeignKey("workflow_runs.id"))
    subject_type: Mapped[str] = mapped_column(String(24))
    subject_id: Mapped[str] = mapped_column(String(40))
    recommendation: Mapped[str] = mapped_column(String(32))
    required_role: Mapped[str] = mapped_column(String(40))
    packet: Mapped[dict[str, Any]]
    status: Mapped[str] = mapped_column(String(16))
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True)
    requested_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    decided_by: Mapped[str | None] = mapped_column(String(20))
    decided_role: Mapped[str | None] = mapped_column(String(40))
    decided_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(Text)
    synthetic: Mapped[bool] = _synthetic()


class WorkflowJob(Base):
    """Durable queue entry (transactional outbox): committed in the same transaction as the request
    that created it, claimed by workers with FOR UPDATE SKIP LOCKED. The workflow's own run,
    approval and audit rows are written by the worker in one transaction with the job's completion,
    so a crash mid-run leaves nothing half-written and the job is retried or dead-lettered."""

    __tablename__ = "workflow_jobs"
    __table_args__ = (
        Index("ix_workflow_jobs_claim", "status", "available_at"),
        Index("ix_workflow_jobs_requester", "requested_by", "status"),
        Index("ix_workflow_jobs_run_id", "run_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workflow: Mapped[str] = mapped_column(String(8))
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True)
    requested_by: Mapped[str] = mapped_column(String(20))
    payload: Mapped[dict[str, Any]]  # references only (document sha, requisition id); no content
    status: Mapped[str] = mapped_column(String(16))  # queued | running | succeeded | dead
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer)
    available_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    locked_by: Mapped[str | None] = mapped_column(String(64))
    lease_expires_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    run_id: Mapped[str | None] = mapped_column(String(36))
    last_error: Mapped[str | None] = mapped_column(String(80))  # exception type only
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    started_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    synthetic: Mapped[bool] = _synthetic()


class StoredDocument(Base):
    """Uploaded PDFs by SHA-256, shared by every API replica and worker (DOCUMENT_STORE=postgres).
    Content-addressed and immutable; written in the same transaction as the job that uses it."""

    __tablename__ = "stored_documents"

    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    content: Mapped[bytes] = mapped_column(LargeBinary)
    size_bytes: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    synthetic: Mapped[bool] = _synthetic()


class AuditEvent(Base):
    """Append-only. UPDATE and DELETE are rejected by a database trigger (see migration)."""

    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_subject", "subject_type", "subject_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    occurred_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    correlation_id: Mapped[str] = mapped_column(String(36), index=True)
    actor: Mapped[str] = mapped_column(String(60))
    actor_type: Mapped[str] = mapped_column(String(16))
    action: Mapped[str] = mapped_column(String(60))
    subject_type: Mapped[str | None] = mapped_column(String(24))
    subject_id: Mapped[str | None] = mapped_column(String(40))
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    evidence_refs: Mapped[list[str]] = mapped_column(default=list)
    model_version: Mapped[str | None] = mapped_column(String(80))
    prompt_sha256: Mapped[str | None] = mapped_column(String(64))
    config_sha256: Mapped[str | None] = mapped_column(String(64))
    synthetic: Mapped[bool] = _synthetic()


EMBEDDING_DIM = 512


class PolicyChunkRow(Base):
    """Public reference text (or a labelled synthetic test fixture) with provenance."""

    __tablename__ = "policy_chunks"
    __table_args__ = (
        Index("ix_policy_chunks_tsv", "tsv", postgresql_using="gin"),
        Index(
            "ix_policy_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    chunk_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    doc_id: Mapped[str] = mapped_column(String(60), index=True)
    doc_title: Mapped[str] = mapped_column(String(200))
    source_url: Mapped[str] = mapped_column(String(300))
    page: Mapped[int | None] = mapped_column(Integer)
    section: Mapped[str | None] = mapped_column(String(200))
    retrieved_on: Mapped[dt.date] = mapped_column(Date)
    text: Mapped[str] = mapped_column(Text)
    content_sha256: Mapped[str] = mapped_column(String(64))
    embedder: Mapped[str] = mapped_column(String(80))
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM))
    tsv: Mapped[str] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', text)", persisted=True)
    )
    synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
