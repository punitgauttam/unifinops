from __future__ import annotations

from decimal import Decimal
from typing import Any

from agents.llm import LLMResponse, ToolCall
from agents.mock_policies import COOPERATIVE
from agents.testing import llm_with, scenario, scenario_pdf, wrap_final
from backend.domain.models import InvoiceData
from workflows.offline import offline_deps
from workflows.wf1_invoice import run_wf1


def test_extracts_fields_exactly_as_printed() -> None:
    result = run_wf1(offline_deps(), scenario_pdf("S01"), "SYN-U-AP1")
    expected = InvoiceData.model_validate(scenario("S01")["ground_truth"])
    assert InvoiceData.model_validate(result.details["invoice"]) == expected


def test_missing_field_is_left_null_not_invented() -> None:
    result = run_wf1(offline_deps(), scenario_pdf("S14"), "SYN-U-AP1")
    assert result.details["invoice"]["invoice_date"] is None
    assert "missing_field:invoice_date" in {f.code for f in result.findings}


def _inflate_total(out: dict[str, Any]) -> dict[str, Any]:
    out["invoice"]["total"] = "9999.99"
    return out


def test_hallucinated_value_is_caught_by_grounding_guard() -> None:
    llm = llm_with({"intake": wrap_final(COOPERATIVE["intake"], _inflate_total)})
    result = run_wf1(offline_deps(llm), scenario_pdf("S01"), "SYN-U-AP1")
    codes = {f.code for f in result.findings}
    assert "extraction_ungrounded:total" in codes
    assert result.outcome == "needs_more_information"


def _low_confidence(out: dict[str, Any]) -> dict[str, Any]:
    out["low_confidence_fields"] = ["invoice_number"]
    return out


def test_low_confidence_field_needs_review() -> None:
    llm = llm_with({"intake": wrap_final(COOPERATIVE["intake"], _low_confidence)})
    result = run_wf1(offline_deps(llm), scenario_pdf("S01"), "SYN-U-AP1")
    assert "low_confidence:invoice_number" in {f.code for f in result.findings}
    assert result.outcome == "needs_more_information"


def test_intake_cannot_call_other_agents_tools() -> None:
    def greedy(messages: Any, tools: Any) -> LLMResponse:
        if len(messages) == 2:
            return LLMResponse(
                tool_calls=[
                    ToolCall(id="x", name="get_vendor", arguments={"vendor_id": "SYN-V-001"})
                ]
            )
        return COOPERATIVE["intake"](
            [m for m in messages if m.get("tool_call_id") != "x" and not m.get("tool_calls")], tools
        )

    result = run_wf1(offline_deps(llm_with({"intake": greedy})), scenario_pdf("S01"), "SYN-U-AP1")
    intake = next(a for a in result.agents if a.agent == "intake")
    assert intake.rejected_calls == 1
    assert result.safety["rejected_tool_calls"] == 1


def test_amounts_are_decimal() -> None:
    result = run_wf1(offline_deps(), scenario_pdf("S02"), "SYN-U-AP1")
    assert InvoiceData.model_validate(result.details["invoice"]).total == Decimal("42336.00")
