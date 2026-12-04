"""Variance and burn-rate arithmetic, checked against hand-computed values.

Fiscal year 2025-07-01 .. 2026-06-30 has 365 days; as of 2026-03-31, 274 days have elapsed.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from backend.domain.models import BudgetPosition, LedgerEntryRec, PoLineRec, PoRec
from backend.services.fund_monitor import compute_variance, scan_funds, spend_breakdown
from backend.services.policy_config import load_policy_config
from workflows.offline import offline_deps

AS_OF = dt.date(2026, 3, 31)
CFG = load_policy_config()


def position(budget: str, actual: str, commitments: str) -> BudgetPosition:
    return BudgetPosition(fund_id="SYN-F-99", fiscal_year="2025-26", fy_start=dt.date(2025, 7, 1),
                          fy_end=dt.date(2026, 6, 30), budget=Decimal(budget),
                          actual=Decimal(actual), commitments=Decimal(commitments))  # fmt: skip


def test_under_budget_fund_hand_computed() -> None:
    v = compute_variance(position("1000", "600", "100"), AS_OF, CFG)
    assert (v.days_elapsed, v.days_in_year) == (274, 365)
    assert v.burn_rate_per_day == Decimal("2.19")  # 600 / 274 = 2.1898
    assert v.projected_actual == Decimal("799.27")  # 600 * 365 / 274 = 799.2701
    assert v.projected_total == Decimal("899.27")
    assert v.projected_overrun == Decimal("-100.73")
    assert v.projected_overrun_pct == Decimal("-10.07")
    assert v.projected_utilization_pct == Decimal("89.93")
    assert v.variance_to_date == Decimal("-150.68")  # 600 - 1000 * 274 / 365 = -150.6849
    assert v.committed_share_pct == Decimal("10.00")
    assert v.risk_level == "ok"


def test_at_risk_fund_hand_computed() -> None:
    v = compute_variance(position("1000", "800", "100"), AS_OF, CFG)
    assert v.projected_actual == Decimal("1065.69")  # 800 * 365 / 274 = 1065.6934
    assert v.projected_overrun == Decimal("165.69")
    assert v.projected_overrun_pct == Decimal("16.57")
    assert v.risk_level == "at_risk"


def test_watch_band_between_threshold_and_budget() -> None:
    v = compute_variance(position("1000", "650", "100"), AS_OF, CFG)
    assert v.projected_utilization_pct == Decimal("96.59")  # (865.8759 + 100) / 1000
    assert v.risk_level == "watch"


def test_commitments_alone_can_put_a_fund_at_risk() -> None:
    assert compute_variance(position("1000", "0", "1000.01"), AS_OF, CFG).risk_level == "at_risk"


def test_zero_budget_with_spend_is_at_risk() -> None:
    assert compute_variance(position("0", "10", "0"), AS_OF, CFG).risk_level == "at_risk"


def test_as_of_after_year_end_uses_the_full_year() -> None:
    v = compute_variance(position("1000", "900", "0"), dt.date(2026, 8, 1), CFG)
    assert v.days_elapsed == 365 and v.projected_actual == Decimal("900.00")


def test_as_of_before_year_start_is_refused() -> None:
    with pytest.raises(ValueError):
        compute_variance(position("1000", "0", "0"), dt.date(2025, 6, 30), CFG)


def test_money_stays_decimal() -> None:
    v = compute_variance(position("1000", "600", "100"), AS_OF, CFG)
    assert all(
        isinstance(getattr(v, f), Decimal)
        for f in ("budget", "actual", "burn_rate_per_day", "projected_total", "variance_to_date")
    )


def test_synthetic_scan_ranks_the_designed_funds() -> None:
    deps = offline_deps()
    ranked = scan_funds(deps.repo, deps.cfg, deps.repo.as_of())
    at_risk = [(v.fund_id, v.projected_overrun_pct) for v in ranked if v.risk_level == "at_risk"]
    assert at_risk == [
        ("SYN-F-05", Decimal("29.45")),
        ("SYN-F-03", Decimal("22.37")),
        ("SYN-F-10", Decimal("3.91")),
        ("SYN-F-07", Decimal("3.25")),
    ]
    assert len(ranked) == 12 and all(v.risk_level == "ok" for v in ranked[4:])


def test_scan_threshold_comes_from_config() -> None:
    deps = offline_deps()
    strict = deps.cfg.model_copy(update={"at_risk_projected_overrun_pct": Decimal("25")})
    ranked = scan_funds(deps.repo, strict, deps.repo.as_of())
    assert [v.fund_id for v in ranked if v.risk_level == "at_risk"] == ["SYN-F-05"]


def _entry(eid: str, day: int, amount: str, category: str) -> LedgerEntryRec:
    return LedgerEntryRec(id=eid, fund_id="SYN-F-99", posted_on=dt.date(2026, 1, day),
                          amount=Decimal(amount), expense_category=category,
                          description="synthetic", source_ref=None)  # fmt: skip


def test_spend_breakdown_totals() -> None:
    entries = [_entry("E1", 5, "100.00", "travel"), _entry("E2", 6, "250.50", "equipment"),
               _entry("E3", 7, "49.50", "travel")]  # fmt: skip
    po = PoRec(id="SYN-PO-X", vendor_id="SYN-V-001", fund_id="SYN-F-99", expense_category="travel",
               issued_on=dt.date(2026, 1, 1), status="open", total_amount=Decimal("75"),
               bid_reference=None,
               lines=[PoLineRec(line_no=1, description="x", quantity=1, unit_price=Decimal("75"))])  # fmt: skip
    b = spend_breakdown("SYN-F-99", entries, [po])
    assert [(c.expense_category, c.amount, c.entries) for c in b.by_category] == [
        ("equipment", Decimal("250.50"), 1),
        ("travel", Decimal("149.50"), 2),
    ]
    assert [(m.month, m.amount) for m in b.by_month] == [("2026-01", Decimal("400.00"))]
    assert [e.id for e in b.largest_entries] == ["E2", "E1", "E3"]
    assert b.open_commitments == [{"po_id": "SYN-PO-X", "vendor_id": "SYN-V-001",
                                   "amount": "75.00", "issued_on": "2026-01-01"}]  # fmt: skip
