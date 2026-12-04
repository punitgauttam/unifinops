import datetime as dt
from decimal import Decimal

from backend.domain.models import BudgetPosition
from backend.services.budget import available_balance, check_budget, check_fund_restriction

from .factories import fund


def position(budget: str = "1000", actual: str = "600", commitments: str = "300") -> BudgetPosition:
    return BudgetPosition(
        fund_id="SYN-F-99",
        fiscal_year="2025-26",
        fy_start=dt.date(2025, 7, 1),
        fy_end=dt.date(2026, 6, 30),
        budget=Decimal(budget),
        actual=Decimal(actual),
        commitments=Decimal(commitments),
    )


def test_available_balance_is_budget_minus_actual_minus_commitments() -> None:
    assert available_balance(position()) == Decimal("100")


def test_releasing_own_commitment_increases_available() -> None:
    assert available_balance(position(), release=Decimal("50")) == Decimal("150")


def test_release_cannot_exceed_recorded_commitments() -> None:
    assert available_balance(position(commitments="30"), release=Decimal("50")) == Decimal("400")


def test_amount_within_available_passes() -> None:
    assert check_budget(position(), Decimal("100")) == []


def test_amount_over_available_is_insufficient() -> None:
    findings = check_budget(position(), Decimal("100.01"))
    assert [f.code for f in findings] == ["insufficient_budget"]
    assert "100.00" in findings[0].message


def test_restricted_fund_blocks_disallowed_category() -> None:
    f = fund(restricted=True, allowed=["lab_supplies"])
    assert [x.code for x in check_fund_restriction(f, "catering")] == ["fund_restriction"]


def test_restricted_fund_allows_listed_category() -> None:
    assert (
        check_fund_restriction(fund(restricted=True, allowed=["lab_supplies"]), "lab_supplies")
        == []
    )


def test_unrestricted_fund_allows_any_category() -> None:
    assert (
        check_fund_restriction(fund(restricted=False, allowed=["lab_supplies"]), "catering") == []
    )
