"""Anomaly model training: IsolationForest vs a rule baseline on a held-out split, with MLflow.

    uv run python -m ml.anomaly train [--version iforest-v1] [--force]
    uv run python -m ml.anomaly verify      # retrain in memory; metrics must equal the artifact's

Scores are REVIEW SIGNALS on SYNTHETIC data, never findings of fraud or misconduct.
Writes ml/models/<version>/ (model.joblib + metadata.json), reports/model_card.md,
reports/anomaly_metrics.json, reports/pr_curve.svg, and an MLflow run in reports/mlruns
(local file store, no server).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import joblib  # type: ignore[import-untyped]
from sklearn.ensemble import IsolationForest
from sklearn.metrics import average_precision_score, precision_recall_curve
from sklearn.model_selection import train_test_split

from backend.config import REPO_ROOT, get_settings
from backend.services.policy_config import PolicyConfig, load_policy_config
from ml.features import FEATURES, FeatureSnapshot, LabelledRow, load_rows, to_vector

SEED = 42
TEST_SIZE = 0.3
PARAMS: dict[str, Any] = {"n_estimators": 200, "contamination": 0.05, "max_samples": 256}
DEFAULT_VERSION = "iforest-v1"
MODELS_DIR = REPO_ROOT / "ml" / "models"
REPORTS = REPO_ROOT / "reports"
MLRUNS = REPORTS / "mlruns"
MODEL_CARD = REPORTS / "model_card.md"
METRICS_JSON = REPORTS / "anomaly_metrics.json"
PR_SVG = REPORTS / "pr_curve.svg"


def rule_hits(s: FeatureSnapshot, cfg: PolicyConfig) -> list[str]:
    """The simple baseline: deterministic rules a reviewer could apply by hand."""
    hits = []
    if s.is_duplicate:
        hits.append("duplicate")
    if s.amount_usd >= cfg.high_value_human_review_usd:
        hits.append("high_amount")
    if s.po_match_ratio < cfg.anomaly_min_po_match_ratio:
        hits.append("low_po_match")
    if s.invoices_last_30d > cfg.anomaly_max_invoices_last_30d:
        hits.append("high_vendor_frequency")
    return hits


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git_commit() -> str:
    """Read HEAD without a subprocess; 'unknown' outside a git checkout."""
    git = REPO_ROOT / ".git"
    try:
        head = (git / "HEAD").read_text("utf-8").strip()
        if not head.startswith("ref: "):
            return head
        ref = head.removeprefix("ref: ")
        if (git / ref).exists():
            return (git / ref).read_text("utf-8").strip()
        for line in (git / "packed-refs").read_text("utf-8").splitlines():
            if line.endswith(" " + ref):
                return line.split(" ")[0]
    except OSError:
        pass
    return "unknown"


def _prf(labels: list[bool], predicted: list[bool]) -> dict[str, float]:
    tp = sum(1 for y, p in zip(labels, predicted, strict=True) if y and p)
    fp = sum(1 for y, p in zip(labels, predicted, strict=True) if not y and p)
    fn = sum(1 for y, p in zip(labels, predicted, strict=True) if y and not p)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"precision": round(precision, 4), "recall": round(recall, 4), "f1": round(f1, 4),
            "tp": tp, "fp": fp, "fn": fn}  # fmt: skip


def _by_type(rows: list[LabelledRow], predicted: list[bool]) -> dict[str, str]:
    out: dict[str, list[int]] = {}
    for r, p in zip(rows, predicted, strict=True):
        if r.is_anomaly:
            hit = out.setdefault(r.anomaly_type, [0, 0])
            hit[0] += int(p)
            hit[1] += 1
    return {k: f"{v[0]}/{v[1]}" for k, v in sorted(out.items())}


def train(cfg: PolicyConfig, data_path: Path) -> dict[str, Any]:
    """Deterministic for a given dataset, seed, and library versions."""
    rows = load_rows(data_path)
    labels = [r.is_anomaly for r in rows]
    train_rows, test_rows = train_test_split(
        rows, test_size=TEST_SIZE, random_state=SEED, stratify=labels
    )
    model = IsolationForest(random_state=SEED, **PARAMS)
    model.fit([to_vector(r.features) for r in train_rows])  # unsupervised: labels unused
    y = [r.is_anomaly for r in test_rows]
    scores = [-float(s) for s in model.score_samples([to_vector(r.features) for r in test_rows])]
    threshold = -float(model.offset_)
    model_pred = [s > threshold for s in scores]
    rule_scores = [float(len(rule_hits(r.features, cfg))) for r in test_rows]
    rule_pred = [s > 0 for s in rule_scores]
    curves = {}
    for name, sc in (("isolation_forest", scores), ("rule_baseline", rule_scores)):
        precision, recall, _ = precision_recall_curve(y, sc)
        curves[name] = [[round(float(r), 4), round(float(p), 4)] for p, r in zip(precision, recall, strict=True)]  # fmt: skip
    metrics = {
        "isolation_forest": {**_prf(y, model_pred),
                             "average_precision": round(float(average_precision_score(y, scores)), 4),
                             "recall_by_type": _by_type(test_rows, model_pred)},
        "rule_baseline": {**_prf(y, rule_pred),
                          "average_precision": round(float(average_precision_score(y, rule_scores)), 4),
                          "recall_by_type": _by_type(test_rows, rule_pred)},
    }  # fmt: skip
    return {
        "model": model,
        "threshold": round(threshold, 6),
        "metrics": metrics,
        "curves": curves,
        "split": {
            "train": len(train_rows),
            "test": len(test_rows),
            "test_anomalies": sum(y),
            "seed": SEED,
            "test_size": TEST_SIZE,
            "stratified": True,
        },  # fmt: skip
        "train_features": [to_vector(r.features) for r in train_rows],
    }


def pr_curve_svg(curves: dict[str, list[list[float]]], metrics: dict[str, Any]) -> str:
    w, h, pad = 520, 380, 50
    colors = {"isolation_forest": "#1f5fa8", "rule_baseline": "#c0392b"}

    def pt(r: float, p: float) -> str:
        return f"{pad + r * (w - 2 * pad):.1f},{h - pad - p * (h - 2 * pad):.1f}"

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" font-family="sans-serif" font-size="12">',
        f'<rect width="{w}" height="{h}" fill="white"/>',
        f'<text x="{w / 2}" y="20" text-anchor="middle" font-size="14">Precision-recall, held-out split (SYNTHETIC data)</text>',
        f'<line x1="{pad}" y1="{h - pad}" x2="{w - pad}" y2="{h - pad}" stroke="black"/>',
        f'<line x1="{pad}" y1="{pad}" x2="{pad}" y2="{h - pad}" stroke="black"/>',
        f'<text x="{w / 2}" y="{h - 12}" text-anchor="middle">Recall</text>',
        f'<text x="14" y="{h / 2}" text-anchor="middle" transform="rotate(-90 14 {h / 2})">Precision</text>',
    ]  # fmt: skip
    for t in (0.0, 0.5, 1.0):
        x, y = pt(t, 0).split(",")[0], pt(0, t).split(",")[1]
        parts.append(f'<text x="{x}" y="{h - pad + 16}" text-anchor="middle">{t:.1f}</text>')
        parts.append(f'<text x="{pad - 8}" y="{y}" text-anchor="end">{t:.1f}</text>')
    for i, (name, points) in enumerate(curves.items()):
        ordered = sorted(points)
        poly = " ".join(pt(r, p) for r, p in ordered)
        ap = metrics[name]["average_precision"]
        parts.append(f'<polyline fill="none" stroke="{colors[name]}" stroke-width="2" points="{poly}"/>')  # fmt: skip
        parts.append(f'<text x="{w - pad - 4}" y="{pad + 16 + 16 * i}" text-anchor="end" fill="{colors[name]}">{name.replace("_", " ")} (AP {ap})</text>')  # fmt: skip
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def model_card(meta: dict[str, Any]) -> str:
    m = meta["metrics"]
    rows = "\n".join(
        f"| {name.replace('_', ' ')} | {v['precision']} | {v['recall']} | {v['f1']} | "
        f"{v['average_precision']} | {', '.join(f'{k} {x}' for k, x in v['recall_by_type'].items())} |"
        for name, v in m.items()
    )
    return f"""# Model card: {meta["version"]} (anomaly review signal)

