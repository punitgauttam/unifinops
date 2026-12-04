"""Anomaly-model features: one definition shared by training, scoring, drift, and audit.

Money stays Decimal in the snapshot (which is what the audit log stores); it becomes a float only
inside the model input vector, where it is a statistical feature, not an amount used for any
financial decision.
"""

from __future__ import annotations

import csv
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel, ConfigDict

FEATURES = (
    "amount_usd",
    "days_since_vendor_onboarded",
    "invoices_last_30d",
    "po_match_ratio",
    "is_duplicate",
)


class FeatureSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    amount_usd: Decimal
    days_since_vendor_onboarded: int
    invoices_last_30d: int
    po_match_ratio: Decimal
    is_duplicate: bool


class LabelledRow(BaseModel):
    transaction_id: str
    features: FeatureSnapshot
    is_anomaly: bool
    anomaly_type: str


def to_vector(s: FeatureSnapshot) -> list[float]:
    return [
        float(s.amount_usd),
        float(s.days_since_vendor_onboarded),
        float(s.invoices_last_30d),
        float(s.po_match_ratio),
        1.0 if s.is_duplicate else 0.0,
    ]


def parse_row(row: dict[str, str]) -> LabelledRow:
    return LabelledRow(
        transaction_id=row["transaction_id"],
        features=FeatureSnapshot(
            amount_usd=Decimal(row["amount_usd"]),
            days_since_vendor_onboarded=int(row["days_since_vendor_onboarded"]),
            invoices_last_30d=int(row["invoices_last_30d"]),
            po_match_ratio=Decimal(row["po_match_ratio"]),
            is_duplicate=row["is_duplicate"] == "true",
        ),
        is_anomaly=row["is_anomaly"] == "true",
        anomaly_type=row["anomaly_type"],
    )


def load_rows(path: Path) -> list[LabelledRow]:
    with path.open(encoding="utf-8", newline="") as handle:
        return [parse_row(r) for r in csv.DictReader(handle)]


def rows_from_dicts(rows: list[dict[str, object]]) -> list[LabelledRow]:
    return [parse_row({k: str(v) for k, v in r.items()}) for r in rows]
