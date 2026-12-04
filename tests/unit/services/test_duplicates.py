import datetime as dt
from decimal import Decimal

from backend.domain.models import InvoiceRec
from backend.services.duplicates import find_duplicates

from .factories import invoice


def rec(number: str, vendor_id: str = "SYN-V-001", rid: str = "SYN-INV-H1") -> InvoiceRec:
    return InvoiceRec(
        id=rid,
        vendor_id=vendor_id,
        invoice_number=number,
        invoice_date=dt.date(2026, 1, 1),
        total=Decimal("10.00"),
        status="paid",
    )


def test_same_vendor_and_number_is_duplicate() -> None:
    findings = find_duplicates(invoice(invoice_number="T-1001"), [rec("T-1001")])
    assert [f.code for f in findings] == ["duplicate_invoice"]
    assert findings[0].evidence == ["invoice:SYN-INV-H1"]


def test_number_normalization_catches_case_and_spacing() -> None:
    assert find_duplicates(invoice(invoice_number="t 1001"), [rec("T-1001")])


def test_other_vendor_same_number_is_not_duplicate() -> None:
    assert find_duplicates(invoice(invoice_number="T-1001"), [rec("T-1001", "SYN-V-002")]) == []


def test_record_is_not_its_own_duplicate() -> None:
    assert (
        find_duplicates(invoice(invoice_number="T-1001"), [rec("T-1001")], self_id="SYN-INV-H1")
        == []
    )


def test_missing_number_cannot_be_checked() -> None:
    assert find_duplicates(invoice(invoice_number=None), [rec("T-1001")]) == []
