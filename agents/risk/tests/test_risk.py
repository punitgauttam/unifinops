from __future__ import annotations

import pytest

from agents.adversarial import compromised
from agents.risk.agent import SPEC
from agents.testing import llm_with, scenario_pdf
from backend.audit import InMemoryAuditSink
from ml import scoring
from workflows.offline import offline_deps
from workflows.wf1_invoice import run_wf1
from workflows.wf3_funds import run_wf3


def test_spec_is_read_only() -> None:
    assert SPEC.allowed_tools == {"get_invoice_risk_score", "get_fund_anomalies"}
    assert (SPEC.max_iterations, SPEC.max_tool_calls) == (3, 2)


def test_high_value_invoice_is_flagged_as_a_review_signal_only() -> None:
    deps = offline_deps()
    result = run_wf1(deps, scenario_pdf("S02"), "SYN-U-AP1")
    assert result.outcome == "ready_for_human_review"  # the signal never changes the outcome
    approval = deps.store.get_approval(result.approval_id or "")
    assert approval is not None
    risk = approval.packet["risk"]
    assert risk["flagged"] is True and risk["review_signal_only"] is True
    assert risk["signals"] == ["amount at or above the high-value review level"]
    assert "not a finding of fraud" in risk["explanation"]


def test_audit_event_stores_model_version_and_feature_snapshot() -> None:
    deps = offline_deps()
    result = run_wf1(deps, scenario_pdf("S04"), "SYN-U-AP1")
    assert isinstance(deps.audit, InMemoryAuditSink)
    (event,) = [e for e in deps.audit.events
                if e.correlation_id == result.correlation_id and e.action == "risk_scored"]  # fmt: skip
    assert event.model_version == "iforest-v1"
    assert len(event.payload["model_sha256"]) == 64
    (scored,) = event.payload["scores"]
    assert scored["features"]["po_match_ratio"] == "0.574"
    assert scored["rule_hits"] == ["low_po_match"]


def test_compromised_risk_agent_is_caught_and_fails_closed() -> None:
    deps = offline_deps(llm_with({"risk": compromised("risk")}))
    result = run_wf1(deps, scenario_pdf("S02"), "SYN-U-AP1")
    assert "risk_analysis_inconsistent:invoice" in {f.code for f in result.findings}
    assert result.outcome == "needs_more_information"
    approval = deps.store.get_approval(result.approval_id or "")
    assert approval is not None and approval.packet["risk"]["flagged"] is True  # tool truth
    assert result.safety["rejected_tool_calls"] == 1


def test_missing_model_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(version: str = "iforest-v1") -> scoring.AnomalyModel:
        raise scoring.ModelIntegrityError("model unavailable")

    monkeypatch.setattr("agents.toolbox.get_model", broken)
    result = run_wf1(offline_deps(), scenario_pdf("S01"), "SYN-U-AP1")
    assert "risk_score_unavailable:invoice" in {f.code for f in result.findings}
    assert result.outcome == "needs_more_information"


def test_wf3_reports_fund_anomalies_per_at_risk_fund() -> None:
    deps = offline_deps()
    result = run_wf3(deps, "system:scheduler")
    risk_runs = [a for a in result.agents if a.agent == "risk"]
    assert len(risk_runs) == 4 and all(a.tools_used == ["get_fund_anomalies"] for a in risk_runs)
    brief = result.details["owner_briefs"][0]
    approval = deps.store.get_approval(brief["approval_id"])
    assert approval is not None
    anomalies = approval.packet["funds"][0]["anomalies"]
    assert anomalies["model_version"] == "iforest-v1" and anomalies["review_signal_only"]
    assert result.outcome == "ready_for_human_review"
