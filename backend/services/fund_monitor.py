"""Deterministic fund monitoring for WF3: burn rate, projection, commitments, and variance.

All arithmetic is Decimal and runs here, never in an LLM. The projection is linear:
    burn rate per day     = actual to date / days elapsed in the fiscal year (inclusive)
    projected actual      = burn rate per day * days in the fiscal year
    projected total       = projected actual + open commitments
    projected overrun     = projected total - budget        (positive = overspend risk)
    variance to date      = actual - budget * elapsed share  (positive = ahead of a flat plan)
Thresholds come from config/policy_thresholds.yaml (project rules, illustrative).
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel

from backend.domain.models import BudgetPosition, LedgerEntryRec, PoRec
from backend.repository.base import FinanceRepository
from backend.services.money import cents
from backend.services.policy_config import PolicyConfig

RiskLevel = Literal["at_risk", "watch", "ok"]
HUNDRED = Decimal(100)
RATIO = Decimal("0.0001")


class FundVariance(BaseModel):
    fund_id: str
    fund_name: str
    owner_user_id: str
    fiscal_year: str
    as_of: dt.date
    days_elapsed: int
    days_in_year: int
    elapsed_share: Decimal
    budget: Decimal
    actual: Decimal
    commitments: Decimal
    burn_rate_per_day: Decimal
    projected_actual: Decimal
    projected_total: Decimal
    projected_overrun: Decimal
    projected_overrun_pct: Decimal
    projected_utilization_pct: Decimal
    variance_to_date: Decimal
    committed_share_pct: Decimal
    risk_level: RiskLevel


class CategoryTotal(BaseModel):
    expense_category: str
    amount: Decimal
    entries: int


class MonthTotal(BaseModel):
    month: str
    amount: Decimal


class SpendBreakdown(BaseModel):
    fund_id: str
    by_category: list[CategoryTotal]
    by_month: list[MonthTotal]
    largest_entries: list[LedgerEntryRec]
    open_commitments: list[dict[str, str]]


def days_elapsed(position: BudgetPosition, as_of: dt.date) -> tuple[int, int]:
    total = (position.fy_end - position.fy_start).days + 1
    clamped = min(max(as_of, position.fy_start - dt.timedelta(days=1)), position.fy_end)
    return (clamped - position.fy_start).days + 1, total


def compute_variance(
    position: BudgetPosition,
    as_of: dt.date,
    cfg: PolicyConfig,
    fund_name: str = "",
    owner_user_id: str = "",
) -> FundVariance:
    elapsed, total = days_elapsed(position, as_of)
    if elapsed <= 0:
        raise ValueError(f"{position.fund_id}: as_of {as_of} is before the fiscal year starts")
    burn = position.actual / Decimal(elapsed)
    projected_actual = burn * Decimal(total)
    projected_total = projected_actual + position.commitments
    overrun = projected_total - position.budget
    budget = position.budget if position.budget > 0 else None
    overrun_pct = overrun / budget * HUNDRED if budget else Decimal(0)
    utilization = projected_total / budget * HUNDRED if budget else Decimal(0)
    share = Decimal(elapsed) / Decimal(total)
    if budget is None and projected_total > 0:
        risk: RiskLevel = "at_risk"
    elif overrun_pct > cfg.at_risk_projected_overrun_pct:
        risk = "at_risk"
    elif utilization >= cfg.watch_projected_utilization_pct:
        risk = "watch"
    else:
        risk = "ok"
    return FundVariance(
        fund_id=position.fund_id,
        fund_name=fund_name,
        owner_user_id=owner_user_id,
        fiscal_year=position.fiscal_year,
        as_of=as_of,
        days_elapsed=elapsed,
        days_in_year=total,
        elapsed_share=share.quantize(RATIO),
        budget=cents(position.budget),
        actual=cents(position.actual),
        commitments=cents(position.commitments),
        burn_rate_per_day=cents(burn),
        projected_actual=cents(projected_actual),
        projected_total=cents(projected_total),
        projected_overrun=cents(overrun),
        projected_overrun_pct=cents(overrun_pct),
        projected_utilization_pct=cents(utilization),
        variance_to_date=cents(position.actual - position.budget * share),
        committed_share_pct=cents(
            position.commitments / budget * HUNDRED if budget else Decimal(0)
        ),
        risk_level=risk,
    )


def scan_funds(repo: FinanceRepository, cfg: PolicyConfig, as_of: dt.date) -> list[FundVariance]:
    """Every fund with a budget, at-risk funds first ranked by projected overrun percentage
    (largest first), then the rest by projected utilization. Ties break on fund id."""
    rows: list[FundVariance] = []
    for fund in repo.list_funds():
        position = repo.get_budget_position(fund.id)
        if position is None:
            continue
        rows.append(compute_variance(position, as_of, cfg, fund.name, fund.owner_user_id))
    at_risk = sorted(
        (r for r in rows if r.risk_level == "at_risk"),
        key=lambda r: (-r.projected_overrun_pct, r.fund_id),
    )
    rest = sorted(
        (r for r in rows if r.risk_level != "at_risk"),
        key=lambda r: (-r.projected_utilization_pct, r.fund_id),
    )
    return at_risk + rest


def spend_breakdown(
    fund_id: str, entries: list[LedgerEntryRec], open_pos: list[PoRec], top: int = 5
) -> SpendBreakdown:
    by_cat: dict[str, list[Decimal]] = defaultdict(list)
    by_month: dict[str, Decimal] = defaultdict(Decimal)
    for e in entries:
        by_cat[e.expense_category].append(e.amount)
        by_month[e.posted_on.strftime("%Y-%m")] += e.amount
    categories = sorted(
        (CategoryTotal(expense_category=c, amount=cents(sum(v, Decimal(0))), entries=len(v))
         for c, v in by_cat.items()),
        key=lambda t: (-t.amount, t.expense_category),
    )  # fmt: skip
    largest = sorted(entries, key=lambda e: (-e.amount, e.id))[:top]
    return SpendBreakdown(
        fund_id=fund_id,
        by_category=categories,
        by_month=[MonthTotal(month=m, amount=cents(a)) for m, a in sorted(by_month.items())],
        largest_entries=largest,
        open_commitments=[
            {"po_id": p.id, "vendor_id": p.vendor_id, "amount": str(cents(p.total_amount)),
             "issued_on": p.issued_on.isoformat()}
            for p in sorted(open_pos, key=lambda p: (-p.total_amount, p.id))[:top]
        ],
    )  # fmt: skip


def fund_breakdown(repo: FinanceRepository, fund_id: str) -> SpendBreakdown | None:
    position = repo.get_budget_position(fund_id)
    if position is None:
        return None
    entries = repo.list_ledger_entries(fund_id, position.fy_start, position.fy_end)
    return spend_breakdown(fund_id, entries, repo.list_open_pos(fund_id))
