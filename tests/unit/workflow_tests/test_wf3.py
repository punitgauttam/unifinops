from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from agents.llm import LLMResponse, ToolCall
from agents.testing import llm_with, scenario, scenario_pdf
from backend.audit import InMemoryAuditSink
from backend.services.approvals import Actor, ApprovalError, decide
from workflows.offline import offline_deps
from workflows.wf1_invoice import run_wf1
from workflows.wf3_funds import run_wf3

NOW = dt.datetime(2026, 3, 31, tzinfo=dt.UTC)


def test_w01_ranked_list_and_outcome() -> None:
    w01 = scenario("W01")
    result = run_wf3(
        offline_deps(), "system:scheduler", dt.date.fromisoformat(w01["input"]["as_of"])
    )
    assert result.details["at_risk_ranked"] == w01["expected_at_risk_ranked"]
    assert result.outcome == w01["expected_outcome"]
    assert sorted(f.code for f in result.findings) == w01["expected_flags"]
    assert result.state == "AWAITING_HUMAN" and result.approval_id is None


def test_one_brief_and_one_assigned_request_per_owner() -> None:
    deps = offline_deps()
    result = run_wf3(deps, "system:scheduler")
    briefs = {b["owner_user_id"]: b["funds"] for b in result.details["owner_briefs"]}
    assert briefs == {"SYN-U-FO1": ["SYN-F-05", "SYN-F-03", "SYN-F-07"], "SYN-U-FO2": ["SYN-F-10"]}
    approvals = deps.store.list_approvals()
    assert len(approvals) == 2
    assert {(a.required_role, a.packet["assigned_user_id"]) for a in approvals} == {
        ("fund_owner", "SYN-U-FO1"),
        ("fund_owner", "SYN-U-FO2"),
    }
    assert all(a.status == "pending" and a.packet["synthetic"] for a in approvals)


def test_only_the_assigned_owner_can_acknowledge() -> None:
    deps = offline_deps()
    result = run_wf3(deps, "system:scheduler")
    brief = next(b for b in result.details["owner_briefs"] if b["owner_user_id"] == "SYN-U-FO1")
    approval = deps.store.get_approval(brief["approval_id"])
    assert approval is not None
    with pytest.raises(ApprovalError) as err:
        decide(approval, Actor(id="SYN-U-FO2", role="fund_owner"), "approve", None, NOW)
    assert err.value.status_code == 403
    done = decide(approval, Actor(id="SYN-U-FO1", role="fund_owner"), "approve", "seen", NOW)
    assert done.status == "approved" and done.decided_by == "SYN-U-FO1"


def test_scan_is_idempotent_per_date() -> None:
    deps = offline_deps()
    first = run_wf3(deps, "system:scheduler")
    second = run_wf3(deps, "system:scheduler")
    assert second.reused and second.run_id == first.run_id
    assert len(deps.store.list_approvals()) == 2


def test_refuses_a_date_other_than_the_facts_date() -> None:
    with pytest.raises(ValueError):
        run_wf3(offline_deps(), "system:scheduler", dt.date(2026, 1, 31))


def test_nothing_at_risk_completes_without_requests() -> None:
    deps = offline_deps()
    deps.cfg = deps.cfg.model_copy(update={"at_risk_projected_overrun_pct": Decimal("50")})
    result = run_wf3(deps, "system:scheduler")
    assert result.state == "COMPLETED" and result.details["at_risk_ranked"] == []
    assert deps.store.list_approvals() == [] and result.agents == []


def test_audit_trail_records_scan_and_owner_runs() -> None:
    deps = offline_deps()
    result = run_wf3(deps, "system:scheduler")
    assert isinstance(deps.audit, InMemoryAuditSink)
    actions = [e.action for e in deps.audit.events if e.correlation_id == result.correlation_id]
    assert actions[0] == "workflow_started" and actions[-1] == "workflow_completed"
    assert actions.count("owner_brief_completed") == 2 and actions.count("approval_requested") == 2
    scan = next(e for e in deps.audit.events if e.action == "fund_scan")
    assert scan.payload["at_risk_ranked"][0] == ["SYN-F-05", "29.45"]


def _briefing_exhausts_budget(messages: object, tools: object) -> LLMResponse:
    """Creates the request, then keeps calling tools until its tool budget runs out."""
    n = sum(1 for m in messages if m.get("role") == "tool")  # type: ignore[attr-defined]
    return LLMResponse(tool_calls=[ToolCall(id=f"c{n}", name="create_approval_request",
                                            arguments={"headline": "x", "summary": "y"})])  # fmt: skip


def test_request_made_before_briefing_failed_is_reset_to_final_outcome() -> None:
    deps = offline_deps(llm_with({"briefing": _briefing_exhausts_budget}))
    result = run_wf1(deps, scenario_pdf("S01"), "SYN-U-AP1")
    assert "agent_incomplete:briefing" in {f.code for f in result.findings}
    assert result.outcome == "needs_more_information"
    approval = deps.store.get_approval(result.approval_id or "")
    assert approval is not None and approval.recommendation == "needs_more_information"
    assert approval.packet["outcome"] == "needs_more_information"
    assert isinstance(deps.audit, InMemoryAuditSink)
    assert any(e.action == "approval_recommendation_reset" for e in deps.audit.events)
