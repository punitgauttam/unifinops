"""Load a versioned anomaly model (hash-checked) and score feature snapshots.

A score is a REVIEW SIGNAL, never a finding of fraud or misconduct. Every result carries the model
version, artifact hash, feature snapshot, and the rule-baseline hits, for the audit trail.
"""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

import joblib  # type: ignore[import-untyped]
from pydantic import BaseModel

from backend.services.policy_config import PolicyConfig
from ml.anomaly import DEFAULT_VERSION, MODELS_DIR, rule_hits
from ml.features import FeatureSnapshot, to_vector

SCORE_PLACES = Decimal("0.0001")
DISCLAIMER = "Review signal from a model trained on SYNTHETIC data; not a finding of fraud."


class ModelIntegrityError(RuntimeError):
    pass


class RiskScore(BaseModel):
    model_version: str
    model_sha256: str
    score: Decimal
    threshold: Decimal
    flagged: bool
    rule_hits: list[str]
    features: FeatureSnapshot
    disclaimer: str = DISCLAIMER


class AnomalyModel:
    def __init__(self, model: Any, meta: dict[str, Any]) -> None:
        self._model, self.meta = model, meta
        self.version: str = meta["version"]
        self.threshold = Decimal(str(meta["threshold"])).quantize(SCORE_PLACES)

    @classmethod
    def load(cls, version: str = DEFAULT_VERSION, root: Path = MODELS_DIR) -> AnomalyModel:
        if not version.replace("-", "").isalnum():
            raise ModelIntegrityError(f"invalid model version {version!r}")
        folder = root / version
        meta = json.loads((folder / "metadata.json").read_text("utf-8"))
        artifact = folder / "model.joblib"
        digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
        if digest != meta["artifact_sha256"] or meta["version"] != version:
            raise ModelIntegrityError(f"model {version} failed its integrity check")
        # The artifact is our own file, verified against its recorded SHA-256 above.
        return cls(joblib.load(artifact), meta)

    def score(self, features: FeatureSnapshot, cfg: PolicyConfig) -> RiskScore:
        raw = -float(self._model.score_samples([to_vector(features)])[0])
        score = Decimal(str(raw)).quantize(SCORE_PLACES)
        return RiskScore(
            model_version=self.version,
            model_sha256=self.meta["artifact_sha256"],
            score=score,
            threshold=self.threshold,
            flagged=score > self.threshold,
            rule_hits=rule_hits(features, cfg),
            features=features,
        )


@lru_cache(maxsize=4)
def get_model(version: str = DEFAULT_VERSION) -> AnomalyModel:
    return AnomalyModel.load(version)
