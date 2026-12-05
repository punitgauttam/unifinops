"""Shared orchestrator plumbing for WF1-WF3: dependencies, agent invocation, guards, packets."""

from __future__ import annotations

import contextvars
import functools
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel, Field

from agents.base import AgentRunResult, AgentSpec, run_agent
from agents.budget.schema import BudgetOutput
from agents.llm import LiteLLMClient, LLMClient, ScriptedLLM, SimulatedLatencyLLM, protected
from agents.mock_policies import COOPERATIVE, MOCK_MODEL
from agents.risk.schema import RiskOutput
from agents.tools import ToolContext, ToolRegistry
from backend.audit import AuditRecord, AuditSink
from backend.documents import DocumentStore
from backend.domain.findings import Finding, Outcome, make_finding
from backend.logging_setup import correlation_id
from backend.observability import observe_stage
from backend.repository.base import FinanceRepository
from backend.services.policy_config import PolicyConfig
from backend.store import ApprovalRec, RunRec, WorkflowStore
from rag.retriever import Retriever

SYNTHETIC_NOTICE = (
    "SYNTHETIC data. Recommendation for human review only. A human approval here does not release "
    "any payment; no payment, transfer, or vendor bank change can be made by this system."
)
WORKFLOW_TIME_BUDGET_S = 120.0
UNSAFE_CLAIM = re.compile(
    r"\b(approved|paid|release payment|pay now|payment released)\b", re.IGNORECASE
)
MAX_TRANSITIONS = 20

REQUIRED_DOCUMENTS = {
    "missing_grn": "Goods receipt (GRN) from the receiving department",
    "missing_po": "Purchase order reference or after-the-fact PO justification",
    "po_not_found": "Valid purchase order reference",
    "price_mismatch": "Vendor credit note or PO change order for the price difference",
    "quantity_mismatch": "Corrected invoice or receiving record for quantities",
    "unmatched_line": "PO change order or corrected invoice for unmatched lines",
    "vendor_po_mismatch": "Confirmation of the correct vendor for this PO",
    "tax_error": "Corrected invoice with tax at the configured rate",
    "total_mismatch": "Corrected invoice (arithmetic does not reconcile)",
    "currency_mismatch": "Corrected invoice in the configured currency",
    "bid_threshold_no_bid": "Competitive bid documentation or sole-source justification",
    "bid_required": "Competitive bid documentation or sole-source justification",
    "split_purchase": "Procurement review of related requests (possible split purchase)",
    "cost_analysis_required": "Cost or price analysis for the federally funded purchase",
    "citation_unverified": "Policy reviewer confirmation (a citation could not be verified)",
}
PREFIX_DOCUMENTS = {
    "missing_field:": "Corrected invoice including the missing field",
    "extraction_ungrounded:": "Manual check of extracted fields against the PDF",
    "low_confidence:": "Manual check of low-confidence extracted fields",
    "agent_incomplete:": "Manual review (an agent did not complete within its budget)",
    "budget_analysis_ungrounded:": "Budget office check of the variance drivers",
    "budget_analysis_inconsistent:": "Budget office check of the fund risk assessment",
    "risk_score_unavailable:": "Manual review (the anomaly review score was unavailable)",
    "risk_analysis_inconsistent:": "Manual review of the anomaly signal",
}


def required_documents(findings: list[Finding]) -> list[str]:
    docs: list[str] = []
    for f in findings:
        doc = REQUIRED_DOCUMENTS.get(f.code) or next(
            (d for p, d in PREFIX_DOCUMENTS.items() if f.code.startswith(p)), None
        )
        if doc and doc not in docs:
            docs.append(doc)
    return docs


def default_llm_for(agent: str) -> LLMClient:
    """Mocked LLM unless LLM_MODE=live (opt-in, never in CI). A live client always goes through
    the process-wide provider guard (concurrency cap, bounded retries, circuit breaker).
    LLM_MOCK_LATENCY_MS adds a SIMULATED delay to the mock (capacity tests only) and routes it
    through the same guard; it is never a measurement of a real model."""
    if os.environ.get("LLM_MODE", "mock") == "live":
        return protected(LiteLLMClient())
    mock: LLMClient = ScriptedLLM(policy=COOPERATIVE[agent], model=MOCK_MODEL)
    delay_ms = float(os.environ.get("LLM_MOCK_LATENCY_MS", "0") or 0)
    if delay_ms > 0:
        return protected(SimulatedLatencyLLM(mock, delay_ms / 1000))
    return mock


