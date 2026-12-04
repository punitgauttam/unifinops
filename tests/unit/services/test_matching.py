from backend.services.matching import three_way_match
from backend.services.policy_config import load_policy_config

from .factories import grn, invoice, po

CFG = load_policy_config()


def codes(*args: object) -> set[str]:
    return {f.code for f in three_way_match(*args, CFG)}  # type: ignore[arg-type]


def test_full_match_has_no_findings() -> None:
    assert codes(invoice(), po(), grn()) == set()


def test_missing_po() -> None:
    assert codes(invoice(po_id=None), None, None) == {"missing_po"}


def test_po_referenced_but_not_found() -> None:
    assert codes(invoice(po_id="SYN-PO-NOPE"), None, None) == {"po_not_found"}


def test_missing_grn() -> None:
    assert codes(invoice(), po(), None) == {"missing_grn"}


def test_price_within_tolerance_matches() -> None:
    assert codes(invoice(lines=[(10, "5.09"), (2, "100.00")]), po(), grn()) == set()


def test_price_over_tolerance_is_mismatch() -> None:
    assert codes(invoice(lines=[(10, "5.50"), (2, "100.00")]), po(), grn()) == {"price_mismatch"}


def test_quantity_above_received_is_mismatch() -> None:
    assert codes(invoice(), po(), grn({1: 8, 2: 2})) == {"quantity_mismatch"}


def test_quantity_above_ordered_is_mismatch() -> None:
    assert codes(invoice(lines=[(12, "5.00"), (2, "100.00")]), po(), grn({1: 12, 2: 2})) == {
        "quantity_mismatch"
    }


def test_invoice_line_not_on_po() -> None:
    inv = invoice(lines=[(10, "5.00"), (2, "100.00"), (1, "1.00")])
    assert codes(inv, po(), grn()) == {"unmatched_line"}


def test_vendor_differs_from_po_vendor() -> None:
    assert codes(invoice(vendor_id="SYN-V-002"), po(), grn()) == {"vendor_po_mismatch"}
