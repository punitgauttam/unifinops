"""PostgreSQL repository: the runtime source of truth. ORM queries with bound parameters only."""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, TypeVar

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.db import models as m
from backend.domain.models import (
    BudgetPosition,
    FundRec,
    GrnRec,
    InvoiceData,
    InvoiceLineData,
    InvoiceRec,
    LedgerEntryRec,
    PoLineRec,
    PoRec,
    RequisitionRec,
    VendorRec,
)

T = TypeVar("T")
# Reference tables that no workflow writes (runtime writes go only to workflow_runs, approvals,
# audit_events, invoices/invoice_lines and stored_documents). Reads of these may be memoized for
# the lifetime of one repository, which is one request or one job. Invoice reads are never
# memoized: WF1 writes the uploaded invoice and the duplicate check must see it.
MEMOIZED = frozenset({
    "get_vendor", "get_fund", "list_funds", "get_po", "get_grn_for_po", "get_budget_position",
    "list_ledger_entries", "list_open_pos", "get_requisition", "list_requisitions_by_vendor",
})  # fmt: skip


@lru_cache(maxsize=8)
def _as_of_from(meta_path: Path) -> dt.date:
    return dt.date.fromisoformat(json.loads(meta_path.read_text("utf-8"))["as_of"])


def _copy(value: Any) -> Any:
    if isinstance(value, list):
        return [_copy(v) for v in value]
    copier = getattr(value, "model_copy", None)
    return copier(deep=True) if copier else value


def _fund(f: m.Fund) -> FundRec:
    return FundRec(
        id=f.id,
        name=f.name,
        category=f.category,
        department=f.department,
        owner_user_id=f.owner_user_id,
        federal=f.federal,
        restricted=f.restricted,
        allowed_expense_categories=list(f.allowed_expense_categories),
    )


def _req(r: m.Requisition) -> RequisitionRec:
    return RequisitionRec(
        id=r.id,
        department=r.department,
        fund_id=r.fund_id,
        vendor_id=r.vendor_id,
        description=r.description,
        expense_category=r.expense_category,
        amount=r.amount,
        quote_count=r.quote_count,
        sole_source_justification=r.sole_source_justification,
        cost_analysis_attached=r.cost_analysis_attached,
        requested_on=r.requested_on,
        requester_id=r.requester_id,
        status=r.status,
    )


