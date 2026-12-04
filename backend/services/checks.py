"""Deterministic check pipelines for WF1 (invoice) and WF2 (requisition).

These decide pass/fail. Agents explain the result; they never override it.
"""

from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel

from backend.domain.findings import Finding, Outcome, decide_outcome, make_finding, merge_findings
from backend.domain.models import InvoiceData
from backend.repository.base import FinanceRepository
from backend.services.budget import check_budget, check_fund_restriction
from backend.services.duplicates import find_duplicates
from backend.services.matching import three_way_match
from backend.services.policy_config import PolicyConfig
from backend.services.split_purchase import check_split_purchase
from backend.services.thresholds import check_high_value, check_po_bid, check_requisition_thresholds
from backend.services.validation import validate_invoice
from backend.services.vendors import check_vendor


class CheckResult(BaseModel):
    outcome: Outcome
    findings: list[Finding]
    config_sha256: str


def _result(findings: list[Finding], cfg: PolicyConfig) -> CheckResult:
    merged = merge_findings(findings)
    return CheckResult(outcome=decide_outcome(merged), findings=merged, config_sha256=cfg.sha256)


def evaluate_invoice(
    invoice: InvoiceData,
    repo: FinanceRepository,
    cfg: PolicyConfig,
    self_id: str | None = None,
) -> CheckResult:
    findings = validate_invoice(invoice, cfg)
    if invoice.vendor_id:
        findings += check_vendor(repo.get_vendor(invoice.vendor_id), invoice.vendor_id)
        findings += find_duplicates(
            invoice, repo.find_invoices_by_vendor(invoice.vendor_id), self_id=self_id
        )
    po = repo.get_po(invoice.po_id) if invoice.po_id else None
    grn = repo.get_grn_for_po(po.id) if po else None
    findings += three_way_match(invoice, po, grn, cfg)
    if po is not None:
        fund = repo.get_fund(po.fund_id)
        position = repo.get_budget_position(po.fund_id)
        if fund is None or position is None:
            findings.append(make_finding("fund_unknown", f"Fund {po.fund_id} has no budget."))
        else:
            findings += check_fund_restriction(fund, po.expense_category)
            findings += check_po_bid(po, fund.federal, cfg)
            if invoice.total is not None:
                release = po.total_amount if po.status == "open" else Decimal(0)
                findings += check_budget(position, invoice.total, release)
    if invoice.total is not None:
        findings += check_high_value(invoice.total, cfg)
    return _result(findings, cfg)


def evaluate_requisition(
    requisition_id: str, repo: FinanceRepository, cfg: PolicyConfig
) -> CheckResult:
    req = repo.get_requisition(requisition_id)
    if req is None:
        return _result(
            [make_finding("requisition_not_found", f"Requisition {requisition_id} not found.")],
            cfg,
        )
    findings = check_vendor(repo.get_vendor(req.vendor_id), req.vendor_id)
    fund = repo.get_fund(req.fund_id)
    position = repo.get_budget_position(req.fund_id)
    if fund is None or position is None:
        findings.append(make_finding("fund_unknown", f"Fund {req.fund_id} has no budget."))
    else:
        findings += check_fund_restriction(fund, req.expense_category)
        findings += check_budget(position, req.amount)
        findings += check_requisition_thresholds(req, fund.federal, cfg)
        findings += check_split_purchase(
            req, repo.list_requisitions_by_vendor(req.vendor_id), fund.federal, cfg
        )
    findings += check_high_value(req.amount, cfg)
    return _result(findings, cfg)
