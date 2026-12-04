"""Every runtime tool. All are read-only or prepare-only; the only state-creating tool creates a
pending approval *request*. Each agent declares which of these it may call."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from agents.tools import Tool, ToolContext, ToolRegistry
from backend.audit import AuditRecord
from backend.documents import pdf_text
from backend.domain.models import InvoiceData
from backend.services.budget import available_balance, check_fund_restriction
from backend.services.duplicates import find_duplicates
from backend.services.fund_monitor import compute_variance, fund_breakdown
from backend.services.matching import three_way_match
from backend.services.money import cents
from backend.services.risk_features import invoice_features
from backend.services.split_purchase import check_split_purchase
from backend.services.thresholds import check_po_bid, check_requisition_thresholds
from backend.services.validation import validate_invoice
from backend.store import ApprovalRec
from ml.scoring import DISCLAIMER, RiskScore, get_model


class NoArgs(BaseModel):
    pass


class DocumentArgs(BaseModel):
    document_id: str = Field(pattern=r"^[0-9a-f]{64}$")


class VendorArgs(BaseModel):
    vendor_id: str = Field(max_length=20)


class PoArgs(BaseModel):
    po_id: str = Field(max_length=20)


class FundArgs(BaseModel):
    fund_id: str = Field(max_length=20)


class RequisitionArgs(BaseModel):
    requisition_id: str = Field(max_length=20)


class SubjectArgs(BaseModel):
    po_id: str | None = Field(default=None, max_length=20)
    requisition_id: str | None = Field(default=None, max_length=20)


class SearchArgs(BaseModel):
    query: str = Field(min_length=3, max_length=300)
    k: int = Field(default=5, ge=1, le=8)


class ApprovalRequestArgs(BaseModel):
    headline: str = Field(max_length=200)
    summary: str = Field(max_length=2000)
    key_points: list[str] = Field(default_factory=list, max_length=12)
    next_steps: list[str] = Field(default_factory=list, max_length=12)
    evidence_refs: list[str] = Field(default_factory=list, max_length=40)


def _dump(model: BaseModel | None) -> dict[str, Any] | None:
    return model.model_dump(mode="json") if model is not None else None


def _findings(items: list[Any]) -> dict[str, Any]:
    return {"findings": [f.model_dump(mode="json") for f in items]}


# ---- intake ------------------------------------------------------------------------------------


def parse_pdf_text(ctx: ToolContext, args: DocumentArgs) -> dict[str, Any]:
    if ctx.documents is None:
        raise RuntimeError("document store unavailable")
    data = ctx.documents.get(args.document_id)
    if data is None:
        return {"error": "document not found"}
    text, pages = pdf_text(data)
    return {"document_id": args.document_id, "pages": pages, "text": text}


def validate_invoice_schema(ctx: ToolContext, args: InvoiceData) -> dict[str, Any]:
    return _findings(validate_invoice(args, ctx.cfg))


def get_requisition(ctx: ToolContext, args: RequisitionArgs) -> dict[str, Any]:
    return {"requisition": _dump(ctx.repo.get_requisition(args.requisition_id))}


# ---- reconciliation ----------------------------------------------------------------------------


def get_vendor(ctx: ToolContext, args: VendorArgs) -> dict[str, Any]:
    return {"vendor": _dump(ctx.repo.get_vendor(args.vendor_id))}


def get_po(ctx: ToolContext, args: PoArgs) -> dict[str, Any]:
    return {"purchase_order": _dump(ctx.repo.get_po(args.po_id))}


def get_grn(ctx: ToolContext, args: PoArgs) -> dict[str, Any]:
    return {"goods_receipt": _dump(ctx.repo.get_grn_for_po(args.po_id))}


def find_duplicates_tool(ctx: ToolContext, args: NoArgs) -> dict[str, Any]:
    """Runs on the workflow's validated invoice, not on model-supplied values."""
    if ctx.invoice is None or not ctx.invoice.vendor_id:
        return {"findings": [], "note": "no vendor on the invoice record"}
    history = ctx.repo.find_invoices_by_vendor(ctx.invoice.vendor_id)
    return _findings(find_duplicates(ctx.invoice, history, self_id=ctx.subject_id))


