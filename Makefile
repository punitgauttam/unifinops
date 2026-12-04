# Works with GNU Make on Linux (CI) and on Windows via Git Bash.
ifeq ($(OS),Windows_NT)
SHELL := C:/PROGRA~1/Git/bin/bash.exe
else
SHELL := bash
endif
.SHELLFLAGS := -eu -o pipefail -c

DATABASE_URL ?= postgresql+psycopg://unifinops:unifinops_dev@127.0.0.1:5432/unifinops
export DATABASE_URL

.PHONY: install lint format typecheck test test-integration eval eval-baseline drift train reproduce security check up stack down api ui demo wf3 data db-migrate db-seed db knowledge ingest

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
stack:
	docker compose up -d --build postgres api

down:
	docker compose down

api:
	uv run uvicorn backend.main:app --reload

ui:
	uv run streamlit run frontend/streamlit_app.py

# Screenshots + 90-120 s WebM of the dashboard (needs `make up`; drives the installed Chrome via
# Playwright; reseeds the SYNTHETIC dataset). Output: reports/demo_assets/. Local only, not in CI.
demo:
	uv run python scripts/capture_demo.py