**SYNTHETIC data only. A score is a review signal, not a finding of fraud or misconduct.**

## Intended use
Rank invoices for extra human attention in WF1 (one invoice) and WF3 (a fund's invoices). The Risk
agent reports the score; it never changes a workflow outcome, and no decision is automated on it.

## Not for
Accusing a vendor or employee; blocking payment; any use on real UC or personal data.

## Data
`data/synthetic/transactions.csv` ({meta["split"]["train"] + meta["split"]["test"]} labelled synthetic
transactions, seed 42, about 5% injected anomalies of four types). Training file SHA-256
`{meta["training_data_sha256"]}`; dataset manifest SHA-256 `{meta["dataset_manifest_sha256"]}`.
Stratified held-out split: {meta["split"]["train"]} train / {meta["split"]["test"]} test
({meta["split"]["test_anomalies"]} anomalies in test), seed {meta["split"]["seed"]}.

## Model
scikit-learn IsolationForest {meta["params"]}, unsupervised (labels unused in training).
Features: {", ".join(meta["features"])}. Flag threshold {meta["threshold"]} (from the
contamination setting). scikit-learn {meta["sklearn_version"]}. Git commit `{meta["git_commit"]}`.
Artifact SHA-256 `{meta["artifact_sha256"]}` (checked before loading).

## Results (held-out split)

| Method | Precision | Recall | F1 | Average precision | Recall by anomaly type |
|---|---|---|---|---|---|
{rows}

The rule baseline uses the project's illustrative thresholds (`anomaly_rules` and the high-value
review amount in `config/policy_thresholds.yaml`). The synthetic anomalies were injected with
rule-shaped patterns, so the rule baseline is expected to do well here; the comparison shows what
the unsupervised model adds or misses, not real-world performance. PR curve: `reports/pr_curve.svg`.

