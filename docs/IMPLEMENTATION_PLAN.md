# Implementation Plan and Sprint Cut Lines

## Goal

Complete a demonstrable, reliable MVP before expanding the feature set. The critical path is one invoice-to-human-approval flow.

## Sprint target

The original time box is **1 December 2026, 5:41 PM IST through 3 December 2026, approximately 2:00 AM IST**. Treat this as a target window, not a reason to compromise finance correctness or skip tests. Adjust the plan if the actual start time has changed.

## Build sequence

### Phase 0 — Repository foundation

- Create Git repository and scaffold.
- Install locked dependencies with uv.
- Start PostgreSQL through Docker Compose.
- Confirm FastAPI `/health` endpoint.
- Get baseline CI green.

**Exit gate:** local API starts, database container is healthy, unit CI passes.

### Phase 1 — Operational data

- Define core SQLAlchemy models and initial migration/schema.
- Generate deterministic synthetic vendors, departments, budgets, POs, GRNs, invoices, and transactions.
- Add a seed command and data manifest.

**Exit gate:** repeat generation with the same seed and obtain the same data hash; database contains coherent linked records.

### Phase 2 — Invoice processing

- Upload PDF and store hash.
- Extract text; add OCR fallback if needed.
- Parse invoice fields into Pydantic schema.
- Validate amounts, dates, currency, and required fields.

**Exit gate:** one normal and one malformed synthetic invoice produce correct structured results.

### Phase 3 — Deterministic finance services

- Retrieve vendor, PO, GRN, budget, and fund information.
- Implement duplicate detection and three-way matching.
- Implement budget/commitment calculation with Decimal.
- Implement configurable policy checks and typed outcomes.

**Exit gate:** normal, duplicate, mismatch, budget-exceeded, and missing-evidence tests pass.

### Phase 4 — RAG and agent harness

- Ingest a small, curated policy corpus with provenance.
- Implement hybrid retrieval and citation output.
- Implement custom provider adapter, tool registry, bounded tool loop, and fake-model tests.
- Orchestrate the workflow with LangGraph and a human approval pause.

**Exit gate:** mocked agent completes the happy path and safely escalates negative cases; no payment/approval tool is available to the LLM.

### Phase 5 — ML and MLOps

- Generate labelled anomaly examples.
- Establish a simple rules baseline.
- Train a small scikit-learn model on a held-out split.
- Log parameters, data hash, metrics, and artifact in MLflow.

**Exit gate:** evaluation report exists and ML output is clearly marked as a review signal.

### Phase 6 — Dashboard and presentation

- Show invoice status, extracted fields, matching evidence, policy citations, budget status, risk signal, and approval action.
- Prepare one successful and several exception scenarios.
- Run full CI and integration checks.
- Record limitations and demo script.

**Exit gate:** the complete demo runs from invoice upload through human decision and audit history.

## Priority rules

**P0:** operational DB, invoice parsing, deterministic checks, one tool-using agent, human checkpoint, audit trail, minimum RAG, tests, Docker, CI.  
**P1:** anomaly model, MLflow, dashboard polish, deeper RAG evaluation, security scanning.  
**P2:** forecasting, separate specialist agents, reranking, advanced observability, GHCR release, deployment to a remote environment.

If behind schedule, cut P2 first, then reduce P1 depth. Do not cut human approval, deterministic finance checks, audit events, or tests for critical rules.

## Post-build learning plan

Reserve a focused understanding session before the presentation. Study in this order:

1. Repository and data flow.
2. Database schema and financial calculations.
3. Invoice extraction and validation.
4. Custom agent loop and tool calling.
5. Harness permissions, limits, state, and errors.
6. LangGraph nodes, edges, checkpointing, and human pause.
7. RAG ingestion/retrieval/citations.
8. ML features, training, baselines, metrics, and MLflow.
9. CI/CD workflows and reproducibility.
10. Security decisions, failure cases, limitations, and demo.
