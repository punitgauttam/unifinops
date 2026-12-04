#!/usr/bin/env sh
# Container start: apply migrations, optionally (re)load the SYNTHETIC dataset and policy chunks,
# then serve the API. SEED_ON_START=true resets operational tables (audit events are kept).
set -eu

uv run --no-sync alembic upgrade head
if [ "${SEED_ON_START:-false}" = "true" ]; then
  uv run --no-sync python -m backend.db.seed
  uv run --no-sync python -m rag.ingest
fi
exec uv run --no-sync uvicorn backend.main:app --host 0.0.0.0 --port 8000