## Limits
Synthetic, rule-shaped anomalies; small sample; no real fraud labels; features are simple. Drift is
checked with PSI (`make drift`). Retrain only on a new versioned dataset, as a new model version.
"""


def build_metadata(version: str, result: dict[str, Any], cfg: PolicyConfig, data_path: Path) -> dict[str, Any]:  # fmt: skip
    import sklearn

    manifest = get_settings().synthetic_data_dir / "manifest.json"
    return {
        "version": version,
        "synthetic": True,
        "features": list(FEATURES),
        "params": {**PARAMS, "random_state": SEED},
        "threshold": result["threshold"],
        "split": result["split"],
        "metrics": result["metrics"],
        "training_data_sha256": _sha256(data_path),
        "dataset_manifest_sha256": json.loads(manifest.read_text("utf-8"))["dataset_sha256"],
        "config_sha256": cfg.sha256,
        "git_commit": git_commit(),
        "sklearn_version": sklearn.__version__,
    }


def log_mlflow(meta: dict[str, Any], artifacts: list[Path]) -> str:
    import os

    # Project design: MLflow with a local file store and no server. MLflow 3.x keeps that backend in
    # maintenance mode behind this opt-out; SQLite (still local) is the documented migration path.
    os.environ.setdefault("MLFLOW_ALLOW_FILE_STORE", "true")
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    import mlflow

    mlflow.set_tracking_uri(MLRUNS.resolve().as_uri())
    mlflow.set_experiment("unifinops-anomaly")
    with mlflow.start_run(run_name=meta["version"]) as run:
        mlflow.log_params({**meta["params"], "test_size": TEST_SIZE, "seed": SEED})
        mlflow.set_tags({"model_version": meta["version"], "git_commit": meta["git_commit"],
                         "training_data_sha256": meta["training_data_sha256"],
                         "dataset_manifest_sha256": meta["dataset_manifest_sha256"],
                         "synthetic": "true"})  # fmt: skip
        for method, values in meta["metrics"].items():
            mlflow.log_metrics({f"{method}.{k}": float(v) for k, v in values.items()
                                if isinstance(v, int | float)})  # fmt: skip
        for path in artifacts:
            mlflow.log_artifact(str(path))
        run_id: str = run.info.run_id
    return run_id


def _write(path: Path, text: str) -> None:
    path.write_text(text, "utf-8", newline="\n")


def cmd_train(
    version: str,
    force: bool,
    use_mlflow: bool,
    models_dir: Path = MODELS_DIR,
    reports_dir: Path = REPORTS,
) -> int:
    """Train one immutable model version.

    Every version gets its own metrics, PR curve and model card next to the artifact. The project
    reports (reports/anomaly_metrics.json, pr_curve.svg, model_card.md) describe the SERVING model
    (DEFAULT_VERSION) only, so training a candidate never replaces what the poster and the API use.
    Promotion is a reviewed code change to DEFAULT_VERSION after `verify` and `make eval` pass.
    """
    if not version.replace("-", "").isalnum():
        print(f"invalid model version {version!r} (letters, digits and '-' only)")
        return 2
    cfg = load_policy_config()
    data_path = get_settings().synthetic_data_dir / "transactions.csv"
    target = models_dir / version
    if target.exists() and not force:
        print(f"{target.as_posix()} exists; versions are immutable "
              "(use a new --version, or --force to rebuild the same version deliberately)")  # fmt: skip
        return 1
    result = train(cfg, data_path)
    target.mkdir(parents=True, exist_ok=True)
    model_path = target / "model.joblib"
    joblib.dump(result["model"], model_path)
    meta = build_metadata(version, result, cfg, data_path)
    meta["artifact_sha256"] = _sha256(model_path)
    metrics_json = json.dumps({"version": version, "synthetic": True, "split": meta["split"],
                               "metrics": meta["metrics"], "pr_curve": result["curves"]},
                              indent=2) + "\n"  # fmt: skip
    outputs = {"metadata.json": json.dumps(meta, indent=2) + "\n", "metrics.json": metrics_json,
               "pr_curve.svg": pr_curve_svg(result["curves"], meta["metrics"]),
               "model_card.md": model_card(meta)}  # fmt: skip
    for name, body in outputs.items():
        _write(target / name, body)
    serving = version == DEFAULT_VERSION
    if serving:
        reports_dir.mkdir(parents=True, exist_ok=True)
        _write(reports_dir / METRICS_JSON.name, metrics_json)
        _write(reports_dir / PR_SVG.name, outputs["pr_curve.svg"])
        _write(reports_dir / MODEL_CARD.name, outputs["model_card.md"])
    if use_mlflow:
        run_id = log_mlflow(meta, [target / n for n in ("metadata.json", "model_card.md",
                                                        "pr_curve.svg", "metrics.json")])  # fmt: skip
        print(f"MLflow run {run_id} in {MLRUNS.relative_to(REPO_ROOT).as_posix()}")
    print(json.dumps(meta["metrics"], indent=2))
    print(f"wrote {target.as_posix()} (sha256 {meta['artifact_sha256'][:12]})")
    if not serving:
        print(f"candidate {version}: serving model {DEFAULT_VERSION} and reports/ are unchanged; "
              f"compare {target.as_posix()}/metrics.json before any promotion")  # fmt: skip
    return 0


def cmd_verify(version: str) -> int:
    """Reproducibility: retraining gives the stored metrics and threshold exactly."""
    cfg = load_policy_config()
    data_path = get_settings().synthetic_data_dir / "transactions.csv"
    meta = json.loads((MODELS_DIR / version / "metadata.json").read_text("utf-8"))
    problems = []
    if _sha256(data_path) != meta["training_data_sha256"]:
        problems.append("training data hash differs from the model's metadata")
    result = train(cfg, data_path)
    if result["metrics"] != meta["metrics"]:
        problems.append(f"metrics differ: {result['metrics']} vs {meta['metrics']}")
    if result["threshold"] != meta["threshold"]:
        problems.append(f"threshold differs: {result['threshold']} vs {meta['threshold']}")
    if problems:
        print("FAIL: " + "; ".join(problems))
        return 1
    print(f"PASS: retraining {version} reproduces its metrics and threshold.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Anomaly model training and verification.")
    parser.add_argument("command", choices=["train", "verify"])
    parser.add_argument("--version", default=DEFAULT_VERSION)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--no-mlflow", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "train":
        return cmd_train(args.version, args.force, not args.no_mlflow)
    return cmd_verify(args.version)


if __name__ == "__main__":
    sys.exit(main())
