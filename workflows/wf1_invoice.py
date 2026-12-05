"""WF1 invoice-to-approval: a small hand-written deterministic state machine.

RECEIVED -> EXTRACTING -> CHECKING -> RECONCILING -> BUDGET_REVIEW -> RISK_REVIEW -> POLICY_REVIEW
-> BRIEFING -> AWAITING_HUMAN

Agents gather and explain evidence. Deterministic services and the guards below decide the outcome,
and the outcome only ever moves toward more scrutiny when something is missing or fails.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from agents.briefing.agent import SPEC as BRIEFING
from agents.budget.agent import SPEC as BUDGET
from agents.intake.agent import SPEC as INTAKE
from agents.intake.schema import IntakeOutput
from agents.policy.agent import SPEC as POLICY
from agents.policy.schema import PolicyOutput
from agents.reconciliation.agent import SPEC as RECONCILIATION
from agents.reconciliation.schema import ReconciliationOutput
from agents.risk.agent import SPEC as RISK
from backend.documents import pdf_text
from backend.domain.findings import Finding, decide_outcome, make_finding, merge_findings
from backend.domain.models import InvoiceData
from backend.services.checks import evaluate_invoice
from backend.services.fund_monitor import compute_variance
from backend.store import RunRec
from workflows.common import (
    MAX_TRANSITIONS,
    SYNTHETIC_NOTICE,
    Deps,
    Orchestration,
    WorkflowResult,
    isolated_context,
    required_documents,
)

REQUIRED_ROLE = "finance_approver"
CONFIDENCE_FLOOR = 0.8


def _money_text(value: Decimal) -> str:
    return f"{value:.2f}"


def grounding_findings(invoice: InvoiceData, text: str) -> list[Finding]:
    """Every extracted value must appear literally in the PDF text; otherwise it may be invented."""
    candidates: dict[str, str | None] = {
        "vendor_id": invoice.vendor_id,
        "invoice_number": invoice.invoice_number,
        "po_id": invoice.po_id,
        "invoice_date": invoice.invoice_date.isoformat() if invoice.invoice_date else None,
        "currency": invoice.currency,
        "subtotal": _money_text(invoice.subtotal) if invoice.subtotal is not None else None,
        "tax": _money_text(invoice.tax) if invoice.tax is not None else None,
        "total": _money_text(invoice.total) if invoice.total is not None else None,
    }
    for line in invoice.lines:
        candidates[f"line_{line.line_no}_unit_price"] = _money_text(line.unit_price)
        candidates[f"line_{line.line_no}_amount"] = _money_text(line.amount)
    return [
        make_finding(
            f"extraction_ungrounded:{field}",
            f"Extracted {field} '{value}' does not appear in the document text.",
        )
        for field, value in candidates.items()
        if value is not None and value not in text
    ]


class WF1:
    def __init__(self, deps: Deps, run: RunRec, document_id: str, text: str) -> None:
        self.o = Orchestration(deps, run)
        self.document_id, self.text = document_id, text
        self.invoice: InvoiceData | None = None
        self.check_findings: list[Finding] = []
        self.reconciliation: ReconciliationOutput | None = None
        self.policy: PolicyOutput | None = None
        self.budget: dict[str, Any] | None = None
        self.risk: dict[str, Any] | None = None
        self.citations: list[dict[str, Any]] = []
        self.briefing: dict[str, Any] | None = None
        self.approval_id: str | None = None

    # ---- state handlers ----------------------------------------------------------------------

    def extracting(self) -> str:
        result = self.o.run_agent(INTAKE, {"document_id": self.document_id}, self.o.context())
        if not isinstance(result.output, IntakeOutput):
            return "BRIEFING"
        out = result.output
        self.invoice = out.invoice
        self.o.guard_findings += grounding_findings(out.invoice, self.text)
        low = set(out.low_confidence_fields) | {
            k for k, v in out.field_confidence.items() if v < CONFIDENCE_FLOOR and getattr(out.invoice, k, None) not in (None, [])
        }  # fmt: skip
        self.o.guard_findings += [
            make_finding(f"low_confidence:{k}", f"Extraction confidence for {k} is low.")
            for k in sorted(low)
        ]
        self.o.deps.store.save_uploaded_invoice(
            self.o.run.subject_id, out.invoice, self.document_id
        )
        return "CHECKING"

    def checking(self) -> str:
        invoice = self.invoice
        if invoice is None:
            return "BRIEFING"
        result = evaluate_invoice(
            invoice, self.o.deps.repo, self.o.deps.cfg, self_id=self.o.run.subject_id
        )
        self.check_findings = result.findings
        self.o.audit(
            "deterministic_checks",
            {"outcome": result.outcome, "codes": [f.code for f in result.findings]},
            [e for f in result.findings for e in f.evidence],
        )
        return "RECONCILING"

    def reconciling(self) -> str:
        invoice = self.invoice
        if invoice is None:
            return "BRIEFING"
        task = {
            "invoice": invoice.model_dump(
                mode="json", include={"vendor_id", "invoice_number", "po_id", "total"}
            )
        }
        result = self.o.run_agent(RECONCILIATION, task, self.o.context(invoice=invoice))
        if isinstance(result.output, ReconciliationOutput):
            self.reconciliation = result.output
        return "BUDGET_REVIEW"

    def budget_review(self) -> str:
        """Explains the charged fund's position; the budget pass/fail stays deterministic."""
        repo = self.o.deps.repo
        po = repo.get_po(self.invoice.po_id) if self.invoice and self.invoice.po_id else None
        fund = repo.get_fund(po.fund_id) if po else None
        position = repo.get_budget_position(fund.id) if fund else None
        if fund is None or position is None:
            return "RISK_REVIEW"
        risk = compute_variance(position, repo.as_of(), self.o.deps.cfg).risk_level
        result = self.o.run_agent(
            BUDGET, {"fund_id": fund.id}, self.o.context(invoice=self.invoice)
        )
        self.budget = self.o.verify_budget(result, fund.id, risk)
        return "RISK_REVIEW"

    def risk_review(self) -> str:
        """Anomaly review signal for the invoice; it informs the human and never decides."""
        if self.invoice is None:
            return "POLICY_REVIEW"
        task = {"subject_id": self.o.run.subject_id}
        result = self.o.run_agent(RISK, task, self.o.context(invoice=self.invoice))
        self.risk = self.o.verify_risk(result, "invoice")
        return "POLICY_REVIEW"

    def policy_review(self) -> str:
        invoice = self.invoice
        task: dict[str, Any] = {
            "workflow": "WF1",
            "po_id": invoice.po_id if invoice else None,
            "deterministic_findings": [f.model_dump(mode="json") for f in self.check_findings],
        }
        result = self.o.run_agent(POLICY, task, self.o.context(invoice=invoice))
        if isinstance(result.output, PolicyOutput):
            self.policy = result.output
            cited = [c for a in result.output.assessments for c in a.citations]
            self.citations = self.o.verify_citations(cited, result)
        return "BRIEFING"

    def briefing_state(self) -> str:
        findings = self.final_findings()
        outcome = decide_outcome(findings)
        packet = {
            "workflow": "WF1",
            "subject": {"type": "invoice", "id": self.o.run.subject_id, "document_sha256": self.document_id},
            "outcome": outcome,
            "findings": [f.model_dump(mode="json") for f in findings],
            "required_documents": required_documents(findings),
            "citations": self.citations,
            "reconciliation": self.reconciliation.model_dump(mode="json") if self.reconciliation else None,
            "policy": self.policy.model_dump(mode="json") if self.policy else None,
            "budget": self.budget,
            "risk": self.risk,
            "synthetic": True,
            "notice": SYNTHETIC_NOTICE,
        }  # fmt: skip
        ctx = self.o.context(
            invoice=self.invoice,
            deterministic_outcome=outcome,
            findings=findings,
            required_role=REQUIRED_ROLE,
            packet_base=packet,
        )
        task = {
            "workflow": "WF1",
            "subject_id": self.o.run.subject_id,
            "deterministic_outcome": outcome,
            "findings": packet["findings"],
            "required_documents": packet["required_documents"],
            "context_summary": " ".join(
                s for s in (
                    self.reconciliation.summary if self.reconciliation else "",
                    self.budget["summary"] if self.budget else "",
                    self.risk.get("explanation", "") if self.risk else "",
                    self.policy.summary if self.policy else "",
                ) if s
            ),
        }  # fmt: skip
        result = self.o.run_agent(BRIEFING, task, ctx)
        findings = self.final_findings()  # the briefing agent itself may have failed closed
        outcome = decide_outcome(findings)
        packet["outcome"] = outcome
        packet["findings"] = [f.model_dump(mode="json") for f in findings]
        packet["required_documents"] = required_documents(findings)
        self.briefing = self.o.check_briefing(result.output, outcome)
        approval = self.o.ensure_approval(ctx, outcome, REQUIRED_ROLE, packet)
        self.approval_id = approval.id
        return "AWAITING_HUMAN"

    # ---- driver ------------------------------------------------------------------------------

    def final_findings(self) -> list[Finding]:
        findings = list(self.check_findings) + list(self.o.guard_findings)
        if self.invoice is None:
            findings.append(
                make_finding("extraction_failed", "No invoice fields could be extracted.")
            )
        return merge_findings(findings)

    def run(self) -> WorkflowResult:
        handlers: dict[str, Callable[[], str]] = {
            "EXTRACTING": self.extracting,
            "CHECKING": self.checking,
            "RECONCILING": self.reconciling,
            "BUDGET_REVIEW": self.budget_review,
            "RISK_REVIEW": self.risk_review,
            "POLICY_REVIEW": self.policy_review,
            "BRIEFING": self.briefing_state,
        }
        state = "EXTRACTING"
        for _ in range(MAX_TRANSITIONS):
            self.o.transition(state)
            if state == "AWAITING_HUMAN":
                break
            if self.o.over_time_budget() and state != "BRIEFING":
                self.o.guard_findings.append(
                    make_finding("workflow_time_budget_exceeded", "Workflow time budget exceeded.")
                )
                state = "BRIEFING"
                continue
            state = handlers[state]()
        findings = self.final_findings()
        outcome = decide_outcome(findings)
        self.o.run.outcome = outcome
        result = WorkflowResult(
            run_id=self.o.run.id,
            correlation_id=self.o.run.correlation_id,
            workflow="WF1",
            subject_type="invoice",
            subject_id=self.o.run.subject_id,
            state=self.o.run.state,
            outcome=outcome,
            findings=findings,
            approval_id=self.approval_id,
            agents=self.o.summaries(),
            briefing=self.briefing,
            citations=self.citations,
            safety=self.o.safety,
            details={"invoice": self.invoice.model_dump(mode="json") if self.invoice else None},
            latency_s=self.o.elapsed(),
        )
        self.o.run.result = result.model_dump(mode="json")
        self.o.deps.store.save_run(self.o.run)
        self.o.audit("workflow_completed", {"outcome": outcome, "approval_id": self.approval_id})
        return result


@isolated_context
def run_wf1(
    deps: Deps, pdf_bytes: bytes, requested_by: str, idempotency_key: str | None = None
) -> WorkflowResult:
    """Idempotent: the same key (default: the PDF hash) returns the existing run, not a new one."""
    sha = hashlib.sha256(pdf_bytes).hexdigest()
    key = idempotency_key or f"wf1:{sha}"
    existing = deps.store.get_run_by_key(key)
    if existing is not None and existing.result:
        return WorkflowResult.model_validate({**existing.result, "reused": True})
    document_id = deps.documents.put(pdf_bytes)
    run = RunRec(
        workflow="WF1",
        subject_type="invoice",
        subject_id=f"SYN-INV-U-{sha[:16]}",
        idempotency_key=key,
    )
    deps.store.save_run(run)
    wf = WF1(deps, run, document_id, pdf_text(pdf_bytes)[0])
    wf.o.audit("workflow_started", {"requested_by": requested_by, "document_sha256": sha})
    return wf.run()
