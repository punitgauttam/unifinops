"""Small builders for domain records used across finance service tests."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from backend.domain.models import (
    FundRec,
    GrnRec,
    InvoiceData,
    InvoiceLineData,
    PoLineRec,
    PoRec,
    RequisitionRec,
    VendorRec,
)


def vendor(status: str = "active", approved: bool = True, vid: str = "SYN-V-001") -> VendorRec:
    return VendorRec(id=vid, name="Test Vendor (Synthetic)", status=status, approved=approved)


def fund(
    restricted: bool = False, federal: bool = False, allowed: list[str] | None = None
) -> FundRec:
    return FundRec(
        id="SYN-F-99",
        name="Test Fund (synthetic)",
        category="state",
        department="Testing",
        owner_user_id="SYN-U-FO1",
        federal=federal,
        restricted=restricted,
        allowed_expense_categories=allowed or ["lab_supplies", "catering"],
    )


def po(
    lines: list[tuple[int, str]] | None = None,
    vendor_id: str = "SYN-V-001",
    status: str = "open",
    bid_reference: str | None = None,
    category: str = "lab_supplies",
) -> PoRec:
    specs = lines or [(10, "5.00"), (2, "100.00")]
    po_lines = [
        PoLineRec(line_no=i, description=f"Item {i}", quantity=q, unit_price=Decimal(p))
        for i, (q, p) in enumerate(specs, start=1)
    ]
    return PoRec(
        id="SYN-PO-T01",
        vendor_id=vendor_id,
        fund_id="SYN-F-99",
        expense_category=category,
        issued_on=dt.date(2026, 2, 1),
        status=status,
        total_amount=sum((ln.unit_price * ln.quantity for ln in po_lines), Decimal(0)),
        bid_reference=bid_reference,
        lines=po_lines,
    )


def grn(received: dict[int, int] | None = None) -> GrnRec:
    return GrnRec(
        id="SYN-GRN-T01",
        po_id="SYN-PO-T01",
        received_on=dt.date(2026, 2, 10),
        received_quantities=received if received is not None else {1: 10, 2: 2},
    )


def invoice(
    lines: list[tuple[int, str]] | None = None,
    tax: str | None = None,
    total: str | None = None,
    **overrides: object,
) -> InvoiceData:
    specs = lines or [(10, "5.00"), (2, "100.00")]
    inv_lines = [
        InvoiceLineData(
            line_no=i,
            description=f"Item {i}",
            quantity=q,
            unit_price=Decimal(p),
            amount=Decimal(p) * q,
        )
        for i, (q, p) in enumerate(specs, start=1)
    ]
    subtotal = sum((ln.amount for ln in inv_lines), Decimal(0))
    tax_value = (
        Decimal(tax) if tax is not None else (subtotal * Decimal("0.08")).quantize(Decimal("0.01"))
    )
    fields: dict[str, object] = {
        "vendor_id": "SYN-V-001",
        "invoice_number": "T-1001",
        "invoice_date": dt.date(2026, 3, 1),
        "po_id": "SYN-PO-T01",
        "currency": "USD",
        "lines": inv_lines,
        "subtotal": subtotal,
        "tax": tax_value,
        "total": Decimal(total) if total is not None else subtotal + tax_value,
    }
    fields.update(overrides)
    return InvoiceData.model_validate(fields)


def requisition(
    amount: str,
    day: dt.date = dt.date(2026, 3, 28),
    vendor_id: str = "SYN-V-012",
    rid: str = "SYN-REQ-T1",
    quotes: int = 1,
    status: str = "submitted",
    sole_source: str | None = None,
    cost_analysis: bool = False,
) -> RequisitionRec:
    return RequisitionRec(
        id=rid,
        department="Testing",
        fund_id="SYN-F-99",
        vendor_id=vendor_id,
        description="Test purchase",
        expense_category="lab_supplies",
        amount=Decimal(amount),
        quote_count=quotes,
        sole_source_justification=sole_source,
        cost_analysis_attached=cost_analysis,
        requested_on=day,
        requester_id="SYN-U-DA1",
        status=status,
    )
