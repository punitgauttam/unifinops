"""Three-way match: invoice lines vs PO lines vs goods received."""

from __future__ import annotations

from decimal import Decimal

from backend.domain.findings import Finding, make_finding, merge_findings
from backend.domain.models import GrnRec, InvoiceData, PoRec
from backend.services.money import fmt
from backend.services.policy_config import PolicyConfig


def three_way_match(
    invoice: InvoiceData, po: PoRec | None, grn: GrnRec | None, cfg: PolicyConfig
) -> list[Finding]:
    if po is None:
        if invoice.po_id:
            return [make_finding("po_not_found", f"PO {invoice.po_id} does not exist.")]
        return [make_finding("missing_po", "Invoice does not reference a purchase order.")]

    findings: list[Finding] = []
    if invoice.vendor_id and invoice.vendor_id != po.vendor_id:
        findings.append(
            make_finding(
                "vendor_po_mismatch",
                f"Invoice vendor {invoice.vendor_id} differs from PO vendor {po.vendor_id}.",
                [f"po:{po.id}"],
            )
        )
    if grn is None:
        findings.append(
            make_finding("missing_grn", f"No goods receipt recorded for {po.id}.", [f"po:{po.id}"])
        )

    po_lines = {line.line_no: line for line in po.lines}
    tol = cfg.quantity_tolerance_units
    for line in invoice.lines:
        ref = f"po:{po.id}:line:{line.line_no}"
        po_line = po_lines.get(line.line_no)
        if po_line is None:
            findings.append(
                make_finding("unmatched_line", f"Invoice line {line.line_no} is not on {po.id}.")
            )
            continue
        diff_pct = abs(line.unit_price - po_line.unit_price) / po_line.unit_price * Decimal(100)
        if diff_pct > cfg.price_tolerance_pct:
            findings.append(
                make_finding(
                    "price_mismatch",
                    f"Line {line.line_no}: billed {fmt(line.unit_price)} vs PO "
                    f"{fmt(po_line.unit_price)} ({diff_pct:.1f}% > {cfg.price_tolerance_pct}%).",
                    [ref],
                )
            )
        if line.quantity > po_line.quantity + tol:
            findings.append(
                make_finding(
                    "quantity_mismatch",
                    f"Line {line.line_no}: billed {line.quantity} > ordered {po_line.quantity}.",
                    [ref],
                )
            )
        if grn is not None:
            received = grn.received_quantities.get(line.line_no, 0)
            if line.quantity > received + tol:
                findings.append(
                    make_finding(
                        "quantity_mismatch",
                        f"Line {line.line_no}: billed {line.quantity} > received {received}.",
                        [ref, f"grn:{grn.id}"],
                    )
                )
    return merge_findings(findings)
