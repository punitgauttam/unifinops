from backend.domain.findings import Finding, decide_outcome, make_finding


def f(code: str) -> Finding:
    return make_finding(code, "test")


def test_no_findings_is_ready() -> None:
    assert decide_outcome([]) == "ready_for_human_review"


def test_info_only_is_ready() -> None:
    assert decide_outcome([f("high_value")]) == "ready_for_human_review"


def test_needs_information_beats_info() -> None:
    assert decide_outcome([f("high_value"), f("missing_grn")]) == "needs_more_information"


def test_blocking_beats_everything() -> None:
    assert decide_outcome([f("missing_grn"), f("duplicate_invoice")]) == "blocked"


def test_unknown_code_fails_closed() -> None:
    assert make_finding("something_new", "x").severity == "needs_information"
    assert decide_outcome([f("something_new")]) == "needs_more_information"


def test_missing_field_codes_need_information() -> None:
    assert make_finding("missing_field:invoice_date", "x").severity == "needs_information"
