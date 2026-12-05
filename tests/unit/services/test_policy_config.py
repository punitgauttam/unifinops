import json
import re
from decimal import Decimal
from typing import Any

import yaml

from backend.config import REPO_ROOT
from backend.services.policy_config import load_policy_config
from backend.services.thresholds import bid_threshold
from rag.chunks import FIXTURE_CHUNKS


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


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).replace("’", "'").strip()


RAW = yaml.safe_load((REPO_ROOT / "config" / "policy_thresholds.yaml").read_text("utf-8"))
CHUNKS = [json.loads(line) for line in FIXTURE_CHUNKS.read_text("utf-8").splitlines() if line]


def _entries() -> list[tuple[str, dict[str, Any]]]:
    return [(k, v) for group in ("thresholds", "reference_only") for k, v in RAW[group].items()]


def test_every_threshold_has_a_status_and_verification_date() -> None:
    for name, spec in _entries():
        assert spec["status"] in {"verified", "illustrative"}, name
        assert spec["verified_on"], name


def test_verified_entries_cite_an_official_source_section_and_exact_quote() -> None:
    """A 'verified' quote must appear verbatim in the committed real-text chunks of its source."""
    for name, spec in _entries():
        if spec["status"] != "verified":
            continue
        source = RAW["sources"][spec["source"]]
        assert source["url"].startswith(
            ("https://policy.ucop.edu/", "https://procurement.ucop.edu/")
        )
        assert spec["section"] and spec["quote"], name
        text = " ".join(_norm(c["text"]) for c in CHUNKS if c["doc_id"] == spec["source"])
        assert _norm(spec["quote"]) in text, f"{name}: quote not found in {spec['source']} chunks"
        if "value" in spec:
            assert f"${spec['value']:,}" in spec["quote"], name


def test_bus43_source_is_the_interim_policy_effective_2026_01_26() -> None:
    bus43 = RAW["sources"]["bfb-bus-43"]
    assert str(bus43["issued"]) == str(bus43["effective"]) == "2026-01-26"
    assert "INTERIM" in bus43["title"]
    manifest = json.loads((REPO_ROOT / "data" / "knowledge" / "manifest.json").read_text("utf-8"))
    shas = {s["doc_id"]: s["sha256"] for s in manifest["sources"]}
    assert shas["bfb-bus-43"] == bus43["sha256"]
    assert shas["ucop-bus-43-news"] == RAW["sources"]["ucop-bus-43-news"]["sha256"]


def test_federal_cost_analysis_level_is_illustrative_not_a_policy_claim() -> None:
    spec = RAW["thresholds"]["federal_cost_analysis_usd"]
    assert spec["status"] == "illustrative" and spec["source"] is None
    assert "NOT a BUS-43 threshold" in spec["notes"]


def test_federal_and_uc_lines_are_separate_and_federal_never_relaxes_uc() -> None:
    cfg = load_policy_config()
    assert cfg.competitive_bid_required_usd == Decimal("100000")
    assert cfg.federal_simplified_acquisition_usd == Decimal("350000")
    assert "federal" in RAW["thresholds"]["federal_simplified_acquisition_usd"]["applies_to"]
    assert bid_threshold(True, cfg) == cfg.competitive_bid_required_usd
