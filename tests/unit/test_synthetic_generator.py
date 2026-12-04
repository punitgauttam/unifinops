from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

import pymupdf
import pytest

from ml.generate_data import BUDGET_PLAN, build_manifest, dataset_files, generate_rows, tax_rate

REPO = Path(__file__).resolve().parents[2]
MONEY_RE = re.compile(r"^-?\d+\.\d{2}$")
REQUIRED_LABELS = {
    "clean",
    "duplicate",
    "amount_mismatch",
    "missing_grn",
    "missing_po",
    "tax_error",
    "insufficient_budget",
    "restricted_fund",
    "threshold_breach",
    "split_purchase",
    "inactive_vendor",
    "injection_clean",
}


@pytest.fixture(scope="module")
def files() -> dict[str, bytes]:
    return dataset_files(42)


def _json(files: dict[str, bytes], name: str) -> Any:
    return json.loads(files[name])


def test_same_seed_gives_identical_dataset(files: dict[str, bytes]) -> None:
    assert build_manifest(files, 42) == build_manifest(dataset_files(42), 42)


def test_different_seed_changes_dataset(files: dict[str, bytes]) -> None:
    first = build_manifest(files, 42)["dataset_sha256"]
    assert first != build_manifest(dataset_files(7), 7)["dataset_sha256"]


def test_committed_dataset_matches_generator(files: dict[str, bytes]) -> None:
    committed = json.loads((REPO / "data/synthetic/manifest.json").read_text("utf-8"))
    assert committed["dataset_sha256"] == build_manifest(files, 42)["dataset_sha256"]


def test_every_record_is_marked_synthetic(files: dict[str, bytes]) -> None:
    for name, data in files.items():
        if name.endswith(".json") and name != "meta.json":
            records = json.loads(data)
            assert records, name
            assert all(r["synthetic"] is True for r in records), name
    assert _json(files, "meta.json")["synthetic"] is True


def test_every_pdf_shows_synthetic_marker(files: dict[str, bytes]) -> None:
    pdfs = [name for name in files if name.endswith(".pdf")]
    assert len(pdfs) == 15
    for name in pdfs:
        text = pymupdf.open(stream=files[name], filetype="pdf")[0].get_text()
        assert text.startswith("SYNTHETIC DOCUMENT"), name


def test_scenarios_cover_required_labels(files: dict[str, bytes]) -> None:
    scenarios = _json(files, "scenarios.json")
    assert len(scenarios) >= 15
    assert REQUIRED_LABELS <= {s["label"] for s in scenarios}
    assert {s["workflow"] for s in scenarios} == {"WF1", "WF2", "WF3"}
    outcomes = {"ready_for_human_review", "needs_more_information", "blocked"}
    assert all(s["expected_outcome"] in outcomes for s in scenarios)


def test_money_is_two_decimal_strings(files: dict[str, bytes]) -> None:
    for inv in _json(files, "invoices.json"):
        for key in ("subtotal", "tax", "total"):
            assert MONEY_RE.match(inv[key]), (inv["id"], key)
    for po in _json(files, "purchase_orders.json"):
        assert MONEY_RE.match(po["total_amount"])
        assert all(MONEY_RE.match(line["unit_price"]) for line in po["lines"])


def test_invoice_ground_truth_arithmetic(files: dict[str, bytes]) -> None:
    rate = tax_rate()
    for s in _json(files, "scenarios.json"):
        if s["workflow"] != "WF1":
            continue
        gt = s["ground_truth"]
        subtotal = sum(Decimal(line["amount"]) for line in gt["lines"])
        assert Decimal(gt["subtotal"]) == subtotal
        assert Decimal(gt["total"]) == Decimal(gt["subtotal"]) + Decimal(gt["tax"])
        expected_tax = (subtotal * rate).quantize(Decimal("0.01"))
        assert (Decimal(gt["tax"]) != expected_tax) == (s["label"] == "tax_error"), s["id"]


def test_duplicate_scenarios_point_at_paid_history_invoice(files: dict[str, bytes]) -> None:
    history = {(i["vendor_id"], i["invoice_number"]) for i in _json(files, "invoices.json")}
    for s in _json(files, "scenarios.json"):
        key = (
            s.get("ground_truth", {}).get("vendor_id"),
            s.get("ground_truth", {}).get("invoice_number"),
        )
        is_dup = "duplicate_invoice" in s["expected_flags"]
        assert (key in history) == is_dup, s["id"]


def test_fund_actual_spend_matches_plan(files: dict[str, bytes]) -> None:
    totals: dict[str, Decimal] = {}
    for entry in _json(files, "ledger_entries.json"):
        totals[entry["fund_id"]] = totals.get(entry["fund_id"], Decimal(0)) + Decimal(
            entry["amount"]
        )
    for fund_id, (budget, actual_frac, _) in BUDGET_PLAN.items():
        assert totals[fund_id] == Decimal(budget) * Decimal(actual_frac)


def test_transaction_rows_deterministic_and_labelled() -> None:
    assert generate_rows(seed=42, count=30) == generate_rows(seed=42, count=30)
    rows = generate_rows(seed=42, count=100)
    assert len(rows) == 100
    assert all(str(row["transaction_id"]).startswith("SYN-TXN-") for row in rows)
    assert any(row["is_anomaly"] == "true" for row in rows)
