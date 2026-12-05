# Works with GNU Make on Linux (CI) and on Windows via Git Bash.
ifeq ($(OS),Windows_NT)
SHELL := C:/PROGRA~1/Git/bin/bash.exe
else
SHELL := bash
endif
.SHELLFLAGS := -eu -o pipefail -c

DATABASE_URL ?= postgresql+psycopg://unifinops:unifinops_dev@127.0.0.1:5432/unifinops
export DATABASE_URL

.PHONY: stack-replicas install lint format typecheck test test-integration eval eval-baseline drift train reproduce security check up stack stack-queued observability down api worker ui demo wf3 data db-migrate db-seed db knowledge ingest perf-smoke perf-local perf-ops replica-check ui-perf llm-benchmark

install:
	uv sync --all-groups

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff check . --fix
	uv run ruff format .

typecheck:
	uv run mypy backend agents workflows rag ml frontend

test:
	uv run pytest -q -m "not integration and not live_llm and not eval" --cov --cov-report=term-missing --cov-report=xml

# pytest exit code 5 means "no tests collected"; report it as a visible SKIP, never as a pass.
test-integration:
	@code=0; uv run pytest -q -m integration tests/integration || code=$$?; \
	if [ $$code -eq 5 ]; then echo "SKIP: no integration tests collected (pytest exit 5)"; exit 0; fi; \
	exit $$code

eval:
	uv run pytest -q -m eval tests/eval
	uv run python -m workflows.eval_runner

# Deliberate step: rewrite reports/eval_baseline.json and commit it on its own for review.
eval-baseline:
	uv run python -m workflows.eval_runner --write-baseline

drift:
	uv run python -m ml.drift

# Train a model version. Versions are immutable: the default (serving) version refuses to retrain;
# use VERSION=iforest-v2 for a candidate, written to ml/models/<VERSION>/ only (reports/ untouched).
VERSION ?= iforest-v1
train:
	uv run python -m ml.anomaly train --version $(VERSION)

# Scheduled WF3 fund scan against the database (cron entry point; advisory output only).
wf3:
	uv run python -m workflows.wf3_funds

reproduce:
	bash scripts/reproduce.sh

data:
	uv run python -m ml.generate_data --seed 42 --out data/synthetic

db-migrate:
	uv run alembic upgrade head

db-seed:
	uv run python -m backend.db.seed

ingest:
	uv run python -m rag.ingest

knowledge:
	uv run python scripts/fetch_knowledge.py

db: db-migrate db-seed ingest

security:
	uv run bandit -q -r backend agents workflows rag ml -x '*/tests/*'
	uv run pip-audit

check: lint typecheck test

up:
	docker compose up -d postgres

# Full stack in containers: PostgreSQL + API (seeded with SYNTHETIC data). The UI runs locally.
# COMPOSE_BAKE=false: the classic builder; the bake builder asks for an fs.read entitlement on some Docker Desktop setups.
stack:
	COMPOSE_BAKE=false docker compose up -d --build postgres api

# Scale profile: API in queued mode (202 + job), durable PostgreSQL queue, one workflow worker.
stack-queued:
	WORKFLOW_EXECUTION_MODE=queued DOCUMENT_STORE=postgres COMPOSE_BAKE=false docker compose --profile queue up -d --build postgres api worker

# Multi-replica check: two API replicas behind nginx (127.0.0.1:8090), queued mode, two workers.
# A short job lease (20 s) so `make replica-check` sees a crashed worker's jobs recovered quickly.
JOB_LEASE_S ?= 20
stack-replicas:
	WORKFLOW_EXECUTION_MODE=queued DOCUMENT_STORE=postgres JOB_LEASE_S=$(JOB_LEASE_S) COMPOSE_BAKE=false docker compose --profile queue --profile replicas up -d --build --scale worker=2 postgres api api-replica worker lb

# Local Prometheus (127.0.0.1:9091) and Grafana (127.0.0.1:3001); internal metrics only.
observability:
	docker compose --profile observability up -d prometheus grafana

down:
	docker compose down

api:
	uv run uvicorn backend.main:app --reload

# Workflow worker for WORKFLOW_EXECUTION_MODE=queued (claims jobs from PostgreSQL).
worker:
	uv run python -m workflows.worker

# k6 smoke (5 VUs, 30 s, SYNTHETIC identities) against an isolated local or CI test API only.
# Runs grafana/k6 in Docker; fails on errors, failed checks or crossed smoke thresholds.
K6_NETWORK ?= unifinops_starter_pack_default
PERF_BASE_URL ?= http://unifinops-api:8000
PERF_CONTAINERS ?= unifinops-api unifinops-postgres
PERF_PG ?= unifinops-postgres
perf-smoke:
	uv run python scripts/perf_steps.py --script smoke.js --label smoke --steps 5 --duration 30s --network $(K6_NETWORK) --base-url $(PERF_BASE_URL) --containers $(PERF_CONTAINERS) --pg "$(PERF_PG)" --strict

# Opt-in stepped local load (read mix, then workflow submissions). Laptop-safe steps only; it
# stops increasing load when errors or p95 cross the safety limits. Never point it at a shared
# or public endpoint. Results: reports/performance/loadtest_results/$(PERF_LABEL)/.
PERF_LABEL ?= local
perf-local:
	uv run python scripts/perf_steps.py --script read_mix.js --label $(PERF_LABEL) --steps 1,5,10,25,50,100,250 --network $(K6_NETWORK) --base-url $(PERF_BASE_URL) --containers $(PERF_CONTAINERS) --pg "$(PERF_PG)"
	uv run python scripts/perf_steps.py --script workflow_submit.js --label $(PERF_LABEL) --tag mix --steps 1,5,10,25,50 --network $(K6_NETWORK) --base-url $(PERF_BASE_URL) --containers $(PERF_CONTAINERS) --pg "$(PERF_PG)"

ui:
	uv run streamlit run frontend/streamlit_app.py

# Screenshots + 90-120 s WebM of the dashboard (needs `make up`; drives the installed Chrome via
# Playwright; reseeds the SYNTHETIC dataset). Output: reports/demo_assets/. Local only, not in CI.
demo:
	uv run python scripts/capture_demo.py

# Approvals, knowledge and summary reads with real decisions, through the replicas' balancer
# (needs `make stack-replicas`). Opt-in; SYNTHETIC data, mocked LLM.
perf-ops:
	uv run python scripts/perf_steps.py --script ops_mix.js --label $(PERF_LABEL) --tag ops_mix --steps 5,25,50,100,250 --network $(K6_NETWORK) --base-url http://unifinops-lb:8080 --containers unifinops-api unifinops-api-replica unifinops-postgres unifinops-lb --pg "$(PERF_PG)"

# Multi-replica checks: shared state, duplicates, worker crash, graceful stop, replica loss
# (needs `make stack-replicas`; kills and restarts this project's own containers only).
replica-check:
	uv run python scripts/replica_check.py

# Dashboard page times and API calls per page (needs a running API; installed Chrome).
ui-perf:
	uv run --group demo python scripts/ui_perf.py

# Opt-in real-provider LLM benchmark; needs LLM_BENCH_MODEL (hosted models also --confirm-paid).
llm-benchmark:
	uv run python scripts/llm_benchmark.py
