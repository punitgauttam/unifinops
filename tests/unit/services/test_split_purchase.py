import datetime as dt

from backend.services.policy_config import load_policy_config
from backend.services.split_purchase import check_split_purchase

from .factories import requisition

CFG = load_policy_config()
NEW = requisition("30000", dt.date(2026, 3, 28), rid="NEW")


def prior(
    amount: str,
    day: dt.date,
    vendor_id: str = "SYN-V-012",
    status: str = "approved",
    rid: str = "P",
) -> object:
    return requisition(amount, day, vendor_id=vendor_id, rid=rid, status=status)


def codes(prior_reqs: list[object], federal: bool = False) -> list[str]:
    return [f.code for f in check_split_purchase(NEW, prior_reqs, federal, CFG)]  # type: ignore[arg-type]


def test_series_crossing_threshold_is_split() -> None:
    reqs = [
        prior("40000", dt.date(2026, 3, 5), rid="A"),
        prior("35000", dt.date(2026, 3, 15), rid="B"),
    ]
    assert codes(reqs) == ["split_purchase"]


def test_requests_outside_window_are_ignored() -> None:
    reqs = [
        prior("40000", dt.date(2026, 2, 25), rid="A"),
        prior("35000", dt.date(2026, 3, 15), rid="B"),
    ]
    assert codes(reqs) == []


def test_window_boundary_is_inclusive() -> None:
    reqs = [
        prior("40000", dt.date(2026, 2, 26), rid="A"),
        prior("35000", dt.date(2026, 3, 15), rid="B"),
    ]
    assert codes(reqs) == ["split_purchase"]


def test_other_vendor_is_ignored() -> None:
    reqs = [
        prior("40000", dt.date(2026, 3, 5), vendor_id="SYN-V-001", rid="A"),
        prior("35000", dt.date(2026, 3, 15), rid="B"),
    ]
    assert codes(reqs) == []


def test_rejected_requests_are_ignored() -> None:
    reqs = [
        prior("40000", dt.date(2026, 3, 5), status="rejected", rid="A"),
        prior("35000", dt.date(2026, 3, 15), rid="B"),
    ]
    assert codes(reqs) == []


def test_cumulative_below_threshold_is_fine() -> None:
    assert codes([prior("20000", dt.date(2026, 3, 5), rid="A")]) == []


def test_single_request_over_threshold_is_not_a_split() -> None:
    big = requisition("120000", dt.date(2026, 3, 28), rid="BIG")
    assert (
        check_split_purchase(big, [prior("5000", dt.date(2026, 3, 5), rid="A")], False, CFG) == []
    )  # type: ignore[list-item]


def test_federal_fund_does_not_relax_the_uc_bid_line() -> None:
    # BUS-43 Part 1 A.3 / C.1: the $350,000 federal SAT never relaxes the $100,000 UC line.
    reqs = [
        prior("40000", dt.date(2026, 3, 5), rid="A"),
        prior("35000", dt.date(2026, 3, 15), rid="B"),
    ]
    assert codes(reqs, federal=True) == ["split_purchase"]
