from __future__ import annotations

import json
import shutil
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest

from backend.config import get_settings
from backend.services.policy_config import load_policy_config
from ml.anomaly import (
    DEFAULT_VERSION,
    MODELS_DIR,
    git_commit,
    model_card,
    pr_curve_svg,
    rule_hits,
    train,
)
from ml.drift import psi, shifted_batch
from ml.features import FeatureSnapshot, parse_row, to_vector
from ml.scoring import AnomalyModel, ModelIntegrityError

CFG = load_policy_config()
DATA = get_settings().synthetic_data_dir / "transactions.csv"
META = json.loads((MODELS_DIR / DEFAULT_VERSION / "metadata.json").read_text("utf-8"))


def snap(**kw: object) -> FeatureSnapshot:
    base: dict[str, object] = {"amount_usd": Decimal("1000"), "days_since_vendor_onboarded": 900,
                               "invoices_last_30d": 3, "po_match_ratio": Decimal("0.98"),
                               "is_duplicate": False}  # fmt: skip
    return FeatureSnapshot.model_validate({**base, **kw})


def test_rule_baseline_each_rule() -> None:
    assert rule_hits(snap(), CFG) == []
    assert rule_hits(snap(is_duplicate=True), CFG) == ["duplicate"]
    assert rule_hits(snap(amount_usd=Decimal("25000")), CFG) == ["high_amount"]
    assert rule_hits(snap(po_match_ratio=Decimal("0.899")), CFG) == ["low_po_match"]
    assert rule_hits(snap(invoices_last_30d=16), CFG) == ["high_vendor_frequency"]
    assert rule_hits(snap(invoices_last_30d=15), CFG) == []


def test_feature_parsing_and_vector() -> None:
    row = parse_row({"transaction_id": "T", "vendor_id": "V", "department_id": "D",
                     "amount_usd": "12.50", "days_since_vendor_onboarded": "30",
                     "invoices_last_30d": "2", "po_match_ratio": "0.975", "is_duplicate": "true",
                     "is_anomaly": "true", "anomaly_type": "duplicate"})  # fmt: skip
    assert row.features.amount_usd == Decimal("12.50") and row.is_anomaly
    assert to_vector(row.features) == [12.5, 30.0, 2.0, 0.975, 1.0]


def test_training_is_deterministic_and_matches_the_committed_artifact() -> None:
    result = train(CFG, DATA)
    assert result["metrics"] == META["metrics"]
    assert result["threshold"] == META["threshold"]
    assert result["split"]["stratified"] and result["split"]["test_anomalies"] == 30
    for method in ("isolation_forest", "rule_baseline"):
        assert set(result["metrics"][method]) >= {"precision", "recall", "f1", "average_precision"}


def test_metadata_records_lineage() -> None:
    assert META["version"] == DEFAULT_VERSION and META["synthetic"] is True
    manifest = json.loads((DATA.parent / "manifest.json").read_text("utf-8"))
    assert META["dataset_manifest_sha256"] == manifest["dataset_sha256"]
    assert len(META["training_data_sha256"]) == 64 and len(META["artifact_sha256"]) == 64
    assert META["git_commit"] == "unknown" or len(META["git_commit"]) == 40


def test_git_commit_reads_head() -> None:
    commit = git_commit()
    assert commit == "unknown" or len(commit) == 40


def test_reports_carry_disclaimers() -> None:
    assert "SYNTHETIC" in pr_curve_svg({"isolation_forest": [[0, 1], [1, 0.5]]},
                                       {"isolation_forest": {"average_precision": 0.9}})  # fmt: skip
    card = model_card({**META})
    assert "not a finding of fraud" in card and META["artifact_sha256"] in card


def test_scoring_flags_high_amount_but_not_a_normal_invoice() -> None:
    model = AnomalyModel.load()
    normal = model.score(snap(), CFG)
    unusual = model.score(snap(amount_usd=Decimal("60000")), CFG)
    assert not normal.flagged and unusual.flagged
    assert unusual.model_version == DEFAULT_VERSION and unusual.rule_hits == ["high_amount"]
    assert "not a finding of fraud" in unusual.disclaimer


def test_tampered_artifact_is_refused(tmp_path: Path) -> None:
    target = tmp_path / DEFAULT_VERSION
    shutil.copytree(MODELS_DIR / DEFAULT_VERSION, target)
    data = bytearray((target / "model.joblib").read_bytes())
    data[-1] ^= 0xFF
    (target / "model.joblib").write_bytes(bytes(data))
    with pytest.raises(ModelIntegrityError):
        AnomalyModel.load(DEFAULT_VERSION, root=tmp_path)


def test_version_names_cannot_escape_the_models_dir() -> None:
    with pytest.raises(ModelIntegrityError):
        AnomalyModel.load("../config")


def test_psi_is_zero_for_identical_and_large_for_shifted() -> None:
    rng = np.random.default_rng(0)
    base = rng.normal(100, 10, 2000)
    assert psi(base, base) < 1e-6
    assert psi(base, base * 1.8) > 0.2


def test_shifted_batch_is_synthetic_and_shifted() -> None:
    rows = shifted_batch(5)
    assert rows and min(r.features.days_since_vendor_onboarded for r in rows) <= 60


def test_candidate_version_never_overwrites_the_serving_reports(tmp_path: Path) -> None:
    from ml.anomaly import cmd_train

    models, reports = tmp_path / "models", tmp_path / "reports"
    assert cmd_train("iforest-test", force=False, use_mlflow=False,
                     models_dir=models, reports_dir=reports) == 0  # fmt: skip
    assert not reports.exists()  # serving reports untouched by a candidate
    target = models / "iforest-test"
    assert {p.name for p in target.iterdir()} == {
        "model.joblib",
        "metadata.json",
        "metrics.json",
        "pr_curve.svg",
        "model_card.md",
    }
    meta = json.loads((target / "metadata.json").read_text("utf-8"))
    for key in ("training_data_sha256", "dataset_manifest_sha256", "git_commit", "params",
                "metrics", "threshold", "artifact_sha256"):  # fmt: skip
        assert key in meta, key
    assert meta["params"]["random_state"] == 42 and meta["split"]["seed"] == 42
    committed = json.loads((MODELS_DIR / DEFAULT_VERSION / "metadata.json").read_text("utf-8"))
    assert meta["metrics"] == committed["metrics"] and meta["threshold"] == committed["threshold"]
    # immutable: the same version is refused without --force
    assert cmd_train("iforest-test", force=False, use_mlflow=False,
                     models_dir=models, reports_dir=reports) == 1  # fmt: skip


def test_train_rejects_path_like_versions(tmp_path: Path) -> None:
    from ml.anomaly import cmd_train

    assert cmd_train("../escape", force=False, use_mlflow=False, models_dir=tmp_path) == 2
    assert list(tmp_path.iterdir()) == []
