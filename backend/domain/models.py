"""Typed domain records passed between repositories, services, tools, and agents."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


class VendorRec(_Frozen):
    id: str
    name: str
    status: str
    approved: bool
    onboarded_on: dt.date | None = None


class FundRec(_Frozen):
    id: str
    name: str
    category: str
    department: str
    owner_user_id: str
    federal: bool
    restricted: bool
    allowed_expense_categories: list[str]


class PoLineRec(_Frozen):
    line_no: int
    description: str
    quantity: int
    unit_price: Decimal


class PoRec(_Frozen):
    id: str
    vendor_id: str
    fund_id: str
    expense_category: str
    issued_on: dt.date
    status: str
    total_amount: Decimal
    bid_reference: str | None
    lines: list[PoLineRec]


class GrnRec(_Frozen):
    """Goods received against one PO, summed over all its GRNs, keyed by PO line number."""

    id: str
    po_id: str
    received_on: dt.date
    received_quantities: dict[int, int]


class InvoiceLineData(_Frozen):
    line_no: int
    description: str
    quantity: int
    unit_price: Decimal
    amount: Decimal


class InvoiceData(_Frozen):
    """Invoice fields as extracted. Any field may be missing; missing is reported, never guessed."""

    vendor_id: str | None = None
    invoice_number: str | None = None
    invoice_date: dt.date | None = None
    po_id: str | None = None
    currency: str | None = None
    lines: list[InvoiceLineData] = []
    subtotal: Decimal | None = None
    tax: Decimal | None = None
    total: Decimal | None = None


class InvoiceRec(_Frozen):
    id: str
    vendor_id: str | None
    invoice_number: str | None
    invoice_date: dt.date | None
    total: Decimal | None
    status: str


class BudgetPosition(_Frozen):
    fund_id: str
    fiscal_year: str
    fy_start: dt.date
    fy_end: dt.date
    budget: Decimal
    actual: Decimal
    commitments: Decimal


class LedgerEntryRec(_Frozen):
    id: str
    fund_id: str
    posted_on: dt.date
    amount: Decimal
    expense_category: str
    description: str
    source_ref: str | None


class RequisitionRec(_Frozen):
    id: str
    department: str
    fund_id: str
    vendor_id: str
    description: str
    expense_category: str
    amount: Decimal
    quote_count: int
    sole_source_justification: str | None
    cost_analysis_attached: bool
    requested_on: dt.date
    requester_id: str
    status: str