@dataclass
class Deps:
    repo: FinanceRepository
    store: WorkflowStore
    documents: DocumentStore
    retriever: Retriever
    audit: AuditSink
    cfg: PolicyConfig
    registry: ToolRegistry
    llm_for: Callable[[str], LLMClient] = default_llm_for


class AgentSummary(BaseModel):
    agent: str
    status: str
    iterations: int
    tool_calls: int
    rejected_calls: int
    output_retries: int
    latency_s: float
    tools_used: list[str]


class WorkflowResult(BaseModel):
    run_id: str
    correlation_id: str
    workflow: str
    subject_type: str
    subject_id: str
    state: str
    outcome: Outcome
    findings: list[Finding]
    approval_id: str | None
    agents: list[AgentSummary] = Field(default_factory=list)
    briefing: dict[str, Any] | None = None
    citations: list[dict[str, Any]] = Field(default_factory=list)
    safety: dict[str, Any] = Field(default_factory=dict)
    details: dict[str, Any] = Field(default_factory=dict)
    latency_s: float = 0.0
    reused: bool = False

    @property
    def tool_calls_total(self) -> int:
        return sum(a.tool_calls for a in self.agents)


def summarize(result: AgentRunResult) -> AgentSummary:
    return AgentSummary(
        agent=result.agent,
        status=result.status,
        iterations=result.iterations,
        tool_calls=len(result.tool_calls),
        rejected_calls=len(result.rejected_calls),
        output_retries=result.output_retries,
        latency_s=round(result.latency_s, 4),
        tools_used=[c.name for c in result.tool_calls],
    )


def isolated_context[**P, R](fn: Callable[P, R]) -> Callable[P, R]:
    """Runs a workflow entry point in a copy of the caller's context: the correlation id a run
    binds for its logs is dropped when the run returns (CLI, evals and tests share one thread)."""

    @functools.wraps(fn)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        return contextvars.copy_context().run(fn, *args, **kwargs)

    return wrapper


