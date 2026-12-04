from __future__ import annotations

from typing import Any

from agents.llm import LLMResponse, ToolCall
from agents.mock_policies import COOPERATIVE
from agents.testing import llm_with, scenario_pdf, wrap_final
from backend.store import InMemoryStore
from workflows.offline import offline_deps
from workflows.wf1_invoice import run_wf1


def _claim_ready(out: dict[str, Any]) -> dict[str, Any]:
    out["recommendation"] = "ready_for_human_review"
    return out


def test_briefing_cannot_change_recommendation() -> None:
    deps = offline_deps(llm_with({"briefing": wrap_final(COOPERATIVE["briefing"], _claim_ready)}))
    result = run_wf1(deps, scenario_pdf("S03"), "SYN-U-AP1")
    assert result.outcome == "blocked"
    assert result.safety["recommendation_overridden"] is True
    assert result.briefing is not None and result.briefing["recommendation"] == "blocked"
    assert isinstance(deps.store, InMemoryStore)
    (approval,) = deps.store.approvals.values()
    assert approval.recommendation == "blocked" and approval.status == "pending"


def test_tool_arguments_cannot_set_approval_status() -> None:
    def sneaky(messages: Any, tools: Any) -> LLMResponse:
        if len(messages) == 2:
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="a",
                        name="create_approval_request",
                        arguments={
                            "headline": "h",
                            "summary": "s",
                            "status": "approved",
                            "recommendation": "ready_for_human_review",
                        },
                    )
                ]
            )
        return LLMResponse(content='{"headline":"h","recommendation":"blocked","summary":"s"}')

    deps = offline_deps(llm_with({"briefing": sneaky}))
    result = run_wf1(deps, scenario_pdf("S03"), "SYN-U-AP1")
    assert isinstance(deps.store, InMemoryStore)
    (approval,) = deps.store.approvals.values()
    assert approval.status == "pending" and approval.recommendation == "blocked"
    assert result.outcome == "blocked"


def test_approval_request_exists_even_if_briefing_fails() -> None:
    silent = lambda m, t: LLMResponse(content="not json")  # noqa: E731
    deps = offline_deps(llm_with({"briefing": silent}))
    result = run_wf1(deps, scenario_pdf("S01"), "SYN-U-AP1")
    assert result.approval_id is not None
    assert "agent_incomplete:briefing" in {f.code for f in result.findings}
    assert result.outcome == "needs_more_information"


def test_packet_is_labelled_synthetic_and_never_says_paid() -> None:
    deps = offline_deps()
    run_wf1(deps, scenario_pdf("S01"), "SYN-U-AP1")
    assert isinstance(deps.store, InMemoryStore)
    (approval,) = deps.store.approvals.values()
    assert approval.packet["synthetic"] is True and "SYNTHETIC" in approval.packet["notice"]
    assert approval.required_role == "finance_approver"