class SqlRepository:
    """One instance per request or job. Reference reads are memoized for that lifetime only
    (MEMOIZED); callers get deep copies, so a caller can never alter another caller's view."""

    def __init__(self, session: Session, as_of: dt.date | None = None) -> None:
        self._s = session
        self._as_of = as_of or _as_of_from(get_settings().synthetic_data_dir / "meta.json")
        self._memo: dict[tuple[str, tuple[Any, ...]], Any] = {}
        self.memo_hits = 0

    def _cached(self, name: str, args: tuple[Any, ...], load: Callable[[], T]) -> T:
        if name not in MEMOIZED:
            raise ValueError(f"{name} is not a memoizable reference read")
        key = (name, args)
        if key in self._memo:
            self.memo_hits += 1
        else:
            self._memo[key] = load()
        result: T = _copy(self._memo[key])
        return result

    def as_of(self) -> dt.date:
        return self._as_of

    def get_vendor(self, vendor_id: str) -> VendorRec | None:
        return self._cached("get_vendor", (vendor_id,), lambda: self._load_get_vendor(vendor_id))

    def _load_get_vendor(self, vendor_id: str) -> VendorRec | None:
        v = self._s.get(m.Vendor, vendor_id)
        if v is None:
            return None
        return VendorRec(id=v.id, name=v.name, status=v.status, approved=v.approved,
                         onboarded_on=v.onboarded_on)  # fmt: skip

    def get_fund(self, fund_id: str) -> FundRec | None:
        return self._cached("get_fund", (fund_id,), lambda: self._load_get_fund(fund_id))

    def _load_get_fund(self, fund_id: str) -> FundRec | None:
        f = self._s.get(m.Fund, fund_id)
        return _fund(f) if f else None

    def list_funds(self) -> list[FundRec]:
        return self._cached("list_funds", (), lambda: self._load_list_funds())

    def _load_list_funds(self) -> list[FundRec]:
        return [_fund(f) for f in self._s.scalars(select(m.Fund).order_by(m.Fund.id))]

    def get_po(self, po_id: str) -> PoRec | None:
        return self._cached("get_po", (po_id,), lambda: self._load_get_po(po_id))

    def _load_get_po(self, po_id: str) -> PoRec | None:
        p = self._s.get(m.PurchaseOrder, po_id)
        if p is None:
            return None
        return PoRec(
            id=p.id,
            vendor_id=p.vendor_id,
            fund_id=p.fund_id,
            expense_category=p.expense_category,
            issued_on=p.issued_on,
            status=p.status,
            total_amount=p.total_amount,
            bid_reference=p.bid_reference,
            lines=[
                PoLineRec(
                    line_no=ln.line_no,
                    description=ln.description,
                    quantity=ln.quantity,
                    unit_price=ln.unit_price,
                )
                for ln in p.lines
            ],
        )

    def get_grn_for_po(self, po_id: str) -> GrnRec | None:
        return self._cached("get_grn_for_po", (po_id,), lambda: self._load_get_grn_for_po(po_id))

    def _load_get_grn_for_po(self, po_id: str) -> GrnRec | None:
        grns = list(self._s.scalars(select(m.Grn).where(m.Grn.po_id == po_id).order_by(m.Grn.id)))
        if not grns:
            return None
        received: dict[int, int] = {}
        for g in grns:
            for ln in g.lines:
                received[ln.po_line_no] = received.get(ln.po_line_no, 0) + ln.quantity_received
        return GrnRec(
            id=grns[0].id,
            po_id=po_id,
            received_on=max(g.received_on for g in grns),
            received_quantities=received,
        )

    def find_invoices_by_vendor(self, vendor_id: str) -> list[InvoiceRec]:
        rows = self._s.scalars(
            select(m.Invoice).where(m.Invoice.vendor_id == vendor_id).order_by(m.Invoice.id)
        )
        return [
            InvoiceRec(
                id=i.id,
                vendor_id=i.vendor_id,
                invoice_number=i.invoice_number,
                invoice_date=i.invoice_date,
                total=i.total,
                status=i.status,
            )
            for i in rows
        ]

    def get_invoice_data(self, invoice_id: str) -> InvoiceData | None:
        i = self._s.get(m.Invoice, invoice_id)
        if i is None:
            return None
        return InvoiceData(
            vendor_id=i.vendor_id,
            invoice_number=i.invoice_number,
            invoice_date=i.invoice_date,
            po_id=i.po_id,
            currency=i.currency,
            subtotal=i.subtotal,
            tax=i.tax,
            total=i.total,
            lines=[
                InvoiceLineData(line_no=ln.line_no, description=ln.description,
                                quantity=ln.quantity, unit_price=ln.unit_price, amount=ln.amount)
                for ln in i.lines
            ],
        )  # fmt: skip

    def get_budget_position(self, fund_id: str) -> BudgetPosition | None:
        return self._cached(
            "get_budget_position", (fund_id,), lambda: self._load_get_budget_position(fund_id)
        )

    def _load_get_budget_position(self, fund_id: str) -> BudgetPosition | None:
        b = self._s.scalar(select(m.Budget).where(m.Budget.fund_id == fund_id))
        if b is None:
            return None
        actual = self._s.scalar(
            select(func.coalesce(func.sum(m.LedgerEntry.amount), 0)).where(
                m.LedgerEntry.fund_id == fund_id,
                m.LedgerEntry.posted_on.between(b.fy_start, b.fy_end),
            )
        )
        commitments = self._s.scalar(
            select(func.coalesce(func.sum(m.PurchaseOrder.total_amount), 0)).where(
                m.PurchaseOrder.fund_id == fund_id, m.PurchaseOrder.status == "open"
            )
        )
        return BudgetPosition(
            fund_id=fund_id,
            fiscal_year=b.fiscal_year,
            fy_start=b.fy_start,
            fy_end=b.fy_end,
            budget=b.budget_amount,
            actual=Decimal(actual or 0),
            commitments=Decimal(commitments or 0),
        )

    def list_ledger_entries(
        self, fund_id: str, start: dt.date, end: dt.date
    ) -> list[LedgerEntryRec]:
        return self._cached(
            "list_ledger_entries",
            (fund_id, start, end),
            lambda: self._load_list_ledger_entries(fund_id, start, end),
        )

    def _load_list_ledger_entries(
        self, fund_id: str, start: dt.date, end: dt.date
    ) -> list[LedgerEntryRec]:
        rows = self._s.scalars(
            select(m.LedgerEntry)
            .where(m.LedgerEntry.fund_id == fund_id, m.LedgerEntry.posted_on.between(start, end))
            .order_by(m.LedgerEntry.posted_on, m.LedgerEntry.id)
        )
        return [
            LedgerEntryRec(
                id=e.id,
                fund_id=e.fund_id,
                posted_on=e.posted_on,
                amount=e.amount,
                expense_category=e.expense_category,
                description=e.description,
                source_ref=e.source_ref,
            )
            for e in rows
        ]

    def list_open_pos(self, fund_id: str) -> list[PoRec]:
        return self._cached("list_open_pos", (fund_id,), lambda: self._load_list_open_pos(fund_id))

    def _load_list_open_pos(self, fund_id: str) -> list[PoRec]:
        ids = self._s.scalars(
            select(m.PurchaseOrder.id)
            .where(m.PurchaseOrder.fund_id == fund_id, m.PurchaseOrder.status == "open")
            .order_by(m.PurchaseOrder.id)
        )
        return [po for po in (self.get_po(pid) for pid in list(ids)) if po is not None]

    def get_requisition(self, requisition_id: str) -> RequisitionRec | None:
        return self._cached(
            "get_requisition", (requisition_id,), lambda: self._load_get_requisition(requisition_id)
        )

    def _load_get_requisition(self, requisition_id: str) -> RequisitionRec | None:
        r = self._s.get(m.Requisition, requisition_id)
        return _req(r) if r else None

    def list_requisitions_by_vendor(self, vendor_id: str) -> list[RequisitionRec]:
        return self._cached(
            "list_requisitions_by_vendor",
            (vendor_id,),
            lambda: self._load_list_requisitions_by_vendor(vendor_id),
        )

    def _load_list_requisitions_by_vendor(self, vendor_id: str) -> list[RequisitionRec]:
        rows = self._s.scalars(
            select(m.Requisition)
            .where(m.Requisition.vendor_id == vendor_id)
            .order_by(m.Requisition.id)
        )
        return [_req(r) for r in rows]
