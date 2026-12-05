"""Load the SYNTHETIC dataset (data/synthetic) into PostgreSQL in one transaction.

Reseeding resets operational and workflow tables. ``audit_events`` is append-only and is never
touched here.

Usage: python -m backend.db.seed [--data data/synthetic]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.db import models as m
from backend.db.session import session_scope

RESET_SQL = text(
    "TRUNCATE workflow_jobs, stored_documents, approvals, workflow_runs, invoice_lines, invoices, grn_lines, grns, po_lines, "
    "purchase_orders, requisitions, ledger_entries, budgets, funds, vendors, users "
    "RESTART IDENTITY"
)


def _load(data_dir: Path, name: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = json.loads((data_dir / f"{name}.json").read_text("utf-8"))
    if not all(row.get("synthetic") is True for row in rows):
        raise ValueError(f"{name}.json contains a record without synthetic=true")
    return rows


def _d(value: str) -> dt.date:
    return dt.date.fromisoformat(value)


def _opt_d(value: str | None) -> dt.date | None:
    return dt.date.fromisoformat(value) if value else None


def _money(value: str | None) -> Decimal | None:
    return Decimal(value) if value is not None else None


def load_dataset(session: Session, data_dir: Path) -> dict[str, int]:
    session.execute(RESET_SQL)
    counts: dict[str, int] = {}

    users = _load(data_dir, "users")
    session.add_all(
        m.User(id=u["id"], name=u["name"], role=u["role"], token_sha256=u["token_sha256"])
        for u in users
    )
    vendors = _load(data_dir, "vendors")
    session.add_all(
        m.Vendor(
            id=v["id"],
            name=v["name"],
            status=v["status"],
            approved=v["approved"],
            small_business=v["small_business"],
            onboarded_on=_d(v["onboarded_on"]),
        )
        for v in vendors
    )
    session.flush()
    funds = _load(data_dir, "funds")
    session.add_all(
        m.Fund(
            id=f["id"],
            name=f["name"],
            category=f["category"],
            department=f["department"],
            owner_user_id=f["owner_user_id"],
            federal=f["federal"],
            restricted=f["restricted"],
            allowed_expense_categories=f["allowed_expense_categories"],
        )
        for f in funds
    )
    session.flush()
    budgets = _load(data_dir, "budgets")
    session.add_all(
        m.Budget(
            fund_id=b["fund_id"],
            fiscal_year=b["fiscal_year"],
            fy_start=_d(b["fy_start"]),
            fy_end=_d(b["fy_end"]),
            budget_amount=Decimal(b["budget_amount"]),
        )
        for b in budgets
    )
    ledger = _load(data_dir, "ledger_entries")
    session.add_all(
        m.LedgerEntry(
            id=e["id"],
            fund_id=e["fund_id"],
            posted_on=_d(e["posted_on"]),
            amount=Decimal(e["amount"]),
            expense_category=e["expense_category"],
            description=e["description"],
            source_ref=e["source_ref"],
        )
        for e in ledger
    )
    requisitions = _load(data_dir, "requisitions")
    session.add_all(
        m.Requisition(
            id=r["id"],
            department=r["department"],
            fund_id=r["fund_id"],
            vendor_id=r["vendor_id"],
            description=r["description"],
            expense_category=r["expense_category"],
            amount=Decimal(r["amount"]),
            quote_count=r["quote_count"],
            sole_source_justification=r["sole_source_justification"],
            cost_analysis_attached=r["cost_analysis_attached"],
            requested_on=_d(r["requested_on"]),
            requester_id=r["requester_id"],
            status=r["status"],
        )
        for r in requisitions
    )
    session.flush()
    pos = _load(data_dir, "purchase_orders")
    for p in pos:
        session.add(
            m.PurchaseOrder(
                id=p["id"],
                vendor_id=p["vendor_id"],
                fund_id=p["fund_id"],
                requisition_id=p["requisition_id"],
                expense_category=p["expense_category"],
                issued_on=_d(p["issued_on"]),
                status=p["status"],
                total_amount=Decimal(p["total_amount"]),
                bid_reference=p["bid_reference"],
                lines=[
                    m.PoLine(
                        line_no=line["line_no"],
                        description=line["description"],
                        quantity=line["quantity"],
                        unit_price=Decimal(line["unit_price"]),
                    )
                    for line in p["lines"]
                ],
            )
        )
    session.flush()
    grns = _load(data_dir, "grns")
    for g in grns:
        session.add(
            m.Grn(
                id=g["id"],
                po_id=g["po_id"],
                received_on=_d(g["received_on"]),
                lines=[
                    m.GrnLine(
                        po_line_no=gl["po_line_no"], quantity_received=gl["quantity_received"]
                    )
                    for gl in g["lines"]
                ],
            )
        )
    invoices = _load(data_dir, "invoices")
    for i in invoices:
        session.add(
            m.Invoice(
                id=i["id"],
                vendor_id=i["vendor_id"],
                invoice_number=i["invoice_number"],
                invoice_date=_opt_d(i["invoice_date"]),
                po_id=i["po_id"],
                currency=i["currency"],
                subtotal=_money(i["subtotal"]),
                tax=_money(i["tax"]),
                total=_money(i["total"]),
                status=i["status"],
                source=i["source"],
                pdf_sha256=i["pdf_sha256"],
                lines=[
                    m.InvoiceLine(
                        line_no=line["line_no"],
                        description=line["description"],
                        quantity=line["quantity"],
                        unit_price=Decimal(line["unit_price"]),
                        amount=Decimal(line["amount"]),
                    )
                    for line in i["lines"]
                ],
            )
        )
    session.flush()
    for name, rows in (
        ("users", users),
        ("vendors", vendors),
        ("funds", funds),
        ("budgets", budgets),
        ("ledger_entries", ledger),
        ("requisitions", requisitions),
        ("purchase_orders", pos),
        ("grns", grns),
        ("invoices", invoices),
    ):
        counts[name] = len(rows)
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=get_settings().synthetic_data_dir)
    args = parser.parse_args()
    with session_scope() as session:
        counts = load_dataset(session, args.data)
    print("Loaded SYNTHETIC dataset:", json.dumps(counts, sort_keys=True))


if __name__ == "__main__":
    main()
