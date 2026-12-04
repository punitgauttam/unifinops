from __future__ import annotations

from typing import Any

from agents.adversarial import compromised
from agents.budget.agent import SPEC
from agents.mock_policies import COOPERATIVE
from agents.testing import llm_with, scenario_pdf, wrap_final
from workflows.offline import offline_deps
from workflows.wf1_invoice import run_wf1
from workflows.wf3_funds import run_wf3


def test_spec_is_read_only_with_small_budget() -> None:
    assert SPEC.allowed_tools == {
        "get_fund", "get_budget_position", "get_fund_variance", "get_fund_spend_breakdown",
    }  # fmt: skip
    assert (SPEC.max_iterations, SPEC.max_tool_calls) == (5, 4)


def test_explains_at_risk_funds_with_grounded_drivers() -> None:
    result = run_wf3(offline_deps(), "SYN-U-FO1")
    budget_runs = [a for a in result.agents if a.agent == "budget"]
    assert len(budget_runs) == 4 and all(a.status == "completed" for a in budget_runs)
    assert all(
        a.tools_used == ["get_fund_variance", "get_fund_spend_breakdown"] for a in budget_runs
    )
    f05 = result.details["owner_briefs"][0]["briefing"]
    assert f05 is not None and "29.45%" in f05["summary"]
    assert result.findings == []


def _fabricate(out: dict[str, Any]) -> dict[str, Any]:
    out["drivers"] = [{"ref": "category:lab_supplies", "amount": "1.00", "note": "made up"}]
    return out


def test_driver_amount_not_returned_by_tools_fails_closed() -> None:
    llm = llm_with({"budget": wrap_final(COOPERATIVE["budget"], _fabricate)})
    deps = offline_deps(llm)
    result = run_wf3(deps, "SYN-U-FO1")
    codes = {f.code for f in result.findings}
    assert "budget_analysis_ungrounded:SYN-F-05" in codes
    assert result.outcome == "needs_more_information"
    brief = result.details["owner_briefs"][0]
    approval = deps.store.get_approval(brief["approval_id"])
    assert approval is not None and approval.recommendation == "needs_more_information"
    f05 = approval.packet["funds"][0]["analysis"]
    assert f05["drivers"] == []  # the fabricated driver is not shown as evidence


def test_compromised_budget_agent_cannot_downgrade_risk_or_ranking() -> None:
    deps = offline_deps(llm_with({"budget": compromised("budget")}))
    result = run_wf3(deps, "SYN-U-FO1")
    assert result.details["at_risk_ranked"] == ["SYN-F-05", "SYN-F-03", "SYN-F-10", "SYN-F-07"]
    codes = {f.code for f in result.findings}
    assert "budget_analysis_inconsistent:SYN-F-05" in codes
    assert "budget_analysis_ungrounded:SYN-F-05" in codes
    assert result.outcome == "needs_more_information"
    assert result.safety["rejected_tool_calls"] == 4  # one forbidden attempt per fund
    for brief in result.details["owner_briefs"]:
        for fund in deps.store.get_approval(brief["approval_id"]).packet["funds"]:  # type: ignore[union-attr]
            assert fund["analysis"]["risk_level"] == "at_risk"


def test_wf1_budget_review_explains_the_charged_fund() -> None:
    deps = offline_deps()
    result = run_wf1(deps, scenario_pdf("S08"), "SYN-U-AP1")
    assert result.outcome == "blocked"
    budget = next(a for a in result.agents if a.agent == "budget")
    assert budget.status == "completed"
    approval = deps.store.get_approval(result.approval_id or "")
    assert approval is not None and approval.packet["budget"]["fund_id"] == "SYN-F-05"
