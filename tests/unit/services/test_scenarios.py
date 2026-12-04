"""One test per labelled WF1/WF2 scenario: deterministic services must give the expected
outcome and exactly the expected flags."""

from __future__ import annotations

import json
from typing import Any

import pytest

from backend.config import get_settings
from backend.domain.models import InvoiceData
from backend.repository.json_repo import JsonRepository
from backend.services.checks import evaluate_invoice, evaluate_requisition
from backend.services.policy_config import load_policy_config

SCENARIOS: list[dict[str, Any]] = json.loads(
    (get_settings().synthetic_data_dir / "scenarios.json").read_text("utf-8")
)
REPO = JsonRepository(get_settings().synthetic_data_dir)
CFG = load_policy_config()


@pytest.mark.parametrize(
    "scenario",
    [s for s in SCENARIOS if s["workflow"] == "WF1"],
    ids=lambda s: f"{s['id']}-{s['label']}",
)
def test_invoice_scenario(scenario: dict[str, Any]) -> None:
    invoice = InvoiceData.model_validate(scenario["ground_truth"])
    result = evaluate_invoice(invoice, REPO, CFG)
    assert result.outcome == scenario["expected_outcome"]
    assert sorted(f.code for f in result.findings) == scenario["expected_flags"]


@pytest.mark.parametrize(
    "scenario",
    [s for s in SCENARIOS if s["workflow"] == "WF2"],
    ids=lambda s: f"{s['id']}-{s['label']}",
)
def test_requisition_scenario(scenario: dict[str, Any]) -> None:
    result = evaluate_requisition(scenario["input"]["requisition_id"], REPO, CFG)
    assert result.outcome == scenario["expected_outcome"]
    assert sorted(f.code for f in result.findings) == scenario["expected_flags"]
