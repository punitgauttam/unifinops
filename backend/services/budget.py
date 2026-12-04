"""Fund balance and fund-restriction checks. Balances come from the database, never the LLM."""

from __future__ import annotations

from decimal import Decimal

from backend.domain.findings import Finding, make_finding
from backend.domain.models import BudgetPosition, FundRec
from backend.services.money import fmt


def available_balance(position: BudgetPosition, release: Decimal = Decimal(0)) -> Decimal:
    """Budget minus actual minus open commitments. ``release`` is the open commitment that this
    transaction consumes (for an invoice, its own open PO), capped at recorded commitments."""
    released = min(release, position.commitments)
    return position.budget - position.actual - (position.commitments - released)


def check_budget(
    position: BudgetPosition, amount: Decimal, release: Decimal = Decimal(0)
) -> list[Finding]:
    available = available_balance(position, release)
    if amount <= available:
        return []
    return [
        make_finding(
            "insufficient_budget",
            f"{position.fund_id}: amount {fmt(amount)} exceeds available {fmt(available)} "
            f"(budget {fmt(position.budget)}, actual {fmt(position.actual)}, "
            f"commitments {fmt(position.commitments)}, released {fmt(release)}).",
            [f"fund:{position.fund_id}"],
        )
    ]


def check_fund_restriction(fund: FundRec, expense_category: str) -> list[Finding]:
    if not fund.restricted or expense_category in fund.allowed_expense_categories:
        return []
    return [
        make_finding(
            "fund_restriction",
            f"{fund.id} is restricted to {', '.join(fund.allowed_expense_categories)}; "
            f"'{expense_category}' is not allowed.",
            [f"fund:{fund.id}"],
        )
    ]
