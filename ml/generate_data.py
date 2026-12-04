"""Generate a small deterministic synthetic transaction dataset for reproducibility checks."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
from pathlib import Path

FIELDS = [
    "transaction_id",
    "vendor_id",
    "department_id",
    "amount_gbp",
    "days_since_vendor_onboarded",
    "invoices_last_30d",
    "po_match_ratio",
    "is_duplicate",
    "is_anomaly",
    "anomaly_type",
]


def generate_rows(seed: int, count: int) -> list[dict[str, object]]:
    rng = random.Random(seed)  # nosec B311 - seeded PRNG for reproducible synthetic data, not security
    rows: list[dict[str, object]] = []
    anomaly_types = ["duplicate", "unusual_amount", "po_mismatch", "vendor_frequency"]
    anomaly_indices = set(rng.sample(range(count), k=max(1, count // 20))) if count >= 20 else set()

    for index in range(count):
        is_anomaly = index in anomaly_indices
        amount = round(rng.uniform(40, 12_000), 2)
        days_onboarded = rng.randint(30, 4_000)
        invoices_last_30d = rng.randint(1, 8)
        match_ratio = round(rng.uniform(0.95, 1.0), 3)
        is_duplicate = False
        anomaly_type = "none"

        if is_anomaly:
            anomaly_type = rng.choice(anomaly_types)
            if anomaly_type == "duplicate":
                is_duplicate = True
            elif anomaly_type == "unusual_amount":
                amount = round(rng.uniform(30_000, 90_000), 2)
            elif anomaly_type == "po_mismatch":
                match_ratio = round(rng.uniform(0.2, 0.75), 3)
            elif anomaly_type == "vendor_frequency":
                invoices_last_30d = rng.randint(18, 40)

        rows.append(
            {
                "transaction_id": f"SYN-TXN-{index + 1:06d}",
                "vendor_id": f"SYN-V-{rng.randint(1, 50):03d}",
                "department_id": f"SYN-D-{rng.randint(1, 10):02d}",
                "amount_gbp": f"{amount:.2f}",
                "days_since_vendor_onboarded": days_onboarded,
                "invoices_last_30d": invoices_last_30d,
                "po_match_ratio": f"{match_ratio:.3f}",
                "is_duplicate": str(is_duplicate).lower(),
                "is_anomaly": str(is_anomaly).lower(),
                "anomaly_type": anomaly_type,
            }
        )
    return rows


def write_dataset(output: Path, seed: int, count: int) -> dict[str, object]:
    output.parent.mkdir(parents=True, exist_ok=True)
    rows = generate_rows(seed, count)
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)

    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    manifest = {
        "synthetic": True,
        "seed": seed,
        "row_count": count,
        "file": output.name,
        "sha256": digest,
        "generator": "ml.generate_data",
        "generator_version": "0.1.0",
    }
    manifest_path = output.with_suffix(output.suffix + ".manifest.json")
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--rows", type=int, default=500)
    parser.add_argument("--output", type=Path, default=Path("data/synthetic/transactions.csv"))
    args = parser.parse_args()
    if args.rows < 1:
        parser.error("--rows must be at least 1")
    manifest = write_dataset(args.output, args.seed, args.rows)
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
