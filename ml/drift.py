"""Feature drift check (PSI) for the anomaly model: `make drift`.

Compares two fresh SYNTHETIC batches with the model's training features:
- control: same generator, new seed, no shift -> must NOT alert;
- shifted: many new vendors and inflated amounts -> must alert.
Exits non-zero if the detector misses the shift or raises a false alarm. Writes reports/drift.json
and reports/drift.md.

PSI = sum over bins of (actual% - expected%) * ln(actual% / expected%), with bins from the
training-feature deciles. Rule of thumb: < 0.1 stable, 0.1-0.2 moderate, > 0.2 significant.
"""

from __future__ import annotations

import json
import random
import sys
from decimal import Decimal
from typing import Any

import numpy as np
from sklearn.model_selection import train_test_split

from backend.config import REPO_ROOT, get_settings
from ml.anomaly import SEED, TEST_SIZE
from ml.features import FEATURES, LabelledRow, load_rows, rows_from_dicts, to_vector
from ml.generate_data import generate_rows

ALERT_PSI = 0.2
BINS = 10
EPS = 1e-4
BATCH = 600
CONTROL_SEED, SHIFT_SEED = 1001, 2002
NEW_VENDOR_SHARE, AMOUNT_FACTOR = 0.6, Decimal("1.8")
REPORT_JSON = REPO_ROOT / "reports" / "drift.json"
REPORT_MD = REPO_ROOT / "reports" / "drift.md"


def psi(expected: np.ndarray[Any, Any], actual: np.ndarray[Any, Any]) -> float:
    edges = np.unique(np.quantile(expected, np.linspace(0, 1, BINS + 1)))
    if len(edges) <= 2:  # (near-)constant or binary feature: compare value frequencies
        values = np.union1d(np.unique(expected), np.unique(actual))
        e = np.array([np.mean(expected == v) for v in values])
        a = np.array([np.mean(actual == v) for v in values])
    else:
        inner = edges[1:-1]
        e = np.bincount(np.searchsorted(inner, expected, side="right"), minlength=len(inner) + 1)
        a = np.bincount(np.searchsorted(inner, actual, side="right"), minlength=len(inner) + 1)
        e, a = e / e.sum(), a / a.sum()
    e, a = np.clip(e, EPS, None), np.clip(a, EPS, None)
    return float(np.sum((a - e) * np.log(a / e)))


def training_matrix() -> np.ndarray[Any, Any]:
    rows = load_rows(get_settings().synthetic_data_dir / "transactions.csv")
    train_rows, _ = train_test_split(
        rows, test_size=TEST_SIZE, random_state=SEED, stratify=[r.is_anomaly for r in rows]
    )
    return np.array([to_vector(r.features) for r in train_rows])


def shifted_batch(seed: int) -> list[LabelledRow]:
    raw = generate_rows(seed, BATCH)
    rng = random.Random(seed)  # nosec B311 - seeded PRNG for a reproducible synthetic shift
    for row in raw:
        if rng.random() < NEW_VENDOR_SHARE:
            row["days_since_vendor_onboarded"] = rng.randint(1, 60)
        row["amount_usd"] = f"{(Decimal(str(row['amount_usd'])) * AMOUNT_FACTOR):.2f}"
    return rows_from_dicts(raw)


def compare(name: str, train: np.ndarray[Any, Any], batch: list[LabelledRow]) -> dict[str, Any]:
    matrix = np.array([to_vector(r.features) for r in batch])
    scores = {f: round(psi(train[:, i], matrix[:, i]), 4) for i, f in enumerate(FEATURES)}
    drifted = sorted(f for f, v in scores.items() if v > ALERT_PSI)
    return {"batch": name, "rows": len(batch), "psi": scores, "alert": bool(drifted),
            "drifted_features": drifted}  # fmt: skip


def main() -> int:
    train = training_matrix()
    control = compare("control", train, rows_from_dicts(generate_rows(CONTROL_SEED, BATCH)))
    shifted = compare("shifted", train, shifted_batch(SHIFT_SEED))
    ok = shifted["alert"] and not control["alert"]
    report = {
        "synthetic": True,
        "method": f"PSI, {BINS} training-decile bins, alert above {ALERT_PSI}",
        "shift": {"new_vendor_share": NEW_VENDOR_SHARE, "amount_factor": str(AMOUNT_FACTOR)},
        "results": [control, shifted],
        "detector_ok": ok,
    }
    REPORT_JSON.write_text(json.dumps(report, indent=2) + "\n", "utf-8", newline="\n")
    lines = ["# Feature drift check (PSI, SYNTHETIC batches)", "",
             f"Method: {report['method']}. Shifted batch: {int(NEW_VENDOR_SHARE * 100)}% new "
             f"vendors (onboarded 1-60 days ago), amounts x{AMOUNT_FACTOR}.", "",
             "| Feature | Control PSI | Shifted PSI |", "|---|---|---|"]  # fmt: skip
    lines += [f"| {f} | {control['psi'][f]} | {shifted['psi'][f]} |" for f in FEATURES]
    lines += ["", f"Control alert: {control['alert']}. Shifted alert: {shifted['alert']} "
              f"({', '.join(shifted['drifted_features']) or 'none'}).",
              f"Detector check: {'PASS' if ok else 'FAIL'}."]  # fmt: skip
    REPORT_MD.write_text("\n".join(lines) + "\n", "utf-8", newline="\n")
    for r in (control, shifted):
        print(f"{r['batch']}: alert={r['alert']} drifted={r['drifted_features']} psi={r['psi']}")
    if shifted["alert"]:
        print(f"ALERT: drift on {', '.join(shifted['drifted_features'])} in the shifted batch "
              "(expected; retraining would need a new versioned dataset and model version).")  # fmt: skip
    print("DRIFT CHECK:", "PASS" if ok else "FAIL (detector missed the shift or false alarm)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
