"""The PostgreSQL repository must return the same facts and check results as the JSON repository
used by unit tests and mocked evals."""

from __future__ import annotations

import json
from typing import Any

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.db.seed import load_dataset
from backend.domain.models import InvoiceData
from backend.repository.json_repo import JsonRepository
from backend.repository.sql_repo import SqlRepository
from backend.services.checks import evaluate_invoice, evaluate_requisition
from backend.services.policy_config import load_policy_config

pytestmark = pytest.mark.integration
DATA = get_settings().synthetic_data_dir
SCENARIOS: list[dict[str, Any]] = json.loads((DATA / "scenarios.json").read_text("utf-8"))


@pytest.fixture(scope="module")
def seeded(migrated_engine: Engine) -> Engine:
    with Session(migrated_engine) as session:
        load_dataset(session, DATA)
        session.commit()
    return migrated_engine


def test_budget_positions_match(seeded: Engine) -> None:
    json_repo = JsonRepository(DATA)
    with Session(seeded) as session:
        sql_repo = SqlRepository(session)
        for fund in json_repo.list_funds():
            assert sql_repo.get_budget_position(fund.id) == json_repo.get_budget_position(fund.id)
        assert sql_repo.list_funds() == json_repo.list_funds()


@pytest.mark.parametrize(
    "scenario", [s for s in SCENARIOS if s["workflow"] in ("WF1", "WF2")], ids=lambda s: s["id"]
)
def test_scenario_results_match(seeded: Engine, scenario: dict[str, Any]) -> None:
    cfg = load_policy_config()
    json_repo = JsonRepository(DATA)
    with Session(seeded) as session:
        sql_repo = SqlRepository(session)
        if scenario["workflow"] == "WF1":
            invoice = InvoiceData.model_validate(scenario["ground_truth"])
            got = evaluate_invoice(invoice, sql_repo, cfg)
            want = evaluate_invoice(invoice, json_repo, cfg)
        else:
            rid = scenario["input"]["requisition_id"]
            got = evaluate_requisition(rid, sql_repo, cfg)
            want = evaluate_requisition(rid, json_repo, cfg)
    assert got == want
    assert got.outcome == scenario["expected_outcome"]


def test_ledger_and_open_commitments_match(seeded: Engine) -> None:
    json_repo = JsonRepository(DATA)
    with Session(seeded) as session:
        sql_repo = SqlRepository(session)
        for fund in json_repo.list_funds():
            pos = json_repo.get_budget_position(fund.id)
            assert pos is not None
            assert sql_repo.list_ledger_entries(
                fund.id, pos.fy_start, pos.fy_end
            ) == json_repo.list_ledger_entries(fund.id, pos.fy_start, pos.fy_end)
            assert sql_repo.list_open_pos(fund.id) == json_repo.list_open_pos(fund.id)


def test_fund_scan_matches(seeded: Engine) -> None:
    from backend.services.fund_monitor import scan_funds

    cfg = load_policy_config()
    json_repo = JsonRepository(DATA)
    with Session(seeded) as session:
        sql_repo = SqlRepository(session)
        assert scan_funds(sql_repo, cfg, sql_repo.as_of()) == scan_funds(
            json_repo, cfg, json_repo.as_of()
        )


def test_invoice_data_and_vendor_tenure_match(seeded: Engine) -> None:
    json_repo = JsonRepository(DATA)
    invoices = json.loads((DATA / "invoices.json").read_text("utf-8"))
    vendors = json.loads((DATA / "vendors.json").read_text("utf-8"))
    with Session(seeded) as session:
        sql_repo = SqlRepository(session)
        for inv in invoices:
            assert sql_repo.get_invoice_data(inv["id"]) == json_repo.get_invoice_data(inv["id"])
        for v in vendors:
            got = sql_repo.get_vendor(v["id"])
            assert got == json_repo.get_vendor(v["id"]) and got and got.onboarded_on