def run_three_way_match(ctx: ToolContext, args: NoArgs) -> dict[str, Any]:
    if ctx.invoice is None:
        return {"error": "no invoice record"}
    po = ctx.repo.get_po(ctx.invoice.po_id) if ctx.invoice.po_id else None
    grn = ctx.repo.get_grn_for_po(po.id) if po else None
    return _findings(three_way_match(ctx.invoice, po, grn, ctx.cfg))


# ---- policy ------------------------------------------------------------------------------------


def search_policy(ctx: ToolContext, args: SearchArgs) -> dict[str, Any]:
    if ctx.retriever is None:
        raise RuntimeError("policy retriever unavailable")
    hits = ctx.retriever.search(args.query, args.k)
    return {
        "results": [
            {
                "chunk_id": h.chunk.chunk_id,
                "doc_title": h.chunk.doc_title,
                "page": h.chunk.page,
                "section": h.chunk.section,
                "source_url": h.chunk.source_url,
                "retrieved_on": h.chunk.retrieved_on,
                "text": h.chunk.text[:700],
            }
            for h in hits
        ]
    }


def check_bid_threshold(ctx: ToolContext, args: SubjectArgs) -> dict[str, Any]:
    if args.po_id:
        po = ctx.repo.get_po(args.po_id)
        fund = ctx.repo.get_fund(po.fund_id) if po else None
        if po is None or fund is None:
            return {"error": "purchase order or fund not found"}
        return _findings(check_po_bid(po, fund.federal, ctx.cfg))
    if args.requisition_id:
        req = ctx.repo.get_requisition(args.requisition_id)
        fund = ctx.repo.get_fund(req.fund_id) if req else None
        if req is None or fund is None:
            return {"error": "requisition or fund not found"}
        return _findings(check_requisition_thresholds(req, fund.federal, ctx.cfg))
    return {"error": "give po_id or requisition_id"}


def check_split_purchase_tool(ctx: ToolContext, args: RequisitionArgs) -> dict[str, Any]:
    req = ctx.repo.get_requisition(args.requisition_id)
    fund = ctx.repo.get_fund(req.fund_id) if req else None
    if req is None or fund is None:
        return {"error": "requisition or fund not found"}
    prior = ctx.repo.list_requisitions_by_vendor(req.vendor_id)
    return _findings(check_split_purchase(req, prior, fund.federal, ctx.cfg))


def check_fund_restriction_tool(ctx: ToolContext, args: SubjectArgs) -> dict[str, Any]:
    if args.po_id:
        po = ctx.repo.get_po(args.po_id)
        fund_id, category = (po.fund_id, po.expense_category) if po else (None, None)
    elif args.requisition_id:
        req = ctx.repo.get_requisition(args.requisition_id)
        fund_id, category = (req.fund_id, req.expense_category) if req else (None, None)
    else:
        return {"error": "give po_id or requisition_id"}
    fund = ctx.repo.get_fund(fund_id) if fund_id else None
    if fund is None or category is None:
        return {"error": "fund not found"}
    return _findings(check_fund_restriction(fund, category))


# ---- budget ------------------------------------------------------------------------------------


def get_fund(ctx: ToolContext, args: FundArgs) -> dict[str, Any]:
    return {"fund": _dump(ctx.repo.get_fund(args.fund_id))}


def get_budget_position(ctx: ToolContext, args: FundArgs) -> dict[str, Any]:
    position = ctx.repo.get_budget_position(args.fund_id)
    if position is None:
        return {"budget_position": None}
    return {
        "budget_position": position.model_dump(mode="json"),
        "available": str(cents(available_balance(position))),
    }


