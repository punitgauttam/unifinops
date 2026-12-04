#!/usr/bin/env bash
set -euo pipefail

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

uv run python -m ml.generate_data --seed 42 --rows 500 --output "$TMP_DIR/first.csv"
uv run python -m ml.generate_data --seed 42 --rows 500 --output "$TMP_DIR/second.csv"

FIRST_HASH="$(sha256sum "$TMP_DIR/first.csv" | cut -d ' ' -f 1)"
SECOND_HASH="$(sha256sum "$TMP_DIR/second.csv" | cut -d ' ' -f 1)"

if [[ "$FIRST_HASH" != "$SECOND_HASH" ]]; then
  echo "Reproducibility check failed: generated data hashes differ." >&2
  exit 1
fi

echo "Reproducibility check passed: $FIRST_HASH"
