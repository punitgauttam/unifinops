"""`make wf3` (the scheduled CLI) against PostgreSQL: expected ranking, financial facts untouched."""

from __future__ import annotations

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.db.seed import load_dataset
from workflows.wf3_funds import main

pytestmark = pytest.mark.integration
FINANCIAL_TABLES = ("budgets", "funds", "grn_lines", "grns", "invoice_lines", "invoices",
                    "ledger_entries", "po_lines", "purchase_orders", "requisitions", "vendors")  # fmt: skip


def fingerprint(engine: Engine) -> dict[str, tuple[int, str]]:
    out = {}
    with engine.connect() as conn:
        for table in FINANCIAL_TABLES:  # fixed allowlist above, not user input
            row = conn.execute(text(
                f"SELECT count(*), md5(coalesce(string_agg(x::text, '|' ORDER BY x::text), '')) "  # noqa: S608
                f"FROM {table} x"
            )).one()  # fmt: skip
            out[table] = (row[0], row[1])
    return out


def test_wf3_cli_ranks_funds_and_does_not_alter_financial_records(
    migrated_engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    with Session(migrated_engine) as session:
        load_dataset(session, get_settings().synthetic_data_dir)
        session.commit()
    before = fingerprint(migrated_engine)
    assert main([]) == 0
    printed = capsys.readouterr().out
    assert "at risk (ranked): SYN-F-05, SYN-F-03, SYN-F-10, SYN-F-07" in printed
    assert "owner briefs: 2" in printed
    assert fingerprint(migrated_engine) == before
    with migrated_engine.connect() as conn:
        runs = conn.execute(text("SELECT count(*) FROM workflow_runs WHERE workflow = 'WF3'"))
        assert runs.scalar_one() == 3  # one scan + one brief per owner; advisory records only