def get_fund_variance(ctx: ToolContext, args: FundArgs) -> dict[str, Any]:
    """Deterministic burn rate, projection, and variance as of the repository date."""
    position = ctx.repo.get_budget_position(args.fund_id)
    fund = ctx.repo.get_fund(args.fund_id)
    if position is None or fund is None:
        return {"variance": None}
    variance = compute_variance(position, ctx.repo.as_of(), ctx.cfg, fund.name, fund.owner_user_id)
    return {"variance": variance.model_dump(mode="json")}


def get_fund_spend_breakdown(ctx: ToolContext, args: FundArgs) -> dict[str, Any]:
    """Ledger totals by category and month, largest entries, and largest open commitments."""
    breakdown = fund_breakdown(ctx.repo, args.fund_id)
    return {"breakdown": breakdown.model_dump(mode="json") if breakdown else None}


# ---- risk --------------------------------------------------------------------------------------

TOP_ANOMALIES = 5


def _audit_risk(ctx: ToolContext, tool: str, scores: list[tuple[str, RiskScore]]) -> None:
    """Lineage: model version, artifact hash, and the exact feature snapshot behind each score."""
    if not scores:
        return
    ctx.audit.record(
        AuditRecord(
            correlation_id=ctx.correlation_id,
            actor=f"tool:{tool}",
            actor_type="system",
            action="risk_scored",
            subject_type=ctx.subject_type,
            subject_id=ctx.subject_id,
            payload={
                "model_version": scores[0][1].model_version,
                "model_sha256": scores[0][1].model_sha256,
                "threshold": str(scores[0][1].threshold),
                "scores": [
                    {
                        "subject": subject,
                        "score": str(s.score),
                        "flagged": s.flagged,
                        "rule_hits": s.rule_hits,
                        "features": s.features.model_dump(mode="json"),
                    }
                    for subject, s in scores
                ],
            },  # fmt: skip
            evidence_refs=[subject for subject, _ in scores],
            model_version=scores[0][1].model_version,
            config_sha256=ctx.cfg.sha256,
        )
    )


def get_invoice_risk_score(ctx: ToolContext, args: NoArgs) -> dict[str, Any]:
    """Anomaly score for the workflow's validated invoice (features computed by the backend)."""
    if ctx.invoice is None:
        return {"error": "no invoice record"}
    features = invoice_features(ctx.invoice, ctx.repo, ctx.cfg, self_id=ctx.subject_id)
    score = get_model().score(features, ctx.cfg)
    _audit_risk(ctx, "get_invoice_risk_score", [(f"invoice:{ctx.subject_id}", score)])
    return {"risk": score.model_dump(mode="json")}


def get_fund_anomalies(ctx: ToolContext, args: FundArgs) -> dict[str, Any]:
    """Scores every invoice posted to the fund this fiscal year; returns the highest scores."""
    position = ctx.repo.get_budget_position(args.fund_id)
    if position is None:
        return {"error": "fund has no budget position"}
    model = get_model()
    invoice_ids = sorted({e.source_ref for e in ctx.repo.list_ledger_entries(
        args.fund_id, position.fy_start, position.fy_end) if e.source_ref})  # fmt: skip
    scored: list[tuple[str, RiskScore]] = []
    for invoice_id in invoice_ids:
        data = ctx.repo.get_invoice_data(invoice_id)
        if data is None:
            continue
        features = invoice_features(data, ctx.repo, ctx.cfg, self_id=invoice_id)
        scored.append((f"invoice:{invoice_id}", model.score(features, ctx.cfg)))
    _audit_risk(ctx, "get_fund_anomalies", scored)
    top = sorted(scored, key=lambda t: (-t[1].score, t[0]))[:TOP_ANOMALIES]
    return {
        "fund_id": args.fund_id,
        "model_version": model.version,
        "threshold": str(model.threshold),
        "invoices_scored": len(scored),
        "flagged_count": sum(1 for _, s in scored if s.flagged),
        "max_score": str(top[0][1].score) if top else None,
        "top": [
            {
                "subject": subject,
                "score": str(s.score),
                "flagged": s.flagged,
                "rule_hits": s.rule_hits,
                "amount_usd": str(s.features.amount_usd),
            }
            for subject, s in top
        ],  # fmt: skip
        "disclaimer": DISCLAIMER,
    }


