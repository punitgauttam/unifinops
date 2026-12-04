"""Deterministic invoice validation: required fields, currency, line and total arithmetic, tax."""

from __future__ import annotations

from decimal import Decimal

from backend.domain.findings import Finding, make_finding, merge_findings
from backend.domain.models import InvoiceData
from backend.services.money import cents, fmt
from backend.services.policy_config import PolicyConfig

REQUIRED_FIELDS = (
    "vendor_id",
    "invoice_number",
    "invoice_date",
    "currency",
    "subtotal",
    "tax",
    "total",
)


def validate_invoice(invoice: InvoiceData, cfg: PolicyConfig) -> list[Finding]:
    findings: list[Finding] = [
        make_finding(f"missing_field:{name}", f"Required field '{name}' is missing.")
        for name in REQUIRED_FIELDS
        if getattr(invoice, name) in (None, "")
    ]
    if not invoice.lines:
        findings.append(make_finding("missing_field:lines", "Invoice has no line items."))

    if invoice.currency and invoice.currency != cfg.currency:
        findings.append(
            make_finding("currency_mismatch", f"Currency {invoice.currency} is not {cfg.currency}.")
        )

    for line in invoice.lines:
        if line.unit_price * line.quantity != line.amount:
            findings.append(
                make_finding(
                    "total_mismatch",
                    f"Line {line.line_no}: {line.quantity} x {fmt(line.unit_price)} "
                    f"!= {fmt(line.amount)}.",
                    [f"invoice_line:{line.line_no}"],
                )
            )

    line_sum = sum((line.amount for line in invoice.lines), Decimal(0))
    if invoice.subtotal is not None and invoice.lines and invoice.subtotal != line_sum:
        findings.append(
            make_finding(
                "total_mismatch",
                f"Subtotal {fmt(invoice.subtotal)} != sum of lines {fmt(line_sum)}.",
            )
        )
    subtotal, tax, total = invoice.subtotal, invoice.tax, invoice.total
    if subtotal is not None and tax is not None and total is not None:
        if subtotal + tax != total:
            findings.append(
                make_finding(
                    "total_mismatch",
                    f"Total {fmt(total)} != subtotal {fmt(subtotal)} + tax {fmt(tax)}.",
                )
            )
    if invoice.subtotal is not None and invoice.tax is not None:
        expected = cents(invoice.subtotal * cfg.tax_rate)
        if abs(invoice.tax - expected) > cfg.tax_rounding_tolerance_usd:
            findings.append(
                make_finding(
                    "tax_error",
                    f"Tax {fmt(invoice.tax)} != {fmt(expected)} at the configured "
                    f"{cfg.tax_rate * 100}% rate.",
                )
            )
    return merge_findings(findings)
