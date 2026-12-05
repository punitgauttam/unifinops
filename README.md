# UniFinOps

**Multi-agent university finance operations and decision support**

UniFinOps is an academic engineering prototype. Six custom-built, tool-using LLM agents and a
deterministic orchestrator automate three connected finance workflows, and always stop at a human
decision.

> **Reference institution:** University of California (public information only). UniFinOps is
> independent: not built for, endorsed by, or connected to UC, and it uses no UC private records.
> All invoices, POs, receipts, budgets, vendors, and approvals are **synthetic** and labelled so.

## Workflows

| # | Workflow | Priority |
|---|---|---|
| WF1 | **Invoice-to-approval:** extract, validate, three-way match, budget and policy checks, risk signal, approval packet | P0 |
| WF2 | **Purchase requisition check:** budget, vendor, bid-threshold, and split-purchase checks before a PO | P1 |
| WF3 | **Fund and budget monitoring:** burn rate and overspend risk, variance narrative, owner brief | P1 |

## Agents (hand-written, no agent framework)

Intake/Extraction, Reconciliation, Policy/Compliance, Budget Analyst, Risk Review, Approval
Briefing. Each has its own prompt, typed output schema, backend-enforced tool allowlist, and
iteration budget. A deterministic state machine orchestrates them; no agent can approve or pay.

## Core principle

**The LLM explains and assists; deterministic code decides.** Arithmetic, matching, budgets, and
eligibility run in tested services using `Decimal`. Policy RAG provides cited explanations, not
verdicts. Anomaly scores are review signals, not fraud findings.

## Stack

FastAPI, Pydantic, SQLAlchemy, Alembic, PostgreSQL with pgvector (hybrid retrieval with full-text
search), LiteLLM provider adapter, PyMuPDF, scikit-learn, MLflow (local), Streamlit, Docker Compose,
uv, pytest, Ruff, Mypy, Bandit, pip-audit, GitHub Actions.

## MLOps

MLflow experiment tracking, seeded reproducible data with manifest hashes, versioned model and
model card, model version and feature snapshot in audit events, drift check, and agent evals that
gate CI. See `BRIEF.md` section 10b.

## CI/CD

GitHub Actions run on every push and pull request: lint and format, strict typing, unit tests with
coverage, integration tests against PostgreSQL with pgvector, mocked-LLM agent evals with a
regression gate, drift check, reproducibility check, security scan, a Docker build, and a small
k6 performance smoke test (mocked LLM, queued mode). Pushing a
version tag `vX.Y.Z` re-verifies and publishes an image to GHCR with least-privilege permissions.
See `docs/CI_CD_AND_TESTING.md`.

## Quick start

Prerequisites: Git, Python 3.12, [uv](https://docs.astral.sh/uv/), Docker with Compose.

```bash
cp .env.example .env                      # no real credentials
uv sync --all-groups                      # installs from the committed uv.lock
make up                                   # PostgreSQL + pgvector (Docker)
make db                                   # migrate, load SYNTHETIC data, ingest policy chunks
make api                                  # API on http://127.0.0.1:8000 (mocked LLM)
make ui                                   # Streamlit dashboard, second terminal
```

Or run PostgreSQL and the API in containers (`make stack`; the API container migrates and seeds
the SYNTHETIC dataset on start) and then `make ui` locally. In the dashboard, pick a SYNTHETIC
demo user in the sidebar: an `ap_officer` can upload a scenario invoice (WF1), a `dept_admin` can
check a requisition (WF2), and a `fund_owner` can run the fund scan (WF3); decisions are made by
the role the request names, and the API enforces that regardless of the UI.

Verified on 2026-12-05 from a fresh clone (Windows 11 + Git Bash, Docker Desktop) and in CI
(Ubuntu). To regenerate the poster screenshots and demo video: `make up`, then `make demo`
(drives the installed Chrome through Playwright; needs `uv run playwright install ffmpeg` once for
video; no browser download).

API docs at `http://127.0.0.1:8000/docs`. Development uses a mocked LLM; set a provider key in
`.env` only for the opt-in live evaluation.

## Commands

| Command | Purpose |
|---|---|
| `make check` | Lint, types, unit tests (local CI equivalent) |
| `make test-integration` | Tests against local PostgreSQL |
| `make eval` | Scenario and prompt-injection evals, compared to stored baseline |
| `make drift` | Drift check on a shifted synthetic batch |
| `make reproduce` | Generate the dataset twice and compare hashes |
| `make security` | Bandit and pip-audit |
| `make up` / `make down` | Start or stop local services |
| `make db` | Migrate, seed the SYNTHETIC dataset, ingest policy chunks |
| `make api` / `make ui` | Run the API / the Streamlit dashboard locally |
| `make stack` | PostgreSQL + seeded API in containers |
| `make wf3` | Scheduled fund scan (WF3) against the database |
| `make train VERSION=...` | Train a candidate anomaly model version (the serving `iforest-v1` is immutable; candidates never overwrite `reports/`) |
| `make knowledge` | Re-fetch the official UC sources (raw files git-ignored), record hashes, select fixture chunks |
| `make data` | Regenerate the SYNTHETIC dataset (seed 42; must reproduce the committed hash) |
| `make stack-queued` | Stack in queued mode: API returns 202 + `/jobs/{id}`, a worker runs workflows |
| `make worker` | Run a workflow worker locally (queued mode) |
| `make observability` | Prometheus and Grafana dashboard on 127.0.0.1 |
| `make perf-smoke` | k6 smoke test against the local stack (5 VUs, mocked LLM) |
| `make perf-local` | Opt-in stepped load test on this machine (see `docs/PERFORMANCE_AND_SCALING.md`) |
| `make demo` | Automated screenshots and a 90-120 s WebM of the dashboard into `reports/demo_assets/` |

## Data policy

Public UC reports, budgets, and procurement policy are the **knowledge layer** for RAG. Invoice,
PO, GRN, vendor, fund, and approval data are **synthetic**, seeded, and calibrated to public
campus-level figures. Policy thresholds live in `config/policy_thresholds.yaml` as illustrative
values and are not UC policy unless verified.

## Documents

- `BRIEF.md`: scope, workflows, agents, requirements, data strategy, MLOps, acceptance criteria
- `CLAUDE.md`: canonical instructions for Claude Code
- `AGENTS.md`: short pointer and Codex role
- `PLAN.md`: 20-hour build schedule and 10-hour poster/presentation plan
- `docs/CI_CD_AND_TESTING.md`: pipeline and testing strategy
- `docs/PERFORMANCE_AND_SCALING.md`, `docs/SCALING_RUNBOOK.md`: measurements, queued execution,
  connection budget, scale-out design (5k-10k user profiles are NOT VERIFIED)
- `reports/performance/`: baseline and optimization results (SYNTHETIC data, mocked LLM)
- `docs/CLAUDE_CODE_PROMPTS.md`: ready-to-paste prompts per build block

## Disclaimer

Educational prototype, not production accounting, tax, procurement, legal, audit, or payment
software. Must not be connected to real payment rails or real financial decisions.
