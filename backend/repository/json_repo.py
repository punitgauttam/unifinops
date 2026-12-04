"""Repository over the committed SYNTHETIC dataset files. Used by unit tests and mocked evals;
an integration test proves it returns the same facts as the PostgreSQL repository."""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from backend.domain.models import (
    BudgetPosition,
    FundRec,
    GrnRec,
    InvoiceData,
    InvoiceRec,
    LedgerEntryRec,
    PoLineRec,
    PoRec,
    RequisitionRec,
    VendorRec,
)


def _load(data_dir: Path, name: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = json.loads((data_dir / f"{name}.json").read_text("utf-8"))
    return rows


class JsonRepository:
    def __init__(self, data_dir: Path) -> None:
        meta = json.loads((data_dir / "meta.json").read_text("utf-8"))
        self._as_of = dt.date.fromisoformat(meta["as_of"])
        self._vendors = {v["id"]: v for v in _load(data_dir, "vendors")}
        self._funds = {f["id"]: f for f in _load(data_dir, "funds")}
        self._budgets = {b["fund_id"]: b for b in _load(data_dir, "budgets")}
        self._ledger = _load(data_dir, "ledger_entries")
        self._pos = {p["id"]: p for p in _load(data_dir, "purchase_orders")}
        self._grns = _load(data_dir, "grns")
        self._invoices = _load(data_dir, "invoices")
        self._reqs = {r["id"]: r for r in _load(data_dir, "requisitions")}

    def as_of(self) -> dt.date:
        return self._as_of

    def get_vendor(self, vendor_id: str) -> VendorRec | None:
        v = self._vendors.get(vendor_id)
        return VendorRec.model_validate(v) if v else None

    def get_fund(self, fund_id: str) -> FundRec | None:
        f = self._funds.get(fund_id)
        return FundRec.model_validate(f) if f else None

    def list_funds(self) -> list[FundRec]:
        return [FundRec.model_validate(f) for _, f in sorted(self._funds.items())]

    def get_po(self, po_id: str) -> PoRec | None:
        p = self._pos.get(po_id)
        if not p:
            return None
        return PoRec(
            id=p["id"],
            vendor_id=p["vendor_id"],
            fund_id=p["fund_id"],
            expense_category=p["expense_category"],
            issued_on=p["issued_on"],
            status=p["status"],
            total_amount=Decimal(p["total_amount"]),
            bid_reference=p["bid_reference"],
            lines=[PoLineRec.model_validate(line) for line in p["lines"]],
        )

    def get_grn_for_po(self, po_id: str) -> GrnRec | None:
        grns = sorted((g for g in self._grns if g["po_id"] == po_id), key=lambda g: g["id"])
        if not grns:
            return None
        received: dict[int, int] = {}
        for g in grns:
            for line in g["lines"]:
                received[line["po_line_no"]] = (
                    received.get(line["po_line_no"], 0) + line["quantity_received"]
                )
        return GrnRec(
            id=grns[0]["id"],
            po_id=po_id,
            received_on=max(g["received_on"] for g in grns),
            received_quantities=received,
        )

    def find_invoices_by_vendor(self, vendor_id: str) -> list[InvoiceRec]:
        return [
            InvoiceRec(
                id=i["id"],
                vendor_id=i["vendor_id"],
                invoice_number=i["invoice_number"],
                invoice_date=i["invoice_date"],
                total=Decimal(i["total"]) if i["total"] is not None else None,
                status=i["status"],
            )
            for i in sorted(self._invoices, key=lambda i: i["id"])
            if i["vendor_id"] == vendor_id
        ]

    def get_invoice_data(self, invoice_id: str) -> InvoiceData | None:
        found = next((i for i in self._invoices if i["id"] == invoice_id), None)
        return InvoiceData.model_validate(found) if found else None

    def get_budget_position(self, fund_id: str) -> BudgetPosition | None:
        b = self._budgets.get(fund_id)
        if not b:
            return None
        start, end = dt.date.fromisoformat(b["fy_start"]), dt.date.fromisoformat(b["fy_end"])
        actual = sum(
            (
                Decimal(e["amount"])
                for e in self._ledger
                if e["fund_id"] == fund_id and start <= dt.date.fromisoformat(e["posted_on"]) <= end
            ),
            Decimal(0),
        )
        commitments = sum(
            (
                Decimal(p["total_amount"])
                for p in self._pos.values()
                if p["fund_id"] == fund_id and p["status"] == "open"
            ),
            Decimal(0),
        )
        return BudgetPosition(
            fund_id=fund_id,
            fiscal_year=b["fiscal_year"],
            fy_start=start,
            fy_end=end,
            budget=Decimal(b["budget_amount"]),
            actual=actual,
            commitments=commitments,
        )

    def list_ledger_entries(
        self, fund_id: str, start: dt.date, end: dt.date
    ) -> list[LedgerEntryRec]:
        rows = [
            LedgerEntryRec.model_validate(e)
            for e in self._ledger
            if e["fund_id"] == fund_id and start <= dt.date.fromisoformat(e["posted_on"]) <= end
        ]
        return sorted(rows, key=lambda e: (e.posted_on, e.id))

    def list_open_pos(self, fund_id: str) -> list[PoRec]:
        ids = sorted(
            pid for pid, p in self._pos.items() if p["fund_id"] == fund_id and p["status"] == "open"
        )
        return [po for po in (self.get_po(pid) for pid in ids) if po is not None]

    def get_requisition(self, requisition_id: str) -> RequisitionRec | None:
        r = self._reqs.get(requisition_id)
        return RequisitionRec.model_validate(r) if r else None

    def list_requisitions_by_vendor(self, vendor_id: str) -> list[RequisitionRec]:
        return [
            RequisitionRec.model_validate(r)
            for _, r in sorted(self._reqs.items())
            if r["vendor_id"] == vendor_id
        ]
