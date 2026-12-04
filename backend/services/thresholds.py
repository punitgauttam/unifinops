"""Bid, cost-analysis and high-value thresholds from the illustrative config."""

from __future__ import annotations

from decimal import Decimal

from backend.domain.findings import Finding, make_finding
from backend.domain.models import PoRec, RequisitionRec
from backend.services.money import fmt
from backend.services.policy_config import PolicyConfig


def bid_threshold(federal: bool, cfg: PolicyConfig) -> Decimal:
    return cfg.federal_simplified_acquisition_usd if federal else cfg.competitive_bid_required_usd


def check_po_bid(po: PoRec, federal: bool, cfg: PolicyConfig) -> list[Finding]:
    limit = bid_threshold(federal, cfg)
    if po.total_amount < limit or po.bid_reference:
        return []
    return [
        make_finding(
            "bid_threshold_no_bid",
            f"{po.id} total {fmt(po.total_amount)} is at or above the illustrative bid threshold "
            f"{fmt(limit)} and has no bid reference.",
            [f"po:{po.id}", "config:competitive_bid_required_usd"],
        )
    ]


def check_requisition_thresholds(
    req: RequisitionRec, federal: bool, cfg: PolicyConfig
) -> list[Finding]:
    findings: list[Finding] = []
    limit = bid_threshold(federal, cfg)
    competitive = req.quote_count >= cfg.min_competitive_quotes
    if req.amount >= limit and not competitive and not req.sole_source_justification:
        findings.append(
            make_finding(
                "bid_required",
                f"{req.id} amount {fmt(req.amount)} is at or above the illustrative bid threshold "
                f"{fmt(limit)}; {req.quote_count} quote(s) and no sole-source justification.",
                [f"requisition:{req.id}"],
            )
        )
    if federal and req.amount >= cfg.federal_cost_analysis_usd and not req.cost_analysis_attached:
        findings.append(
            make_finding(
                "cost_analysis_required",
                f"{req.id} uses federal funds at {fmt(req.amount)} (illustrative cost-analysis "
                f"level {fmt(cfg.federal_cost_analysis_usd)}) without a cost analysis.",
                [f"requisition:{req.id}"],
            )
        )
    return findings


def check_high_value(amount: Decimal, cfg: PolicyConfig) -> list[Finding]:
    if amount < cfg.high_value_human_review_usd:
        return []
    return [
        make_finding(
            "high_value",
            f"Amount {fmt(amount)} is at or above the high-value review line "
            f"{fmt(cfg.high_value_human_review_usd)}.",
        )
    ]
