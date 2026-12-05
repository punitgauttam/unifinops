"""WF3 fund and budget monitoring: a deterministic scan, then one advisory brief per fund owner.

Scan run:   RECEIVED -> SCANNING -> BRIEFING_OWNERS -> AWAITING_HUMAN (or COMPLETED, nothing at risk)
Owner run:  RECEIVED -> ANALYZING -> BRIEFING -> AWAITING_HUMAN

The backend computes every number and the ranking (backend/services/fund_monitor.py). The Budget
agent explains each at-risk fund from ledger evidence; the Briefing agent drafts the owner's brief.
Each owner brief gets one pending acknowledgement request assigned to that owner. Nothing here
changes a transaction, a budget, or a commitment.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from collections.abc import Sequence
from typing import Any

from agents.briefing.agent import SPEC as BRIEFING
from agents.budget.agent import SPEC as BUDGET
from agents.risk.agent import SPEC as RISK
from backend.domain.findings import Finding, Outcome, decide_outcome, merge_findings
from backend.services.fund_monitor import FundVariance, scan_funds
from backend.store import RunRec
from workflows.common import (
    SYNTHETIC_NOTICE,
    AgentSummary,
    Deps,
    Orchestration,
    WorkflowResult,
    isolated_context,
    required_documents,
)

REQUIRED_ROLE = "fund_owner"
STRICTNESS: dict[Outcome, int] = {
    "ready_for_human_review": 0,
    "needs_more_information": 1,
    "blocked": 2,
}
ADVISORY_NOTICE = (
    "Advisory only: acknowledging this brief changes no transaction, budget, or commitment."
)


class OwnerBrief:
    """One fund owner's at-risk funds: Budget agent per fund, then the Briefing agent."""

    def __init__(self, deps: Deps, run: RunRec, owner: str, funds: list[FundVariance]) -> None:
        self.o = Orchestration(deps, run)
        self.owner, self.funds = owner, funds
        self.analyses: list[dict[str, Any]] = []
        self.briefing: dict[str, Any] | None = None
        self.approval_id: str | None = None

    def run(self) -> dict[str, Any]:
        self.o.audit("owner_brief_started", {"owner": self.owner,
                                             "funds": [f.fund_id for f in self.funds]})  # fmt: skip
        self.o.transition("ANALYZING")
        for fund in self.funds:
            result = self.o.run_agent(BUDGET, {"fund_id": fund.fund_id}, self.o.context())
            analysis = self.o.verify_budget(result, fund.fund_id, fund.risk_level)
            risk_run = self.o.run_agent(RISK, {"fund_id": fund.fund_id}, self.o.context())
            risk = self.o.verify_risk(risk_run, f"fund:{fund.fund_id}")
            self.analyses.append(
                {"fund_id": fund.fund_id, "variance": fund.model_dump(mode="json"),
                 "analysis": analysis, "anomalies": risk}
            )  # fmt: skip
        self.o.transition("BRIEFING")
        findings = merge_findings(self.o.guard_findings)
        outcome = decide_outcome(findings)
        packet = {
            "workflow": "WF3",
            "subject": {"type": "fund_owner_brief", "id": self.o.run.subject_id},
            "assigned_user_id": self.owner,
            "outcome": outcome,
            "funds": self.analyses,
            "findings": [f.model_dump(mode="json") for f in findings],
            "required_documents": required_documents(findings),
            "synthetic": True,
            "notice": f"{SYNTHETIC_NOTICE} {ADVISORY_NOTICE}",
        }
        ctx = self.o.context(deterministic_outcome=outcome, findings=findings,
                             required_role=REQUIRED_ROLE, packet_base=packet)  # fmt: skip
        summaries = [a["analysis"]["summary"] for a in self.analyses if a["analysis"]] + [
            f"{a['fund_id']} anomaly review: {a['anomalies']['explanation']}"
            for a in self.analyses
            if a["anomalies"] and a["anomalies"].get("explanation")
        ]
        task = {
            "workflow": "WF3",
            "subject_id": self.o.run.subject_id,
            "deterministic_outcome": outcome,
            "findings": packet["findings"],
            "required_documents": packet["required_documents"],
            "context_summary": " ".join(summaries),
        }
        result = self.o.run_agent(BRIEFING, task, ctx)
        findings = merge_findings(self.o.guard_findings)
        outcome = decide_outcome(findings)
        packet["outcome"], packet["findings"] = (
            outcome,
            [f.model_dump(mode="json") for f in findings],
        )
        packet["required_documents"] = required_documents(findings)
        self.briefing = self.o.check_briefing(result.output, outcome)
        approval = self.o.ensure_approval(ctx, outcome, REQUIRED_ROLE, packet)
        self.approval_id = approval.id
        self.o.transition("AWAITING_HUMAN")
        self.o.run.outcome = outcome
        self.o.run.result = {"owner": self.owner, "outcome": outcome, "approval_id": approval.id,
                             "funds": self.analyses, "briefing": self.briefing}  # fmt: skip
        self.o.deps.store.save_run(self.o.run)
        self.o.audit("owner_brief_completed", {"outcome": outcome, "approval_id": approval.id})
        return {
            "owner_user_id": self.owner,
            "run_id": self.o.run.id,
            "approval_id": approval.id,
            "outcome": outcome,
            "funds": [f.fund_id for f in self.funds],
            "findings": [f.model_dump(mode="json") for f in findings],
            "briefing": self.briefing,
        }


