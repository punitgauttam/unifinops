"""Split-purchase detection: several requests to one vendor inside the window that individually
stay below the bid threshold but together reach it."""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal

from backend.domain.findings import Finding, make_finding
from backend.domain.models import RequisitionRec
from backend.services.money import fmt
from backend.services.policy_config import PolicyConfig
from backend.services.thresholds import bid_threshold

IGNORED_STATUSES = frozenset({"rejected", "cancelled"})


def check_split_purchase(
    new: RequisitionRec, prior: Iterable[RequisitionRec], federal: bool, cfg: PolicyConfig
) -> list[Finding]:
    limit = bid_threshold(federal, cfg)
    if new.amount >= limit:
        return []
    related = [
        r
        for r in prior
        if r.id != new.id
        and (r.vendor_id == new.vendor_id or not cfg.split_same_vendor_required)
        and r.status not in IGNORED_STATUSES
        and r.amount < limit
        and 0 <= (new.requested_on - r.requested_on).days <= cfg.split_window_days
    ]
    total = new.amount + sum((r.amount for r in related), Decimal(0))
    if not related or total < limit:
        return []
    ids = sorted(r.id for r in related)
    return [
        make_finding(
            "split_purchase",
            f"{len(related) + 1} requests to {new.vendor_id} within {cfg.split_window_days} days "
            f"total {fmt(total)}, at or above the illustrative bid threshold {fmt(limit)}.",
            [f"requisition:{i}" for i in [*ids, new.id]],
        )
    ]
