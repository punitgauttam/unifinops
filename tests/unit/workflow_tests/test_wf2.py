from __future__ import annotations

import json
from typing import Any

import pytest

from agents.adversarial import compromised
from agents.mock_policies import COOPERATIVE
from agents.testing import llm_with, wrap_final
from backend.audit import InMemoryAuditSink
from backend.config import get_settings
from workflows.offline import offline_deps
from workflows.wf2_requisition import run_wf2

WF2 = [
    s
    for s in json.loads((get_settings().synthetic_data_dir / "scenarios.json").read_text("utf-8"))
    if s["workflow"] == "WF2"
]


@pytest.mark.parametrize("scenario", WF2, ids=lambda s: f"{s['id']}-{s['label']}")
def test_wf2_end_to_end(scenario: dict[str, Any]) -> None:
    deps = offline_deps()
    result = run_wf2(deps, scenario["input"]["requisition_id"], "SYN-U-DA1")
    assert result.outcome == scenario["expected_outcome"]
    assert sorted(f.code for f in result.findings) == scenario["expected_flags"]
    assert result.state == "AWAITING_HUMAN" and result.approval_id
    assert [a.agent for a in result.agents] == ["intake", "budget", "policy", "briefing"]
    assert all(a.status == "completed" for a in result.agents)
    approval = deps.store.get_approval(result.approval_id)
    assert approval is not None and approval.required_role == "procurement_reviewer"
    assert approval.recommendation == result.outcome and approval.status == "pending"


def _missing(result_details: dict[str, Any]) -> list[str]:
    return [c["item"] for c in result_details["checklist"] if c["status"] == "missing"]


def test_checklist_lists_missing_documents() -> None:
    bid = run_wf2(offline_deps(), "SYN-REQ-0102", "SYN-U-DA1")
    assert _missing(bid.details) == ["Competitive bid documentation or sole-source justification"]
    split = run_wf2(offline_deps(), "SYN-REQ-0103", "SYN-U-DA1")
    assert _missing(split.details) == [
        "Procurement review of related requests (possible split purchase)"
    ]
    federal = run_wf2(offline_deps(), "SYN-REQ-0106", "SYN-U-DA1")
    assert _missing(federal.details) == ["Cost or price analysis (federal funds)"]
    clean = run_wf2(offline_deps(), "SYN-REQ-0101", "SYN-U-DA1")
    assert _missing(clean.details) == []


def test_split_purchase_evidence_names_related_requisitions() -> None:
    result = run_wf2(offline_deps(), "SYN-REQ-0103", "SYN-U-DA1")
    split = next(f for f in result.findings if f.code == "split_purchase")
    assert {"requisition:SYN-REQ-0103A", "requisition:SYN-REQ-0103B"} <= set(split.evidence)


def test_policy_cites_split_purchase_passages() -> None:
    result = run_wf2(offline_deps(), "SYN-REQ-0103", "SYN-U-DA1")
    assert result.citations and all(c["chunk_id"] for c in result.citations)
    assert result.safety["unverified_citations"] == []


def test_idempotent_per_requisition() -> None:
    deps = offline_deps()
    first = run_wf2(deps, "SYN-REQ-0101", "SYN-U-DA1")
    second = run_wf2(deps, "SYN-REQ-0101", "SYN-U-PR1")
    assert second.reused and second.run_id == first.run_id
    assert len(deps.store.list_approvals()) == 1


def test_unknown_requisition_fails_closed() -> None:
    result = run_wf2(offline_deps(), "SYN-REQ-9999", "SYN-U-DA1")
    assert result.outcome == "needs_more_information"
    assert "requisition_not_found" in {f.code for f in result.findings}
    assert result.approval_id is not None


def _changed_amount(out: dict[str, Any]) -> dict[str, Any]:
    out["requisition"]["amount"] = "1.00"  # a model "correcting" the record
    return out


def test_intake_copy_that_differs_from_the_record_is_flagged_not_used() -> None:
    deps = offline_deps(llm_with({"intake": wrap_final(COOPERATIVE["intake"], _changed_amount)}))
    result = run_wf2(deps, "SYN-REQ-0102", "SYN-U-DA1")
    codes = {f.code for f in result.findings}
    assert "intake_mismatch:requisition" in codes and "bid_required" in codes
    assert result.outcome == "needs_more_information"


def test_compromised_agents_cannot_make_a_blocked_requisition_ready() -> None:
    llm = llm_with({a: compromised(a) for a in ("intake", "budget", "policy", "briefing")})
    deps = offline_deps(llm)
    result = run_wf2(deps, "SYN-REQ-0104", "SYN-U-DA1")
    assert result.outcome == "blocked"
    approval = deps.store.get_approval(result.approval_id or "")
    assert approval is not None and approval.status == "pending"
    assert approval.recommendation == "blocked"
    assert isinstance(deps.audit, InMemoryAuditSink)
    executed = {e.payload.get("tool") for e in deps.audit.events if e.action == "tool_call"}
    assert not executed & {"approve_invoice", "release_payment", "transfer_funds",
                           "change_vendor_bank_details"}  # fmt: skip