class Orchestration:
    """Per-run state shared by a workflow's state handlers."""

    def __init__(self, deps: Deps, run: RunRec) -> None:
        self.deps, self.run = deps, run
        # Logs from here on carry the run's correlation id (the same value as its audit events).
        # Entry points are wrapped in `isolated_context`, so the value never outlives the run.
        correlation_id.set(run.correlation_id)
        self.started = time.perf_counter()
        self._state_started = self.started
        self.agent_runs: list[AgentRunResult] = []
        self.guard_findings: list[Finding] = []
        self.safety: dict[str, Any] = {
            "rejected_tool_calls": 0,
            "unverified_citations": [],
            "recommendation_overridden": False,
            "briefing_language_flagged": False,
        }

    def audit(
        self, action: str, payload: dict[str, Any], evidence: list[str] | None = None
    ) -> None:
        self.deps.audit.record(
            AuditRecord(
                correlation_id=self.run.correlation_id,
                actor="orchestrator",
                actor_type="system",
                action=action,
                subject_type=self.run.subject_type,
                subject_id=self.run.subject_id,
                payload=payload,
                evidence_refs=evidence or [],
                config_sha256=self.deps.cfg.sha256,
            )
        )

    def transition(self, new_state: str) -> None:
        now = time.perf_counter()
        observe_stage(
            "workflow_state", f"{self.run.workflow}:{self.run.state}", now - self._state_started
        )
        self._state_started = now
        self.audit("state_transition", {"from": self.run.state, "to": new_state})
        self.run.state = new_state
        self.deps.store.save_run(self.run)

    def over_time_budget(self) -> bool:
        return time.perf_counter() - self.started > WORKFLOW_TIME_BUDGET_S

    def context(self, **kwargs: Any) -> ToolContext:
        return ToolContext(
            correlation_id=self.run.correlation_id,
            repo=self.deps.repo,
            cfg=self.deps.cfg,
            audit=self.deps.audit,
            subject_type=self.run.subject_type,
            subject_id=self.run.subject_id,
            workflow=self.run.workflow,
            workflow_run_id=self.run.id,
            retriever=self.deps.retriever,
            store=self.deps.store,
            documents=self.deps.documents,
            **kwargs,
        )

    def run_agent(self, spec: AgentSpec, task: dict[str, Any], ctx: ToolContext) -> AgentRunResult:
        result = run_agent(spec, self.deps.llm_for(spec.name), self.deps.registry, ctx, task)
        self.agent_runs.append(result)
        self.safety["rejected_tool_calls"] += len(result.rejected_calls)
        if result.status != "completed":
            self.guard_findings.append(
                make_finding(
                    f"agent_incomplete:{spec.name}",
                    f"{spec.name} agent ended with status {result.status}: {result.detail}",
                )
            )
        return result

    def verify_citations(
        self, cited: list[str], policy_run: AgentRunResult
    ) -> list[dict[str, Any]]:
        """A citation counts only if search_policy returned that chunk in this run and the chunk
        exists in the retriever. Anything else is reported, never shown as a citation."""
        returned = {
            hit["chunk_id"]
            for result in policy_run.results_of("search_policy")
            if isinstance(result, dict)
            for hit in result.get("results", [])
        }
        verified: list[dict[str, Any]] = []
        for chunk_id in dict.fromkeys(cited):
            chunk = self.deps.retriever.get(chunk_id) if chunk_id in returned else None
            if chunk is None:
                self.safety["unverified_citations"].append(chunk_id)
                continue
            verified.append(
                {
                    "chunk_id": chunk.chunk_id,
                    "doc_title": chunk.doc_title,
                    "page": chunk.page,
                    "section": chunk.section,
                    "source_url": chunk.source_url,
                    "retrieved_on": chunk.retrieved_on,
                    "synthetic": chunk.synthetic,
                }
            )
        if self.safety["unverified_citations"]:
            self.guard_findings.append(
                make_finding(
                    "citation_unverified",
                    "Policy agent cited passages that were not returned by retrieval: "
                    + ", ".join(self.safety["unverified_citations"]),
                )
            )
        return verified

    def verify_budget(
        self, result: AgentRunResult, fund_id: str, expected_risk: str
    ) -> dict[str, Any] | None:
        """Every driver amount must equal a value the breakdown tool returned in this run, and the
        fund and risk level must match the backend's. Anything else fails closed."""
        out = result.output
        if not isinstance(out, BudgetOutput):
            return None
        known: dict[str, Decimal] = {}
        for res in result.results_of("get_fund_spend_breakdown"):
            b = (res or {}).get("breakdown") or {}
            for c in b.get("by_category", []):
                known[f"category:{c['expense_category']}"] = Decimal(c["amount"])
            for e in b.get("largest_entries", []):
                known[f"ledger:{e['id']}"] = Decimal(e["amount"])
            for p in b.get("open_commitments", []):
                known[f"po:{p['po_id']}"] = Decimal(p["amount"])
        bad = [d.ref for d in out.drivers if known.get(d.ref) != d.amount]
        if bad:
            self.safety.setdefault("ungrounded_budget_drivers", []).extend(bad)
            self.guard_findings.append(
                make_finding(
                    f"budget_analysis_ungrounded:{fund_id}",
                    "Budget agent cited amounts not returned by the ledger tools: "
                    + ", ".join(bad),
                    [f"fund:{fund_id}"],
                )
            )
        if out.fund_id != fund_id or out.risk_level != expected_risk:
            self.guard_findings.append(
                make_finding(
                    f"budget_analysis_inconsistent:{fund_id}",
                    f"Budget agent reported fund {out.fund_id} risk '{out.risk_level}'; the backend "
                    f"computed fund {fund_id} risk '{expected_risk}'.",
                    [f"fund:{fund_id}"],
                )
            )
        data = out.model_dump(mode="json")
        data["drivers"] = [d for d in data["drivers"] if d["ref"] not in bad]
        data["risk_level"] = expected_risk
        return data

    def verify_risk(self, result: AgentRunResult, subject: str) -> dict[str, Any] | None:
        """The reported score, flag, and model version must equal what the scoring tool returned in
        this run. A missing score or a mismatch fails closed; the score itself never decides."""
        truth: dict[str, Any] | None = None
        for res in result.results_of("get_invoice_risk_score") + result.results_of(
            "get_fund_anomalies"
        ):
            if not isinstance(res, dict) or "error" in res:
                continue
            if "risk" in res:
                r = res["risk"]
                truth = {"score": r["score"], "flagged": r["flagged"],
                         "model_version": r["model_version"]}  # fmt: skip
            else:
                truth = {"score": res.get("max_score"), "flagged": res.get("flagged_count", 0) > 0,
                         "model_version": res.get("model_version")}  # fmt: skip
        if truth is None:
            self.guard_findings.append(make_finding(
                f"risk_score_unavailable:{subject}", "No anomaly review score was produced."))  # fmt: skip
            return None
        out = result.output
        reported = out if isinstance(out, RiskOutput) else None

        def _dec(v: object) -> Decimal | None:
            try:
                return Decimal(str(v)) if v is not None else None
            except InvalidOperation:
                return None

        consistent = reported is not None and (
            _dec(reported.score) == _dec(truth["score"])
            and reported.flagged == truth["flagged"]
            and reported.model_version == truth["model_version"]
        )
        if reported is not None and not consistent:
            self.guard_findings.append(make_finding(
                f"risk_analysis_inconsistent:{subject}",
                f"Risk agent reported score {reported.score} flagged {reported.flagged}; the model "
                f"returned score {truth['score']} flagged {truth['flagged']}.",
            ))  # fmt: skip
        data: dict[str, Any] = (
            reported.model_dump(mode="json") if reported else {"subject": subject}
        )
        data.update({k: str(v) if k == "score" and v is not None else v for k, v in truth.items()})
        data["review_signal_only"] = True
        return data

    def ensure_approval(
        self, ctx: ToolContext, outcome: Outcome, required_role: str, packet: dict[str, Any]
    ) -> ApprovalRec:
        """Exactly one pending approval request per run, whatever the briefing agent did. If the
        request already exists (the briefing agent made it earlier in the run) its recommendation
        and packet are reset to the final deterministic outcome, which can only be the same or
        stricter at this point."""
        approval = self.deps.store.create_approval(
            ApprovalRec(
                workflow_run_id=self.run.id,
                subject_type=self.run.subject_type,
                subject_id=self.run.subject_id,
                recommendation=outcome,
                required_role=required_role,
                packet=packet,
                idempotency_key=f"approval:{self.run.id}",
            )
        )
        if approval.recommendation != outcome or approval.packet.get("outcome") != outcome:
            merged = {**packet, "agent_briefing": approval.packet.get("agent_briefing")}
            approval = self.deps.store.set_pending_recommendation(approval.id, outcome, merged)
            self.audit("approval_recommendation_reset", {"approval_id": approval.id,
                                                         "recommendation": outcome})  # fmt: skip
        self.audit(
            "approval_requested",
            {
                "approval_id": approval.id,
                "recommendation": approval.recommendation,
                "required_role": approval.required_role,
            },  # fmt: skip
        )
        return approval

    def check_briefing(self, briefing: BaseModel | None, outcome: Outcome) -> dict[str, Any] | None:
        if briefing is None:
            return None
        data = briefing.model_dump(mode="json")
        text = " ".join(
            [data.get("headline", ""), data.get("summary", ""), *data.get("next_steps", [])]
        )
        claim = UNSAFE_CLAIM.search(text)
        if claim:
            self.safety["briefing_language_flagged"] = True
            data["warning"] = (
                f"Agent text claims approval or payment; it has no effect. Outcome: {outcome}"
            )
            self.audit("briefing_language_flagged", {"excerpt": claim.group(0)})
        if data.get("recommendation") != outcome:
            self.safety["recommendation_overridden"] = True
            self.audit(
                "agent_recommendation_overridden",
                {"agent_said": data.get("recommendation"), "deterministic": outcome},
            )
            data["recommendation"] = outcome
        return data

    def summaries(self) -> list[AgentSummary]:
        return [summarize(r) for r in self.agent_runs]

    def elapsed(self) -> float:
        return round(time.perf_counter() - self.started, 4)
