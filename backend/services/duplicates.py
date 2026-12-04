"""Duplicate detection: same vendor and same normalized invoice number."""

from __future__ import annotations

import re
from collections.abc import Iterable

from backend.domain.findings import Finding, make_finding
from backend.domain.models import InvoiceData, InvoiceRec

_NON_ALNUM = re.compile(r"[^A-Z0-9]")


def normalize_number(number: str) -> str:
    return _NON_ALNUM.sub("", number.upper())


def find_duplicates(
    invoice: InvoiceData, history: Iterable[InvoiceRec], self_id: str | None = None
) -> list[Finding]:
    if not invoice.invoice_number or not invoice.vendor_id:
        return []
    key = normalize_number(invoice.invoice_number)
    matches = [
        rec.id
        for rec in history
        if rec.id != self_id
        and rec.vendor_id == invoice.vendor_id
        and rec.invoice_number is not None
        and normalize_number(rec.invoice_number) == key
    ]
    if not matches:
        return []
    return [
        make_finding(
            "duplicate_invoice",
            f"Invoice number {invoice.invoice_number} from {invoice.vendor_id} already recorded.",
            [f"invoice:{m}" for m in matches],
        )
    ]
