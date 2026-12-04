"""Missing-documents checklist for a requisition (WF2). Built from the record, the fund, the
deterministic findings, and the illustrative thresholds; no LLM input."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from backend.domain.findings import Finding
from backend.domain.models import FundRec, RequisitionRec
from backend.services.policy_config import PolicyConfig
from backend.services.thresholds import bid_threshold

Status = Literal["provided", "missing", "not_required", "failed"]


class ChecklistItem(BaseModel):
    item: str
    status: Status
    detail: str
    evidence: list[str] = []


def requisition_checklist(
    req: RequisitionRec, fund: FundRec | None, findings: list[Finding], cfg: PolicyConfig
) -> list[ChecklistItem]:
    codes = {f.code for f in findings}
    ref = [f"requisition:{req.id}"]
    items: list[ChecklistItem] = []

    vendor_bad = codes & {"vendor_not_approved", "vendor_inactive", "vendor_unknown"}
    items.append(ChecklistItem(
        item="Approved, active vendor",
        status="failed" if vendor_bad else "provided",
        detail=", ".join(sorted(vendor_bad)) or f"{req.vendor_id} is approved and active.",
        evidence=[f"vendor:{req.vendor_id}"],
    ))  # fmt: skip
    items.append(ChecklistItem(
        item="Available budget on the fund",
        status="failed" if "insufficient_budget" in codes or fund is None else "provided",
        detail="Insufficient available budget." if "insufficient_budget" in codes
        else ("Fund has no budget." if fund is None else "Amount fits the available balance."),
        evidence=[f"fund:{req.fund_id}"],
    ))  # fmt: skip
    if fund is not None and fund.restricted:
        items.append(ChecklistItem(
            item="Expense allowed by the restricted fund",
            status="failed" if "fund_restriction" in codes else "provided",
            detail=f"Category '{req.expense_category}'; allowed: "
            + ", ".join(fund.allowed_expense_categories),
            evidence=[f"fund:{fund.id}"],
        ))  # fmt: skip

    federal = bool(fund and fund.federal)
    limit = bid_threshold(federal, cfg)
    if req.amount >= limit:
        enough = req.quote_count >= cfg.min_competitive_quotes
        status: Status = "provided" if enough or req.sole_source_justification else "missing"
        items.append(ChecklistItem(
            item="Competitive bid documentation or sole-source justification",
            status=status,
            detail=f"{req.quote_count} of {cfg.min_competitive_quotes} quotes; sole source: "
            f"{'yes' if req.sole_source_justification else 'no'} (illustrative threshold {limit}).",
            evidence=ref,
        ))  # fmt: skip
    else:
        items.append(ChecklistItem(
            item="Competitive bid documentation or sole-source justification",
            status="not_required", detail=f"Below the illustrative threshold {limit}.",
            evidence=ref,
        ))  # fmt: skip

    if federal and req.amount >= cfg.federal_cost_analysis_usd:
        items.append(ChecklistItem(
            item="Cost or price analysis (federal funds)",
            status="provided" if req.cost_analysis_attached else "missing",
            detail=f"Illustrative level {cfg.federal_cost_analysis_usd}.",
            evidence=ref,
        ))  # fmt: skip
    if "split_purchase" in codes:
        related = next(f for f in findings if f.code == "split_purchase")
        items.append(ChecklistItem(
            item="Procurement review of related requests (possible split purchase)",
            status="missing", detail=related.message, evidence=related.evidence,
        ))  # fmt: skip
    return items
