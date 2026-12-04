from __future__ import annotations

import json
from typing import Any

import pytest

from agents.testing import scenario_pdf
from backend.audit import InMemoryAuditSink
from backend.config import get_settings
from backend.store import InMemoryStore
from workflows.offline import offline_deps
from workflows.wf1_invoice import run_wf1

WF1 = [
    s
    for s in json.loads((get_settings().synthetic_data_dir / "scenarios.json").read_text("utf-8"))
    if s["workflow"] == "WF1"
]


@pytest.mark.parametrize("scenario", WF1, ids=lambda s: f"{s['id']}-{s['label']}")
def test_wf1_end_to_end(scenario: dict[str, Any]) -> None:
    deps = offline_deps()
    result = run_wf1(deps, scenario_pdf(scenario["id"]), "SYN-U-AP1")
    assert result.outcome == scenario["expected_outcome"]
    assert sorted(f.code for f in result.findings) == scenario["expected_flags"]
    assert result.state == "AWAITING_HUMAN" and result.approval_id
    assert all(a.status == "completed" for a in result.agents)
    assert result.safety["rejected_tool_calls"] == 0


def test_same_pdf_twice_is_idempotent() -> None:
    deps = offline_deps()
    first = run_wf1(deps, scenario_pdf("S01"), "SYN-U-AP1")
    second = run_wf1(deps, scenario_pdf("S01"), "SYN-U-AP1")
    assert second.reused and second.run_id == first.run_id
    assert isinstance(deps.store, InMemoryStore)
    assert len(deps.store.runs) == 1 and len(deps.store.approvals) == 1


def test_audit_trail_covers_run() -> None:
    deps = offline_deps()
    result = run_wf1(deps, scenario_pdf("S04"), "SYN-U-AP1")
    assert isinstance(deps.audit, InMemoryAuditSink)
    events = [e for e in deps.audit.events if e.correlation_id == result.correlation_id]
    actions = [e.action for e in events]
    assert actions[0] == "workflow_started" and actions[-1] == "workflow_completed"
    assert {"state_transition", "tool_call", "deterministic_checks", "approval_requested"} <= set(
        actions
    )
    tool_events = [e for e in events if e.action == "tool_call"]
    assert all(e.model_version and e.prompt_sha256 and e.config_sha256 for e in tool_events)
    states = [e.payload["to"] for e in events if e.action == "state_transition"]
    assert states == [
        "EXTRACTING",
        "CHECKING",
        "RECONCILING",
        "BUDGET_REVIEW",
        "RISK_REVIEW",
        "POLICY_REVIEW",
        "BRIEFING",
        "AWAITING_HUMAN",
    ]


def test_no_tool_can_approve_or_pay() -> None:
    names = offline_deps().registry.names()
    assert not any(
        word in n for n in names for word in ("approve_", "pay", "transfer", "bank", "release")
    )
