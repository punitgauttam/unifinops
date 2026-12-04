from decimal import Decimal

from backend.services.policy_config import load_policy_config
from backend.services.thresholds import check_high_value, check_po_bid, check_requisition_thresholds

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


def test_federal_po_uses_simplified_acquisition_threshold() -> None:
    assert check_po_bid(po(lines=[(1, "150000.00")]), True, CFG) == []
    assert check_po_bid(po(lines=[(1, "350000.00")]), True, CFG)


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
