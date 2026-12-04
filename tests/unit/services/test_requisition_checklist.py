from __future__ import annotations

import datetime as dt
from decimal import Decimal

from backend.domain.findings import make_finding
from backend.domain.models import RequisitionRec
from backend.services.policy_config import load_policy_config
from backend.services.requisition_checklist import requisition_checklist

from .factories import fund

CFG = load_policy_config()


def req(
    amount: str, quotes: int = 1, sole: str | None = None, cost: bool = False
) -> RequisitionRec:
    return RequisitionRec(id="SYN-REQ-T", department="Biology", fund_id="SYN-F-99",
                          vendor_id="SYN-V-001", description="synthetic", expense_category="lab_supplies",
                          amount=Decimal(amount), quote_count=quotes, sole_source_justification=sole,
                          cost_analysis_attached=cost, requested_on=dt.date(2026, 3, 1),
                          requester_id="SYN-U-DA1", status="submitted")  # fmt: skip


def status(items: list, name: str) -> str:  # type: ignore[type-arg]
    return next(i.status for i in items if i.item.startswith(name))


def test_bid_documents_by_threshold_quotes_and_sole_source() -> None:
    f = fund(federal=False)
    assert (
        status(requisition_checklist(req("99999.99"), f, [], CFG), "Competitive") == "not_required"
    )
    assert status(requisition_checklist(req("100000"), f, [], CFG), "Competitive") == "missing"
    assert (
        status(requisition_checklist(req("100000", quotes=3), f, [], CFG), "Competitive")
        == "provided"
    )
    assert status(requisition_checklist(req("100000", sole="only source"), f, [], CFG), "Competitive") == "provided"  # fmt: skip


def test_federal_cost_analysis_item() -> None:
    f = fund(federal=True)
    items = requisition_checklist(req("10000"), f, [], CFG)
    assert status(items, "Cost or price analysis") == "missing"
    items = requisition_checklist(req("10000", cost=True), f, [], CFG)
    assert status(items, "Cost or price analysis") == "provided"
    assert not any(
        i.item.startswith("Cost") for i in requisition_checklist(req("9999"), f, [], CFG)
    )


def test_failed_items_follow_deterministic_findings() -> None:
    findings = [make_finding("vendor_not_approved", "x"), make_finding("insufficient_budget", "y")]
    items = requisition_checklist(req("500"), fund(), findings, CFG)
    assert status(items, "Approved, active vendor") == "failed"
    assert status(items, "Available budget") == "failed"


def test_restricted_fund_item_only_for_restricted_funds() -> None:
    restricted = fund(restricted=True, allowed=["equipment"])
    items = requisition_checklist(
        req("500"), restricted, [make_finding("fund_restriction", "z")], CFG
    )
    assert status(items, "Expense allowed") == "failed"
    assert not any(
        i.item.startswith("Expense") for i in requisition_checklist(req("500"), fund(), [], CFG)
    )
