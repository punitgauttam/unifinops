# Claude Code prompts

Start every session with:

> Read CLAUDE.md, BRIEF.md, and PLAN.md. We are on block N of PLAN.md. Plan briefly, implement,
> run the relevant checks, and finish with: files modified, tests run, results, limitations, next
> action. Do not commit.

## Block 0 — Bootstrap (copy as is)

> Set up the repo per PLAN.md block 0. Replace pyproject.toml, .github/workflows, config/, README.md,
> AGENTS.md with the provided files. Generate uv.lock. Make sure `make` has these targets, adding
> any that are missing: install, lint, typecheck, test, test-integration, eval, drift, reproduce,
> security, check, up, down. `test-integration` and `eval` must treat "no tests collected" (pytest
> exit code 5) as a reported skip, not a pass claim. Create empty typed packages: backend, agents,
> workflows, rag, ml, frontend, tests. Bring up Postgres and confirm `make check` runs. Align the
> DATABASE_URL variable name between .env.example and ci.yml (`postgresql+psycopg://...`).

## Block 1 — Synthetic data and schema

> Implement SQLAlchemy models and an Alembic migration for vendors, funds, budgets, requisitions,
> purchase orders, PO lines, GRNs, invoices, invoice lines, approvals, and an append-only
> audit_events table. Build a seeded generator in ml/generate_data.py for a fictional campus with
> UC-style fund categories (state, UC general, tuition, contracts and grants, gifts, auxiliary).
> Generate about 15 labelled scenarios: clean, duplicate, amount mismatch, missing GRN, tax error,
> insufficient budget, restricted fund, threshold breach, split purchase, inactive vendor, and
> prompt-injection text inside an invoice. Every record has synthetic=true and every PDF carries a
> visible SYNTHETIC marker. Write a dataset manifest with SHA-256 hashes and make `make reproduce`
> compare two runs.

## Block 2 — Finance services

> Write tests first, then implement deterministic services using Decimal: invoice validation,
> duplicate detection, three-way match, budget and fund-restriction check, bid-threshold check,
> split-purchase check, reading config/policy_thresholds.yaml. One test per labelled scenario.

## Block 3 — Agent runtime core

> Implement agents/base.py: a hand-written tool-calling loop behind a LiteLLM adapter, a tool
> registry with per-agent allowlists enforced in code, iteration and tool-call budgets, Pydantic
> output validation with bounded retry, audit logging for every tool call, and a mocked-LLM test
> harness. No agent framework. Prove with tests that an unregistered tool is rejected and the
> budget stops the loop. No tool may approve, pay, or edit bank details.

## Block 4 — WF1 agents and orchestrator

> Implement the Intake, Reconciliation, Policy, and Briefing agents (prompt.md, schema.py,
> agent.py, tests each). Policy uses hybrid retrieval (pgvector plus full-text) over ingested UC
> documents with source, page, and retrieval date; citations must map to real chunks. Implement the
> hand-written orchestrator state machine, approval API with role checks, and make WF1 run end to
> end on the labelled scenarios.

## Block 5 — Injection and eval harness

> Build the prompt-injection fixtures (in invoice text and in policy chunks) and the scenario
> accuracy runner. Write reports/eval.json, reports/eval.md, and reports/eval_baseline.json.
> `make eval` must fail on regression. Assert zero self-approvals and zero unregistered tool calls.

## Block 6 — Budget agent and WF3

> Implement the deterministic variance and burn-rate job, the Budget agent, and WF3 producing a
> ranked at-risk list and an owner brief. Reuse existing tools, orchestrator, audit, and Briefing.

## Block 7 — Risk agent, anomaly model, MLOps

> Train IsolationForest and a simple rule baseline on seeded data with a held-out split. Log runs
> to MLflow (local file store), save a versioned model artifact with data hash and git commit,
> generate reports/model_card.md, write a drift script (PSI or KS) with a shifted synthetic batch,
> and implement the Risk agent. Store model version and feature snapshot in audit events.

## Block 8 — WF2

> Implement requisition intake and WF2 by reusing Budget, Policy, and Briefing agents, with
> split-purchase detection and a missing-documents checklist. Add scenario tests.

## Block 9 — Dashboard

> Minimal Streamlit app: work queue, status, evidence, audit trail, fund-risk briefs, and a
> role-gated approve or reject action calling the API. Label all data SYNTHETIC in the UI.

## Block 10 — Quality gates and freeze

> Make CI green end to end, run `make security`, verify a fresh clone works with Docker Compose,
> check README quick start, and record the dependency and test summary. No new features.

## Review prompt (use in Claude Code or Codex)

> Review the diff against CLAUDE.md safety rules. List violations, missing tests, and unverified
> claims. Do not modify files.
