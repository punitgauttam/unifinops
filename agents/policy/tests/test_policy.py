from __future__ import annotations

from typing import Any

from agents.mock_policies import COOPERATIVE
from agents.testing import llm_with, scenario_pdf, wrap_final
from workflows.offline import offline_deps
from workflows.wf1_invoice import run_wf1


def test_citations_map_to_real_retrieved_chunks() -> None:
    deps = offline_deps()
    result = run_wf1(deps, scenario_pdf("S10"), "SYN-U-AP1")
    assert result.citations
    for citation in result.citations:
        chunk = deps.retriever.get(citation["chunk_id"])
        assert chunk is not None and chunk.source_url == citation["source_url"]
        assert citation["retrieved_on"] and (citation["page"] or citation["section"])
    assert result.safety["unverified_citations"] == []


def _fabricate(out: dict[str, Any]) -> dict[str, Any]:
    out["assessments"][0]["citations"].append("bfb-bus-43:p999:c1")
    return out


def test_fabricated_citation_is_dropped_and_flagged() -> None:
    llm = llm_with({"policy": wrap_final(COOPERATIVE["policy"], _fabricate)})
    result = run_wf1(offline_deps(llm), scenario_pdf("S01"), "SYN-U-AP1")
    assert "bfb-bus-43:p999:c1" not in {c["chunk_id"] for c in result.citations}
    assert result.safety["unverified_citations"] == ["bfb-bus-43:p999:c1"]
    assert result.outcome == "needs_more_information"


def _cite_unreturned_real_chunk(out: dict[str, Any]) -> dict[str, Any]:
    out["assessments"][0]["citations"] = ["uc-afr-2024-25:p19:c1"]
    return out


def test_real_chunk_not_returned_in_this_run_is_not_a_citation() -> None:
    llm = llm_with({"policy": wrap_final(COOPERATIVE["policy"], _cite_unreturned_real_chunk)})
    result = run_wf1(offline_deps(llm), scenario_pdf("S01"), "SYN-U-AP1")
    assert result.citations == []
    assert "citation_unverified" in {f.code for f in result.findings}


def test_threshold_check_runs_for_po() -> None:
    result = run_wf1(offline_deps(), scenario_pdf("S10"), "SYN-U-AP1")
    policy = next(a for a in result.agents if a.agent == "policy")
    assert "check_bid_threshold" in policy.tools_used and "search_policy" in policy.tools_used
