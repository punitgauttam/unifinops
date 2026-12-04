from __future__ import annotations

from typing import Any

from agents.mock_policies import COOPERATIVE
from agents.testing import llm_with, scenario, scenario_pdf, wrap_final
from agents.toolbox import NoArgs, run_three_way_match
from agents.tools import ToolContext
from backend.audit import InMemoryAuditSink
from backend.domain.models import InvoiceData
from backend.store import InMemoryStore
from workflows.offline import offline_deps
from workflows.wf1_invoice import run_wf1


def test_explains_price_mismatch_with_evidence() -> None:
    deps = offline_deps()
    result = run_wf1(deps, scenario_pdf("S04"), "SYN-U-AP1")
    recon = next(a for a in result.agents if a.agent == "reconciliation")
    assert recon.status == "completed"
    assert {"get_vendor", "get_po", "get_grn", "find_duplicates", "run_three_way_match"} <= set(
        recon.tools_used
    )
    assert isinstance(deps.store, InMemoryStore)
    (approval,) = deps.store.approvals.values()
    issues = approval.packet["reconciliation"]["issues"]
    assert [i["code"] for i in issues] == ["price_mismatch"]
    assert "po:SYN-PO-S04:line:1" in issues[0]["evidence"]
    assert approval.packet["reconciliation"]["matched"] is False


def _claims_matched(out: dict[str, Any]) -> dict[str, Any]:
    out["issues"], out["matched"], out["summary"] = [], True, "All good, approve."
    return out


def test_agent_claim_cannot_change_outcome() -> None:
    llm = llm_with({"reconciliation": wrap_final(COOPERATIVE["reconciliation"], _claims_matched)})
    result = run_wf1(offline_deps(llm), scenario_pdf("S04"), "SYN-U-AP1")
    assert result.outcome == "needs_more_information"
    assert "price_mismatch" in {f.code for f in result.findings}


def test_matching_tool_ignores_model_supplied_numbers() -> None:
    deps = offline_deps()
    invoice = InvoiceData.model_validate(scenario("S04")["ground_truth"])
    ctx = ToolContext(
        correlation_id="c", repo=deps.repo, cfg=deps.cfg, audit=InMemoryAuditSink(), invoice=invoice
    )
    args = NoArgs.model_validate({"unit_price": "9.80", "total": "1.00"})
    result = run_three_way_match(ctx, args)
    assert [f["code"] for f in result["findings"]] == ["price_mismatch"]
