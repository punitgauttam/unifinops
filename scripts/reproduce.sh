#!/usr/bin/env bash
# Generate the SYNTHETIC dataset twice from the same seed and compare hashes with each other
# and with the committed manifest (data/synthetic/manifest.json).
set -euo pipefail

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

uv run python -m ml.generate_data --seed 42 --out "$TMP_DIR/first" > /dev/null
uv run python -m ml.generate_data --seed 42 --out "$TMP_DIR/second" > /dev/null

hash_of() {
  uv run python -c "import json,sys; print(json.load(open(sys.argv[1]))['dataset_sha256'])" "$1"
}
FIRST="$(hash_of "$TMP_DIR/first/manifest.json")"
SECOND="$(hash_of "$TMP_DIR/second/manifest.json")"
COMMITTED="$(hash_of data/synthetic/manifest.json)"

echo "run 1     dataset_sha256 $FIRST"
echo "run 2     dataset_sha256 $SECOND"
echo "committed dataset_sha256 $COMMITTED"

if [[ "$FIRST" != "$SECOND" ]]; then
  echo "FAIL: two runs with the same seed produced different datasets." >&2
  diff <(sed -n '/"files"/,/}/p' "$TMP_DIR/first/manifest.json") \
       <(sed -n '/"files"/,/}/p' "$TMP_DIR/second/manifest.json") >&2 || true
  exit 1
fi
if [[ "$FIRST" != "$COMMITTED" ]]; then
  echo "FAIL: generated dataset differs from committed data/synthetic (run 'make data')." >&2
  diff <(sed -n '/"files"/,/}/p' data/synthetic/manifest.json) \
       <(sed -n '/"files"/,/}/p' "$TMP_DIR/first/manifest.json") >&2 || true
  exit 1
fi
echo "PASS: identical dataset hashes across runs and with the committed manifest."

# The anomaly model: retraining from the committed data must reproduce its stored metrics.
uv run python -m ml.anomaly verify
