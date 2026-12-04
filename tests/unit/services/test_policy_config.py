from decimal import Decimal

from backend.services.policy_config import load_policy_config


def test_config_is_illustrative_and_typed() -> None:
    cfg = load_policy_config()
    assert cfg.illustrative is True
    assert cfg.competitive_bid_required_usd == Decimal("100000")
    assert cfg.federal_cost_analysis_usd == Decimal("10000")
    assert cfg.tax_rate == Decimal("0.08")
    assert cfg.price_tolerance_pct == Decimal("2.0")
    assert cfg.split_window_days == 30
    assert len(cfg.sha256) == 64


def test_config_hash_is_stable() -> None:
    assert load_policy_config().sha256 == load_policy_config().sha256