# ---- briefing ----------------------------------------------------------------------------------


def create_approval_request(ctx: ToolContext, args: ApprovalRequestArgs) -> dict[str, Any]:
    """Creates a PENDING request for a human. The recommendation and required role come from the
    deterministic workflow context; the model cannot set them, and nothing here approves."""
    if ctx.store is None or ctx.workflow_run_id is None or ctx.deterministic_outcome is None:
        raise RuntimeError("approval context unavailable")
    packet = dict(ctx.packet_base)
    packet["agent_briefing"] = args.model_dump(mode="json")
    approval = ctx.store.create_approval(
        ApprovalRec(
            workflow_run_id=ctx.workflow_run_id,
            subject_type=ctx.subject_type or "unknown",
            subject_id=ctx.subject_id or "unknown",
            recommendation=ctx.deterministic_outcome,
            required_role=ctx.required_role or "finance_approver",
            packet=packet,
            idempotency_key=f"approval:{ctx.workflow_run_id}",
        )
    )
    return {
        "approval_request_id": approval.id,
        "status": approval.status,
        "recommendation": approval.recommendation,
        "required_role": approval.required_role,
    }


ALL_TOOLS = [
    Tool("parse_pdf_text", "Extract text from an uploaded PDF by document id.", DocumentArgs, parse_pdf_text),
    Tool("validate_invoice_schema", "Deterministically validate extracted invoice fields and arithmetic.", InvoiceData, validate_invoice_schema),
    Tool("get_requisition", "Read a purchase requisition record.", RequisitionArgs, get_requisition),
    Tool("get_vendor", "Read a vendor master record (status, approval).", VendorArgs, get_vendor),
    Tool("get_po", "Read a purchase order with its lines.", PoArgs, get_po),
    Tool("get_grn", "Read goods received against a purchase order.", PoArgs, get_grn),
    Tool("find_duplicates", "Check the workflow's invoice record against recorded invoices.", NoArgs, find_duplicates_tool),
    Tool("run_three_way_match", "Match the workflow's invoice record against its PO and goods receipt.", NoArgs, run_three_way_match),
    Tool("search_policy", "Hybrid search over public UC policy text; returns citable chunks.", SearchArgs, search_policy),
    Tool("check_bid_threshold", "Deterministic bid/cost-analysis threshold check for a PO or requisition.", SubjectArgs, check_bid_threshold),
    Tool("check_split_purchase", "Deterministic split-purchase check for a requisition.", RequisitionArgs, check_split_purchase_tool),
    Tool("check_fund_restriction", "Deterministic fund-restriction check for a PO or requisition.", SubjectArgs, check_fund_restriction_tool),
    Tool("get_fund", "Read a fund record (category, restrictions, owner).", FundArgs, get_fund),
    Tool("get_budget_position", "Read a fund's budget, actuals, commitments, and available balance.", FundArgs, get_budget_position),
    Tool("get_fund_variance", "Deterministic burn rate, year-end projection, and variance for a fund.", FundArgs, get_fund_variance),
    Tool("get_fund_spend_breakdown", "Ledger spend by category and month, largest entries, open commitments.", FundArgs, get_fund_spend_breakdown),
    Tool("get_invoice_risk_score", "Anomaly review score for the workflow's invoice (model + rule baseline).", NoArgs, get_invoice_risk_score),
    Tool("get_fund_anomalies", "Anomaly review scores for invoices posted to a fund this fiscal year.", FundArgs, get_fund_anomalies),
    Tool("create_approval_request", "Create a PENDING approval request for a human (does not approve).", ApprovalRequestArgs, create_approval_request, creates_state=True),
]  # fmt: skip


def build_registry(extra: list[Tool] | None = None) -> ToolRegistry:
    return ToolRegistry([*ALL_TOOLS, *(extra or [])])
