from backend.services.policy_config import load_policy_config
from backend.services.validation import validate_invoice

from .factories import invoice

CFG = load_policy_config()


def codes(inv: object) -> set[str]:
    return {f.code for f in validate_invoice(inv, CFG)}  # type: ignore[arg-type]


def test_clean_invoice_has_no_findings() -> None:
    assert codes(invoice()) == set()


def test_missing_fields_are_reported_not_invented() -> None:
    inv = invoice(invoice_date=None, invoice_number=None)
    assert codes(inv) == {"missing_field:invoice_date", "missing_field:invoice_number"}


def test_missing_totals_are_reported() -> None:
    assert "missing_field:total" in codes(invoice(total=None).model_copy(update={"total": None}))


def test_total_must_equal_subtotal_plus_tax() -> None:
    assert codes(invoice(total="999.99")) == {"total_mismatch"}


def test_subtotal_must_equal_sum_of_lines() -> None:
    inv = invoice()
    assert codes(inv.model_copy(update={"subtotal": inv.subtotal + 1, "total": inv.total + 1})) >= {
        "total_mismatch"
    }


def test_line_amount_must_equal_quantity_times_price() -> None:
    inv = invoice()
    bad_line = inv.lines[0].model_copy(update={"amount": inv.lines[0].amount + 1})
    assert "total_mismatch" in codes(inv.model_copy(update={"lines": [bad_line, *inv.lines[1:]]}))


def test_tax_at_wrong_rate_is_tax_error() -> None:
    assert codes(invoice(tax="23.75")) == {"tax_error"}


def test_one_cent_tax_rounding_is_tolerated() -> None:
    inv = invoice()
    assert codes(invoice(tax=str(inv.tax + CFG.tax_rounding_tolerance_usd))) == set()


def test_currency_other_than_configured_needs_review() -> None:
    assert codes(invoice(currency="EUR")) == {"currency_mismatch"}


def test_no_lines_is_missing_field() -> None:
    assert "missing_field:lines" in codes(invoice().model_copy(update={"lines": []}))
