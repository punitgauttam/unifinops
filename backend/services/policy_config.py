"""Typed view of config/policy_thresholds.yaml (ILLUSTRATIVE, not current UC policy)."""

from __future__ import annotations

import hashlib
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict

from backend.config import get_settings


class PolicyConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    version: int
    illustrative: bool
    sha256: str
    competitive_bid_required_usd: Decimal
    federal_cost_analysis_usd: Decimal
    federal_simplified_acquisition_usd: Decimal
    currency: str
    tax_rate: Decimal
    price_tolerance_pct: Decimal
    quantity_tolerance_units: int
    tax_rounding_tolerance_usd: Decimal
    min_competitive_quotes: int
    split_window_days: int
    split_same_vendor_required: bool
    high_value_human_review_usd: Decimal
    at_risk_projected_overrun_pct: Decimal
    anomaly_min_po_match_ratio: Decimal
    anomaly_max_invoices_last_30d: int
    watch_projected_utilization_pct: Decimal
    max_iterations_default: int
    max_tool_calls_default: int
    thresholds_source: dict[str, Any]


def _dec(value: object) -> Decimal:
    return Decimal(str(value))


@lru_cache(maxsize=4)
def _load(path: Path) -> PolicyConfig:
    raw_bytes = path.read_bytes()
    raw: dict[str, Any] = yaml.safe_load(raw_bytes)
    t = raw["thresholds"]
    return PolicyConfig(
        version=raw["version"],
        illustrative=raw["illustrative"],
        sha256=hashlib.sha256(raw_bytes).hexdigest(),
        competitive_bid_required_usd=_dec(t["competitive_bid_required_usd"]["value"]),
        federal_cost_analysis_usd=_dec(t["federal_cost_analysis_usd"]["value"]),
        federal_simplified_acquisition_usd=_dec(t["federal_simplified_acquisition_usd"]["value"]),
        currency=raw["invoice"]["currency"],
        tax_rate=_dec(raw["invoice"]["tax_rate_pct"]) / Decimal(100),
        price_tolerance_pct=_dec(raw["matching"]["price_tolerance_pct"]),
        quantity_tolerance_units=raw["matching"]["quantity_tolerance_units"],
        tax_rounding_tolerance_usd=_dec(raw["matching"]["tax_rounding_tolerance_usd"]),
        min_competitive_quotes=raw["bidding"]["min_competitive_quotes"],
        split_window_days=raw["split_purchase"]["window_days"],
        split_same_vendor_required=raw["split_purchase"]["same_vendor_required"],
        high_value_human_review_usd=_dec(raw["review"]["high_value_human_review_usd"]),
        at_risk_projected_overrun_pct=_dec(raw["fund_monitoring"]["at_risk_projected_overrun_pct"]),
        watch_projected_utilization_pct=_dec(
            raw["fund_monitoring"]["watch_projected_utilization_pct"]
        ),
        anomaly_min_po_match_ratio=_dec(raw["anomaly_rules"]["min_po_match_ratio"]),
        anomaly_max_invoices_last_30d=raw["anomaly_rules"]["max_invoices_last_30d"],
        max_iterations_default=raw["agents"]["max_iterations_default"],
        max_tool_calls_default=raw["agents"]["max_tool_calls_default"],
        thresholds_source={
            name: {k: v for k, v in spec.items() if k != "value"} for name, spec in t.items()
        },
    )


def load_policy_config(path: Path | None = None) -> PolicyConfig:
    return _load((path or get_settings().policy_config_path).resolve())
