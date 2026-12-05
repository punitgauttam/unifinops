#!/usr/bin/env sh
# Container start: apply migrations, optionally (re)load the SYNTHETIC dataset and policy chunks,
# then serve the API. SEED_ON_START=true resets operational tables (audit events are kept).
#
# API_WORKERS: Uvicorn processes in this container (default 2). Each process has its own DB pool
# of DB_POOL_SIZE + DB_MAX_OVERFLOW connections; size workers so that
#   replicas x API_WORKERS x (DB_POOL_SIZE + DB_MAX_OVERFLOW) + worker connections + reserve
# stays below PostgreSQL max_connections (see docs/PERFORMANCE_AND_SCALING.md).
set -eu

uv run --no-sync alembic upgrade head
if [ "${SEED_ON_START:-false}" = "true" ]; then
  uv run --no-sync python -m backend.db.seed
  uv run --no-sync python -m rag.ingest
fi

WORKERS="${API_WORKERS:-2}"
if [ "$WORKERS" -gt 1 ]; then
  # prometheus_client multi-process mode: /metrics aggregates every Uvicorn worker process. The
  # folder is mounted as tmpfs (compose) / emptyDir medium Memory (Kubernetes) so metric files
  # never touch the container's disk layer.
  PROMETHEUS_MULTIPROC_DIR="${PROMETHEUS_MULTIPROC_DIR:-/tmp/prometheus-multiproc}"
  mkdir -p "$PROMETHEUS_MULTIPROC_DIR"
  find "$PROMETHEUS_MULTIPROC_DIR" -mindepth 1 -delete
  export PROMETHEUS_MULTIPROC_DIR
fi
exec uv run --no-sync uvicorn backend.main:app --host 0.0.0.0 --port 8000 \
  --workers "$WORKERS" \
  --timeout-graceful-shutdown "${API_GRACEFUL_SHUTDOWN_S:-30}" \
  --timeout-keep-alive "${API_KEEPALIVE_S:-5}"