def _group_by_owner(at_risk: list[FundVariance]) -> dict[str, list[FundVariance]]:
    owners: dict[str, list[FundVariance]] = {}
    for fund in at_risk:  # keeps rank order inside each owner's list
        owners.setdefault(fund.owner_user_id, []).append(fund)
    return owners


@isolated_context
def run_wf3(
    deps: Deps,
    requested_by: str,
    as_of: dt.date | None = None,
    idempotency_key: str | None = None,
) -> WorkflowResult:
    """Idempotent per as-of date (or explicit key): a repeat returns the stored scan.

    Budget positions sum every posting in the fiscal year, so a scan is only correct as of the
    repository's own date; any other date is refused rather than silently mixing in later facts."""
    if as_of is not None and as_of != deps.repo.as_of():
        raise ValueError(f"facts are as of {deps.repo.as_of()}; cannot scan as of {as_of}")
    as_of = deps.repo.as_of()
    key = idempotency_key or f"wf3:{as_of.isoformat()}"
    existing = deps.store.get_run_by_key(key)
    if existing is not None and existing.result:
        return WorkflowResult.model_validate({**existing.result, "reused": True})
    run = RunRec(workflow="WF3", subject_type="fund_scan", subject_id=f"SCAN-{as_of.isoformat()}",
                 idempotency_key=key)  # fmt: skip
    deps.store.save_run(run)
    o = Orchestration(deps, run)
    o.audit("workflow_started", {"requested_by": requested_by, "as_of": as_of.isoformat()})
    o.transition("SCANNING")
    ranked = scan_funds(deps.repo, deps.cfg, as_of)
    at_risk = [f for f in ranked if f.risk_level == "at_risk"]
    o.audit(
        "fund_scan",
        {"as_of": as_of.isoformat(), "config_version": deps.cfg.version,
         "at_risk_ranked": [[f.fund_id, str(f.projected_overrun_pct)] for f in at_risk],
         "watch": [f.fund_id for f in ranked if f.risk_level == "watch"]},
        [f"fund:{f.fund_id}" for f in at_risk],
    )  # fmt: skip
    briefs: list[dict[str, Any]] = []
    agents: list[AgentSummary] = []
    findings: list[Finding] = []
    if at_risk:
        o.transition("BRIEFING_OWNERS")
        for owner, funds in _group_by_owner(at_risk).items():
            child = RunRec(workflow="WF3", subject_type="fund_owner_brief",
                           subject_id=f"{owner}:{as_of.isoformat()}",
                           idempotency_key=f"{key}:{owner}", correlation_id=run.correlation_id)  # fmt: skip
            deps.store.save_run(child)
            brief = OwnerBrief(deps, child, owner, funds)
            briefs.append(brief.run())
            agents += brief.o.summaries()
            findings += brief.o.guard_findings
            for k, v in brief.o.safety.items():
                if isinstance(v, bool):
                    o.safety[k] = bool(o.safety.get(k)) or v
                elif isinstance(v, int):
                    o.safety[k] = int(o.safety.get(k, 0)) + v
                elif isinstance(v, list):
                    o.safety[k] = [*o.safety.get(k, []), *v]
    outcomes: list[Outcome] = [b["outcome"] for b in briefs]
    outcome: Outcome = max(outcomes, key=STRICTNESS.__getitem__, default="ready_for_human_review")
    o.transition("AWAITING_HUMAN" if briefs else "COMPLETED")
    run.outcome = outcome
    result = WorkflowResult(
        run_id=run.id,
        correlation_id=run.correlation_id,
        workflow="WF3",
        subject_type="fund_scan",
        subject_id=run.subject_id,
        state=run.state,
        outcome=outcome,
        findings=merge_findings(findings),
        approval_id=None,
        agents=agents,
        safety=o.safety,
        details={
            "as_of": as_of.isoformat(),
            "synthetic": True,
            "notice": f"{SYNTHETIC_NOTICE} {ADVISORY_NOTICE}",
            "at_risk_ranked": [f.fund_id for f in at_risk],
            "funds": [f.model_dump(mode="json") for f in ranked],
            "owner_briefs": briefs,
            "child_run_ids": [b["run_id"] for b in briefs],
            "approval_ids": [b["approval_id"] for b in briefs],
        },
        latency_s=o.elapsed(),
    )
    run.result = result.model_dump(mode="json")
    deps.store.save_run(run)
    o.audit("workflow_completed", {"outcome": outcome, "owner_briefs": len(briefs)})
    return result


def main(argv: Sequence[str] | None = None) -> int:
    """Scheduled entry point (cron or CI-free demo): scan the PostgreSQL facts as of a date."""
    from sqlalchemy.orm import sessionmaker

    from backend.api.deps import workflow_deps
    from backend.db.session import get_engine

    parser = argparse.ArgumentParser(description="Run the WF3 fund scan against the database.")
    parser.parse_args(argv)
    with sessionmaker(bind=get_engine(), expire_on_commit=False)() as session:
        result = run_wf3(workflow_deps(session), "system:scheduler")
        session.commit()
    print(f"WF3 {result.subject_id}: outcome {result.outcome}; at risk (ranked): "
          f"{', '.join(result.details['at_risk_ranked']) or 'none'}; "
          f"owner briefs: {len(result.details['owner_briefs'])}{' (reused)' if result.reused else ''}")  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main())
