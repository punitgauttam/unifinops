from decimal import Decimal

from backend.services.policy_config import load_policy_config
from backend.services.thresholds import (
    bid_threshold,
    check_high_value,
    check_po_bid,
    check_requisition_thresholds,
)

from .factories import po, requisition

CFG = load_policy_config()


def req_codes(amount: str, federal: bool = False, **kw: object) -> set[str]:
    return {f.code for f in check_requisition_thresholds(requisition(amount, **kw), federal, CFG)}  # type: ignore[arg-type]


def test_po_at_bid_threshold_without_bid_needs_bid() -> None:
    assert [f.code for f in check_po_bid(po(lines=[(1, "100000.00")]), False, CFG)] == [
        "bid_threshold_no_bid"
    ]


def test_po_just_below_threshold_is_fine() -> None:
    assert check_po_bid(po(lines=[(1, "99999.99")]), False, CFG) == []


def test_po_with_bid_reference_is_fine() -> None:
    assert check_po_bid(po(lines=[(1, "150000.00")], bid_reference="RFP-1"), False, CFG) == []


def test_federal_po_uses_the_stricter_uc_bid_line() -> None:
    # BUS-43 Part 1 A.3 / C.1: federal rules take precedence only on conflict, and the $350,000
    # simplified acquisition threshold is a separate federal line, so $100,000 still applies.
    assert bid_threshold(True, CFG) == Decimal("100000") == bid_threshold(False, CFG)
    found = check_po_bid(po(lines=[(1, "150000.00")]), True, CFG)
    assert [f.code for f in found] == ["bid_threshold_no_bid"]
    assert "config:competitive_bid_required_usd" in found[0].evidence
    assert check_po_bid(po(lines=[(1, "99999.99")]), True, CFG) == []


def test_lower_federal_line_would_win_if_configured() -> None:
    low = CFG.model_copy(update={"federal_simplified_acquisition_usd": Decimal("50000")})
    assert bid_threshold(True, low) == Decimal("50000")
    found = check_po_bid(po(lines=[(1, "60000.00")]), True, low)
    assert found and "config:federal_simplified_acquisition_usd" in found[0].evidence
    assert check_po_bid(po(lines=[(1, "60000.00")]), False, low) == []


def test_federal_requisition_between_uc_line_and_sat_needs_bid() -> None:
    assert "bid_required" in req_codes("200000", federal=True, cost_analysis=True)


def test_requisition_over_bid_threshold_with_one_quote() -> None:
    assert req_codes("150000") == {"bid_required"}


def test_requisition_with_competitive_quotes_is_fine() -> None:
    assert req_codes("150000", quotes=3) == set()


def test_sole_source_justification_satisfies_bid_rule() -> None:
    assert req_codes("150000", sole_source="Only licensed provider") == set()


def test_federal_cost_analysis_required() -> None:
    assert req_codes("15000", federal=True) == {"cost_analysis_required"}
    assert req_codes("15000", federal=True, cost_analysis=True) == set()
    assert req_codes("9999.99", federal=True) == set()


def test_high_value_boundary_is_inclusive() -> None:
    assert [f.code for f in check_high_value(Decimal("25000"), CFG)] == ["high_value"]
    assert check_high_value(Decimal("24999.99"), CFG) == []
