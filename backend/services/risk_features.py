"""Build anomaly-model features for an invoice from database facts (never from model output)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from backend.domain.models import InvoiceData
from backend.repository.base import FinanceRepository
from backend.services.duplicates import find_duplicates
from backend.services.policy_config import PolicyConfig
from ml.features import FeatureSnapshot

RATIO = Decimal("0.001")
WINDOW_DAYS = 30


def po_match_ratio(invoice: InvoiceData, repo: FinanceRepository, cfg: PolicyConfig) -> Decimal:
    """Share of invoice line value that matches a PO line on price (within tolerance) and does
    not exceed the ordered quantity. 0 when there is no PO or no lines."""
    po = repo.get_po(invoice.po_id) if invoice.po_id else None
    value = sum((ln.amount for ln in invoice.lines), Decimal(0))
    if po is None or value <= 0:
        return Decimal("0.000")
    po_lines = {ln.line_no: ln for ln in po.lines}
    matched = Decimal(0)
    for ln in invoice.lines:
        p = po_lines.get(ln.line_no)
        if p is None or ln.quantity > p.quantity or p.unit_price <= 0:
            continue
        if abs(ln.unit_price - p.unit_price) / p.unit_price * 100 <= cfg.price_tolerance_pct:
            matched += ln.amount
    return min(matched / value, Decimal(1)).quantize(RATIO)


def invoice_features(
    invoice: InvoiceData,
    repo: FinanceRepository,
    cfg: PolicyConfig,
    self_id: str | None = None,
) -> FeatureSnapshot:
    on = invoice.invoice_date or repo.as_of()
    vendor = repo.get_vendor(invoice.vendor_id) if invoice.vendor_id else None
    tenure = (on - vendor.onboarded_on).days if vendor and vendor.onboarded_on else 0
    history = repo.find_invoices_by_vendor(invoice.vendor_id) if invoice.vendor_id else []
    start = on - dt.timedelta(days=WINDOW_DAYS)
    recent = sum(
        1 for h in history if h.id != self_id and h.invoice_date and start < h.invoice_date <= on
    )
    return FeatureSnapshot(
        amount_usd=invoice.total or Decimal(0),
        days_since_vendor_onboarded=max(tenure, 0),
        invoices_last_30d=recent + 1,  # this invoice included, as in the training data
        po_match_ratio=po_match_ratio(invoice, repo, cfg),
        is_duplicate=bool(find_duplicates(invoice, history, self_id=self_id)),
    )
