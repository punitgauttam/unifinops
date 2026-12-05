"""WF2 purchase requisition check: a thin state machine on the shared orchestrator.

RECEIVED -> INTAKE -> CHECKING -> BUDGET_REVIEW -> POLICY_REVIEW -> BRIEFING -> AWAITING_HUMAN

Reuses the Intake (requisition mode), Budget, Policy, and Briefing agents, the same tools, guards,
audit, and approval request. Deterministic services decide the outcome; the packet carries a
missing-documents checklist for the procurement reviewer.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agents.briefing.agent import SPEC as BRIEFING
from agents.budget.agent import SPEC as BUDGET
from agents.intake.agent import REQUISITION_SPEC as INTAKE
from agents.intake.schema import RequisitionIntakeOutput
from agents.policy.agent import SPEC as POLICY
from agents.policy.schema import PolicyOutput
from backend.domain.findings import Finding, decide_outcome, make_finding, merge_findings
from backend.domain.models import RequisitionRec
from backend.services.checks import evaluate_requisition
from backend.services.fund_monitor import compute_variance
from backend.services.requisition_checklist import requisition_checklist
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

REQUIRED_ROLE = "procurement_reviewer"


class WF2:
    def __init__(self, deps: Deps, run: RunRec, requisition_id: str) -> None:
        self.o = Orchestration(deps, run)
        self.requisition_id = requisition_id
        self.req: RequisitionRec | None = None
        self.check_findings: list[Finding] = []
        self.budget: dict[str, Any] | None = None
        self.policy: PolicyOutput | None = None
        self.citations: list[dict[str, Any]] = []
        self.briefing: dict[str, Any] | None = None
        self.approval_id: str | None = None

    def intake(self) -> str:
        result = self.o.run_agent(INTAKE, {"requisition_id": self.requisition_id}, self.o.context())
        record = self.o.deps.repo.get_requisition(self.requisition_id)
        self.req = record
        out = result.output
        if isinstance(out, RequisitionIntakeOutput) and out.requisition != record:
            # The agent's copy must be the record itself; any difference is surfaced, not used.
            self.o.guard_findings.append(make_finding(
                "intake_mismatch:requisition",
                "Intake agent's requisition differs from the database record; the record is used.",
                [f"requisition:{self.requisition_id}"],
            ))  # fmt: skip
        return "CHECKING"

    def checking(self) -> str:
        result = evaluate_requisition(self.requisition_id, self.o.deps.repo, self.o.deps.cfg)
        self.check_findings = result.findings
        self.o.audit(
            "deterministic_checks",
            {"outcome": result.outcome, "codes": [f.code for f in result.findings]},
            [e for f in result.findings for e in f.evidence],
        )
        return "BUDGET_REVIEW" if self.req else "BRIEFING"

    def budget_review(self) -> str:
        repo, req = self.o.deps.repo, self.req
        position = repo.get_budget_position(req.fund_id) if req else None
        if req is None or position is None:
            return "POLICY_REVIEW"
        risk = compute_variance(position, repo.as_of(), self.o.deps.cfg).risk_level
        result = self.o.run_agent(BUDGET, {"fund_id": req.fund_id}, self.o.context())
        self.budget = self.o.verify_budget(result, req.fund_id, risk)
        return "POLICY_REVIEW"

    def policy_review(self) -> str:
        task = {
            "workflow": "WF2",
            "requisition_id": self.requisition_id,
            "deterministic_findings": [f.model_dump(mode="json") for f in self.check_findings],
        }
        result = self.o.run_agent(POLICY, task, self.o.context())
        if isinstance(result.output, PolicyOutput):
            self.policy = result.output
            cited = [c for a in result.output.assessments for c in a.citations]
            self.citations = self.o.verify_citations(cited, result)
        return "BRIEFING"

    def final_findings(self) -> list[Finding]:
        return merge_findings(list(self.check_findings) + list(self.o.guard_findings))

    def _packet(self, findings: list[Finding]) -> dict[str, Any]:
        req = self.req
        fund = self.o.deps.repo.get_fund(req.fund_id) if req else None
        checklist = requisition_checklist(req, fund, findings, self.o.deps.cfg) if req else []
        return {
            "workflow": "WF2",
            "subject": {"type": "requisition", "id": self.requisition_id},
            "outcome": decide_outcome(findings),
            "findings": [f.model_dump(mode="json") for f in findings],
            "required_documents": required_documents(findings),
            "checklist": [c.model_dump(mode="json") for c in checklist],
            "requisition": req.model_dump(mode="json") if req else None,
            "budget": self.budget,
            "citations": self.citations,
            "policy": self.policy.model_dump(mode="json") if self.policy else None,
            "synthetic": True,
            "notice": SYNTHETIC_NOTICE,
        }

    def briefing_state(self) -> str:
        findings = self.final_findings()
        packet = self._packet(findings)
        outcome = packet["outcome"]
        ctx = self.o.context(deterministic_outcome=outcome, findings=findings,
                             required_role=REQUIRED_ROLE, packet_base=packet)  # fmt: skip
        missing = [c["item"] for c in packet["checklist"] if c["status"] == "missing"]
        task = {
            "workflow": "WF2",
            "subject_id": self.requisition_id,
            "deterministic_outcome": outcome,
            "findings": packet["findings"],
            "required_documents": packet["required_documents"],
            "context_summary": " ".join(s for s in (
                f"Missing documents: {', '.join(missing)}." if missing else "",
                self.budget["summary"] if self.budget else "",
                self.policy.summary if self.policy else "",
            ) if s),
        }  # fmt: skip
        result = self.o.run_agent(BRIEFING, task, ctx)
        findings = self.final_findings()  # the briefing agent itself may have failed closed
        packet = self._packet(findings)
        outcome = packet["outcome"]
        self.briefing = self.o.check_briefing(result.output, outcome)
        approval = self.o.ensure_approval(ctx, outcome, REQUIRED_ROLE, packet)
        self.approval_id = approval.id
        return "AWAITING_HUMAN"

    def run(self) -> WorkflowResult:
        handlers: dict[str, Callable[[], str]] = {
            "INTAKE": self.intake,
            "CHECKING": self.checking,
            "BUDGET_REVIEW": self.budget_review,
            "POLICY_REVIEW": self.policy_review,
            "BRIEFING": self.briefing_state,
        }
        state = "INTAKE"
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
        packet = self._packet(findings)
        result = WorkflowResult(
            run_id=self.o.run.id,
            correlation_id=self.o.run.correlation_id,
            workflow="WF2",
            subject_type="requisition",
            subject_id=self.requisition_id,
            state=self.o.run.state,
            outcome=outcome,
            findings=findings,
            approval_id=self.approval_id,
            agents=self.o.summaries(),
            briefing=self.briefing,
            citations=self.citations,
            safety=self.o.safety,
            details={"checklist": packet["checklist"], "required_documents": packet["required_documents"]},
            latency_s=self.o.elapsed(),
        )  # fmt: skip
        self.o.run.result = result.model_dump(mode="json")
        self.o.deps.store.save_run(self.o.run)
        self.o.audit("workflow_completed", {"outcome": outcome, "approval_id": self.approval_id})
        return result


@isolated_context
def run_wf2(
    deps: Deps, requisition_id: str, requested_by: str, idempotency_key: str | None = None
) -> WorkflowResult:
    """Idempotent per requisition (or explicit key): a repeat returns the stored run."""
    key = idempotency_key or f"wf2:{requisition_id}"
    existing = deps.store.get_run_by_key(key)
    if existing is not None and existing.result:
        return WorkflowResult.model_validate({**existing.result, "reused": True})
    run = RunRec(workflow="WF2", subject_type="requisition", subject_id=requisition_id,
                 idempotency_key=key)  # fmt: skip
    deps.store.save_run(run)
    wf = WF2(deps, run, requisition_id)
    wf.o.audit("workflow_started", {"requested_by": requested_by})
    return wf.run()
