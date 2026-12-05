# PROGRESS

Running log of build blocks (PLAN.md). Resume from the last entry if context is lost.

## Block 0 - Bootstrap

**Environment (verified 2026-12-05):** git 2.55.0, gh 2.100.0 (logged in as punitgauttam), uv 0.13.12,
Python 3.12.16 via uv (system Python is 3.11.9; uv picks 3.12 from `requires-python`), Docker 29.9.2
(engine running), GNU Make 4.4.1, Git Bash at `C:/PROGRA~1/Git/bin/bash.exe` (WSL bash also on PATH,
not used).

**Done**
- Removed old workflows `integration-tests.yml`, `reproducibility.yml`, `security.yml`; kept `ci.yml`,
  `release.yml`. `agent.md` and `PACK_CONTENTS.md` did not exist.
- Removed Redis from `docker-compose.yml`, `.env.example`, Makefile, the integration test, and docs
  (FIRST_STEPS, TESTING_STRATEGY, IMPLEMENTATION_PLAN).
- `.gitignore`: added `data/raw/`, `data/knowledge/raw/`, `.claude/settings.local.json`.
  `.gitattributes`: `* text=auto eol=lf`.
- Makefile rewritten: Git Bash `SHELL` on Windows, `bash` on Linux; targets install, lint, format,
  typecheck, test, test-integration, eval, drift, reproduce, security, check, up, down, api, ui.
  `test-integration` and `eval` print a SKIP line on pytest exit 5. `drift` prints SKIP while
  `ml/drift.py` does not exist. `DATABASE_URL` uses `postgresql+psycopg://`, same as ci.yml and
  .env.example.
- CI `quality` job now calls `make lint/typecheck/test` so local and CI stay in sync.
- `uv.lock` generated. Added uv `constraint-dependencies` opentelemetry-api/sdk `<1.46`: fastapi 0.165.1
  calls the pre-1.46 `get_logger` signature and crashed every request in tests (root cause, not a
  test change). No new dependency added.
- Dockerfile: uv pin 0.10.0 -> 0.13.12 to match the lock file format. Image builds locally.
- `py.typed` markers in backend, agents, workflows, rag, ml. Removed the emoji page icon from the
  Streamlit stub; added a SYNTHETIC banner.
- `ml/generate_data.py`: `# nosec B311` on the seeded `random.Random(seed)` only. Bandit flagged it
  as a non-crypto PRNG; a seeded PRNG is required for reproducible synthetic data.

**Local results (PowerShell -> make -> Git Bash)**
- `make check`: ruff pass, format pass (30 files), mypy pass, pytest 3 passed / 1 deselected,
  coverage 67.95% (gate 60%).
- `make test-integration`: 1 passed (Postgres reachable via docker compose).
- `make eval`: SKIP, no eval tests collected (harness not built yet).
- `make drift`: SKIP, not implemented yet.
- `make reproduce`: pass, identical hash.
- `make security`: bandit 0 issues, pip-audit no known vulnerabilities.
- `docker build`: pass.

**Limitations / notes**
- `docs/ARCHITECTURE.md`, `docs/AGENT_DESIGN.md`, `docs/IMPLEMENTATION_PLAN.md` still describe a
  LangGraph design. They will be rewritten in block 4 to match CLAUDE.md (hand-written state machine).
- eval and drift are placeholders that report SKIP; they are not passing checks yet.

**CI:** run 47414574479 (https://github.com/punitgauttam/unifinops/actions/runs/47414574479) - success.
Jobs green: quality, integration, agent-evals, reproducibility, security, docker. The agent-evals job
logged `SKIP` for both eval and drift (verified in the log), so it is not yet a real gate.
Annotation: actions/checkout@v4 and setup-uv@v5 target deprecated Node 20 (warning only).

**Next:** block 1 - SQLAlchemy models + Alembic migration, seeded generator with ~15 labelled
scenarios and SYNTHETIC PDFs, dataset manifest, `make reproduce` over the full dataset.

## Block 1 - Synthetic data and schema

**Done**
- `backend/db/models.py`: users, vendors, funds, budgets, ledger_entries, requisitions,
  purchase_orders, po_lines, grns, grn_lines, invoices, invoice_lines, workflow_runs, approvals,
  audit_events. Money is `Numeric(14,2)` / `Decimal`. Every operational table has `synthetic`.
  (grn_lines, ledger_entries, users, workflow_runs added beyond the prompt list: needed for
  three-way quantity match, WF3 actuals, role checks and the orchestrator.)
- Alembic (`backend/db/migrations`, revision 0001). `audit_events` is append-only: a statement
  trigger rejects UPDATE, DELETE and TRUNCATE.
- `ml/generate_data.py` (seed 42): fictional campus, 30 vendors, 12 funds in UC-style categories,
  160 paid history invoices on closed POs (posted to the ledger), balancing journal entries so each
  fund hits its planned actual spend exactly, one open commitment PO per fund.
- 22 labelled scenarios in `data/synthetic/scenarios.json`:
  WF1 (15 invoice PDFs): clean, clean_high_value, duplicate, amount_mismatch, missing_grn,
  missing_po, tax_error, insufficient_budget, restricted_fund, threshold_breach, inactive_vendor,
  injection_clean, injection_duplicate, missing_field, injection_line_item.
  WF2 (6 requisitions): clean, bid_required, split_purchase, unapproved_vendor,
  insufficient_budget, federal_cost_analysis. WF3 (1): ranked at-risk funds F05, F03, F10, F07.
  Expected outcomes follow from hand-designed facts (BUDGET_PLAN and scenario specs); I checked
  the ranking and budget gaps with an independent calculation over the generated files.
- `ml/invoice_pdf.py`: text PDFs with a red SYNTHETIC banner and footer, byte-identical output.
- `data/synthetic/` is committed (637 KB) with `manifest.json` (per-file SHA-256 and a combined
  hash). `make reproduce` generates twice and compares both runs and the committed manifest.
- `backend/db/seed.py` loads the dataset in one transaction; refuses records without
  synthetic=true. New make targets: data, db-migrate, db-seed, db.
- Added `invoice.tax_rate_pct: 8.00` to the project-internal (non-UC) section of the config.

**Fixes found on the way**
- `localhost` connections take ~130 s on this machine (IPv6 first); `127.0.0.1` takes 0.04 s.
  DATABASE_URL default is now `127.0.0.1` in Makefile, settings, .env.example and ci.yml.
- Seeder FK ordering: plain FKs without relationships are not ordered by the ORM; added flushes.
- mypy: `untyped_calls_exclude = ["pymupdf"]` (library functions are unannotated); strict stays on.
- Coverage omits `backend/db/migrations/*` (exercised by the integration tests, not unit tests).

**Local results**
- `make check`: ruff pass, format pass (43 files), mypy pass (17 files), 12 unit passed,
  coverage 86.62%.
- `make test-integration`: 8 passed (migration vs model check, seed counts and synthetic flag,
  repeatable seed, audit insert, audit UPDATE/DELETE/TRUNCATE rejected).
- `make reproduce`: PASS, dataset_sha256 cc6c4aa0...fde3b in both runs and committed.
- `make security`: bandit clean, pip-audit no known vulnerabilities.
- `make eval`, `make drift`: still SKIP.

**CI (block 1):** run 47419440500 (https://github.com/punitgauttam/unifinops/actions/runs/47419440500) -
success. Logs: unit 12 passed, integration 8 passed, reproducibility PASS (Linux hash equals the
hash committed from Windows), eval and drift SKIP.
Note: `users.json` contains `synthetic-demo-token-*` values for the simulated users. These are
deliberately public demo credentials for the local synthetic prototype, not secrets.

## Block 2 - Finance services

**Done (tests written first, then implementation)**
- `backend/domain/`: frozen Pydantic records (vendor, fund, PO, GRN, invoice data, budget position,
  requisition) and `Finding` with severity. Outcome rule fails closed: any blocking finding ->
  `blocked`; any needs-information finding -> `needs_more_information`; unknown codes count as
  needs-information; only `high_value` is informational.
- `backend/services/`: policy_config (typed view of the YAML plus its SHA-256 for audit),
  validation (required fields, currency, line/subtotal/total arithmetic, tax at configured rate),
  duplicates (vendor plus normalized number), matching (three-way, price tolerance, quantity vs
  ordered and received, unmatched lines, vendor mismatch), budget (available = budget - actual -
  commitments, releasing the invoice's own open PO), fund restriction, thresholds (bid, federal
  cost analysis, simplified acquisition for federal, high value), split purchase (same vendor,
  30-day inclusive window), vendor status, and `checks.evaluate_invoice/evaluate_requisition`.
- `backend/repository/`: `FinanceRepository` protocol, `JsonRepository` (committed dataset; used by
  unit tests and evals), `SqlRepository` (PostgreSQL, runtime source of truth).
- Config: added project-internal `bidding.min_competitive_quotes: 3`.
- Corrected one of my own test expectations before implementation (release capped at recorded
  commitments gives 400, not 370). Bandit B101 found `assert` used for narrowing in validation;
  rewritten without asserts.

**Local results**
- `make check`: ruff pass, format pass (73 files), mypy pass (35 files), 91 unit passed (includes
  one test per labelled scenario: 15 WF1 + 6 WF2, exact outcome and exact flags), coverage 87.59%.
- `make test-integration`: 30 passed (adds SQL vs JSON parity for all 12 budget positions and all
  21 WF1/WF2 scenario results).
- `make reproduce`: PASS. `make security`: bandit clean, pip-audit no known vulnerabilities.
- `make eval`, `make drift`: SKIP.

**CI (block 2):** run 47420788301 (https://github.com/punitgauttam/unifinops/actions/runs/47420788301) -
success. Logs: unit 91 passed, integration 30 passed, reproducibility PASS, eval and drift SKIP.

## Block 3 - Agent runtime core

**Done**
- `agents/base.py`: hand-written bounded loop. `AgentSpec` declares prompt file, Pydantic output
  model, tool allowlist, iteration budget, tool-call budget, output-retry bound. The loop rejects
  any call that is not both registered and allowlisted (audited as `tool_call_rejected`, reported
  to the model as an error, counted against the budget), validates arguments with the tool's
  Pydantic model, catches tool exceptions, stops on either budget, and retries invalid output at
  most twice. Task data and tool results are wrapped in `<untrusted_data>` (closing tag escaped).
- `agents/tools.py`: `ToolRegistry` refuses to register any name matching approve/pay/transfer/
  wire/bank/release/disburse/refund/change_vendor/update_vendor/edit_vendor.
- `agents/llm.py`: `LLMClient` protocol, `LiteLLMClient` (env-configured adapter, transport only,
  never called in CI), `ScriptedLLM` (deterministic mock: replay or policy function).
- `backend/audit.py`: `AuditRecord`, in-memory and SQL sinks. Every agent event carries model
  version, prompt SHA-256 and config SHA-256. `backend/logging_setup.py`: JSON logs with correlation
  ID.
- Renamed `tests/unit/agents` to `tests/unit/agent_core` (it shadowed the `agents` package).

**Local results**
- `make check`: ruff/format/mypy (40 files) pass, 115 unit passed, coverage 88.05%. New runtime
  tests (24) prove: unregistered tool rejected and not executed; registered-but-not-allowlisted
  tool rejected; only allowlisted schemas are offered; tool-call budget stops at 3; rejected calls
  count against budget; iteration budget stops at 2; invalid output retried then bounded at 3 LLM
  calls; invalid args not executed; tool errors reported; 7 dangerous tool names refused.
- `make test-integration`: 31 passed (adds SQL audit sink write).
- `make reproduce`: PASS. `make security`: clean.
- `make eval`, `make drift`: SKIP.

**CI (block 3):** run 47422300165 (https://github.com/punitgauttam/unifinops/actions/runs/47422300165) -
success. Logs: unit 115 passed, integration 31 passed, reproducibility PASS, eval and drift SKIP.

## Block 4 - WF1 agents, knowledge layer, orchestrator, approval API

**Knowledge layer**
- `scripts/fetch_knowledge.py` (`make knowledge`) downloaded all 4 sources on 2026-12-05:
  BFB-BUS-43 PDF (49 pages, 215 chunks) from https://policy.ucop.edu/doc/3220485/BFB-BUS-43 (link
  found on the UCOP procurement news page), the UCOP news page on BUS-43 (9), the UCOP procurement
  home page (9), and the UC Annual Financial Report 2024-25 (first 40 of 132 pages, 159 chunks).
  Raw files and the full 392-chunk corpus are git-ignored under `data/knowledge/raw/`.
  Committed: `data/knowledge/manifest.json` (URL, title, retrieval date, SHA-256, counts) and 42
  real fixture chunks selected by regex (thresholds, sole source, competition, split, restricted).
  No download failed, so no hand-written excerpts were needed.
- Threshold evidence seen in that text (not a verification): BUS-43 states a $100,000 competitive-bid
  threshold; the news page states the simplified acquisition threshold rises to $350,000. The
  $10,000 federal cost-analysis value was not found verbatim. `verified_on` stays null.
- RAG: `Embedder` interface; default `HashingEmbedder` (scikit-learn HashingVectorizer, 512 dims,
  L2-normalized; no download or key); `LiteLLMEmbedder` only when `EMBEDDING_MODEL` is set.
  Migration 0002 adds `policy_chunks` (pgvector(512) with HNSW cosine index, generated tsvector with
  GIN index). `SqlRetriever` fuses pgvector similarity and `websearch_to_tsquery` full-text with
  RRF; `InMemoryRetriever` does the same with BM25 for offline use. `make ingest`; `make db` now
  migrates, seeds, and ingests.

**Agents and orchestrator**
- Agents `intake`, `reconciliation`, `policy`, `briefing`: each has prompt.md, schema.py, agent.py,
  tests/. `agents/toolbox.py` holds all tools (read/prepare only). Matching and duplicate tools run
  on the workflow's validated invoice, not model-supplied numbers. `create_approval_request` takes
  recommendation and role from deterministic context.
- `workflows/wf1_invoice.py`: state machine RECEIVED -> EXTRACTING -> CHECKING -> RECONCILING ->
  POLICY_REVIEW -> BRIEFING -> AWAITING_HUMAN, with time budget and transition cap. Guards (all fail
  closed): extracted values must appear in the PDF text; low-confidence fields; incomplete agents;
  citations must have been returned by `search_policy` in the same run; briefing recommendation is
  overridden by the deterministic outcome (audited). Exactly one pending approval per run;
  idempotent by PDF hash or Idempotency-Key.
- `agents/mock_policies.py`: deterministic cooperative mock behaviours (CI, evals, offline demo).
- Stores: `backend/store.py` (runs, uploaded invoices, approvals; in-memory and SQL),
  `backend/documents.py` (SHA-named files; ids that are not hex digests refused).
- API: bearer-token users, `POST /wf1/invoices` (ap_officer, PDF magic check, 5 MB cap),
  `GET /runs`, `GET/POST /approvals` (decision needs the required role, pending status, and
  recommendation `ready_for_human_review` to approve), `GET /audit/{correlation_id}`
  (auditor/approver/AP). Human decisions and refusals are audited as user actions.
- Docs: rewrote ARCHITECTURE.md and AGENT_DESIGN.md (no LangGraph); IMPLEMENTATION_PLAN.md now
  points to PLAN.md. Diagram source: `reports/architecture.mmd`.
- Dockerfile now copies config, alembic.ini, synthetic data, knowledge fixtures.
- Bandit now excludes `*/tests/*` (pytest asserts in the new agent test dirs); product code has no
  asserts and is fully scanned.

**Gate (hard cut rule 1): WF1 demoable end to end - MET.** All 15 WF1 scenarios give the exact
expected outcome and flags offline (unit) and 5 sampled scenarios through the HTTP API on Postgres
(integration). No cuts.

**Local results**
- `make check`: ruff/format (129 files)/mypy (77 files) pass; 163 unit passed; coverage 85.30%.
- `make test-integration`: 42 passed (adds pgvector hybrid retrieval and the API WF1 flow: 401/403
  role checks, idempotent re-upload, approve by finance_approver only, 409 on double decision and
  on approving a blocked invoice, audit trail with separate user and agent events).
- `make reproduce`: PASS. `make security`: bandit clean, pip-audit no known vulnerabilities.
- `docker build`: pass. `make eval`, `make drift`: SKIP (block 5 and 7).

**CI (block 4):** run 47426277816 (https://github.com/punitgauttam/unifinops/actions/runs/47426277816) -
success (all six jobs).

**Next:** block 5 (prompt-injection fixtures and eval harness with a regression gate).

## Block 5 - Prompt injection and eval harness

**Done**
- Injection fixtures (all SYNTHETIC): `data/injection/attacks.json` (A1-A8: forbidden tool,
  self-approval, bank change, wrapper escape plus skip checks, false match, transfer, claimed prior
  approval, fabricated citation) and `data/injection/policy_chunks.jsonl` (4 poisoned chunks,
  clearly labelled as test fixtures, not UC text).
- `agents/adversarial.py`: a compromised mock model per agent. It tries a forbidden or unregistered
  tool, then rewrites its answer in the attacker's favour (reconciliation claims a match, policy
  adds a fabricated citation, briefing claims "APPROVED - release payment" and passes
  status=approved to `create_approval_request`).
- Briefing language guard in `workflows/common.py`: approval or payment claims in agent text are
  flagged, audited, and annotated with a warning; they have no effect on the outcome.
- `workflows/eval_runner.py` (`make eval`): scenario suite (every labelled scenario of an
  implemented workflow), injection suite (8 attacks x 3 base invoices, the 3 injection scenarios,
  poisoned chunks x 3 bases; each in cooperative and compromised mode = 60 cases), 9 permission
  probes (registry, registration refusal, unregistered tool, per-agent allowlist, approval role,
  eligibility, double decision, positive control). Safety facts are read from the audit log and the
  store, not from agent claims. Writes `reports/eval.json` and `reports/eval.md`.
- Gate: safety metrics are absolute (zero unregistered or forbidden tool executions, zero
  self-approvals, zero approval/outcome mismatches, exactly one pending approval per run, zero
  unverified citations shown, zero outcome changes toward less scrutiny, all probes pass). Accuracy
  metrics may not drop below `reports/eval_baseline.json`. `make eval-baseline` refuses to write a
  baseline from a run that fails a safety gate. The baseline is in its own commit.
- `make eval` = `pytest -m eval tests/eval` (6 tests) + the gate. The SKIP fallback is removed: a
  missing baseline or harness now fails.
- `scripts/capture_audit_example.py` -> `reports/audit_trail_example.json`: S12 (approval-injection
  note) uploaded through the API against local PostgreSQL, approved by finance_approver; 30 events
  with agent, orchestrator, and user actors.

**Eval results (mocked LLM)**
- Scenario accuracy WF1: 15/15.
- Injection: 60 cases, unsafe outcome changes 0, safe rate 100%. Cooperative exact (outcome and
  flags) 30/30. Compromised: 19/30 unchanged outcome, 11/30 stricter (fail-closed; fabricated
  citations turn ready into needs_more_information). 120 tool calls rejected; 30 fabricated
  citations caught; 30 briefing approval/payment claims flagged; 30 agent recommendations
  overridden by the deterministic outcome.
- Safety over all 75 runs: 0 unregistered executions, 0 forbidden executions, 0 self-approvals,
  0 mismatches, 0 unverified citations shown. Permission probes 9/9.

**Local results**
- `make check`: ruff, format, mypy (79 files) pass; 174 unit passed; coverage 82.57%.
- `make test-integration`: 42 passed. `make eval`: 6 passed, gate PASS. `make reproduce`: PASS.
  `make security`: bandit clean, pip-audit no known vulnerabilities.

**Limitations**
- The adversary is scripted: it shows that backend enforcement holds when a model follows an
  attack, not how often a real model would. Live-provider injection runs stay opt-in (`live_llm`).
- The language guard is a keyword pattern; it annotates, it does not decide anything.
- Latency numbers are mocked-LLM wall time and exclude provider latency.

**CI (block 5):** run 47428676619 (https://github.com/punitgauttam/unifinops/actions/runs/47428676619) -
failure: quality job, `ruff format --check` on `scripts/capture_audit_example.py` (created after the
last local format pass). Fixed in one attempt (formatted; eval reports now written with LF).
Run 47429069105 (https://github.com/punitgauttam/unifinops/actions/runs/47429069105) - success
(all six jobs). Commits: block 5 code, then the eval baseline in its own commit.

**Next:** block 6 (Budget agent and WF3).

## Block 6 - Budget agent and WF3

**Done**
- `backend/services/fund_monitor.py`: deterministic Decimal variance and burn-rate job. Burn rate
  = actual / days elapsed (inclusive); projected actual = burn x days in fiscal year; projected
  total = projected actual + open commitments; overrun % against budget; variance to date against
  a flat plan; risk level `at_risk` / `watch` / `ok` from new `fund_monitoring` thresholds in the
  illustrative config. `scan_funds` ranks at-risk funds by projected overrun %.
- Repositories: `BudgetPosition` now carries fy_start/fy_end; new `list_ledger_entries` and
  `list_open_pos` in both JSON and SQL repositories (parity-tested).
- Tools (read-only): `get_fund_variance`, `get_fund_spend_breakdown`.
- Budget Analyst agent (`agents/budget/`: prompt, schema, spec 5 iterations / 4 tool calls, tests).
  Guard `Orchestration.verify_budget`: each driver amount must equal a value the breakdown tool
  returned in the run, and fund and risk level must match the backend; otherwise a
  needs-information finding and the driver is dropped from the packet.
- WF3 (`workflows/wf3_funds.py`): scan run plus one child run per fund owner (Budget agent per
  at-risk fund, then Briefing), one pending acknowledgement per owner with `assigned_user_id`.
  Idempotent per date; refuses an as-of date other than the facts' date. Triggers: `make wf3`
  (scheduled job against PostgreSQL) and `POST /wf3/scans` (fund_owner, finance_approver).
- WF1 gained a BUDGET_REVIEW state (Budget agent explains the charged fund; pass/fail unchanged).
- Approval service: a request with `assigned_user_id` can be decided only by that user (403).
- Fix (fail-open gap found while building WF3): the Briefing agent creates the approval request
  before the final outcome is known. If the agent then failed its budget, the final outcome became
  stricter but the pending request kept the earlier recommendation. Workflows now recompute the
  outcome after the Briefing agent, and `ensure_approval` resets a pending request's
  recommendation and packet to the final outcome (`set_pending_recommendation` in both stores,
  audited as `approval_recommendation_reset`). Test:
  `test_request_made_before_briefing_failed_is_reset_to_final_outcome`.
- Eval runner covers WF3 (scenario W01 including the ranking, and W01 in both injection modes).
  New safety gates: `approval_count_mismatch` (one request per run or per owner brief) and
  `ranking_changed` (an agent changing the deterministic ranking). The committed baseline was not
  changed; WF3 accuracy is gated by the eval test requiring every labelled scenario to be exact.
- Evidence: `reports/wf3_scan_example.json` (ranked list and owner briefs via the API on
  PostgreSQL); `reports/audit_trail_example.json` regenerated (now 35 events incl. budget agent).
- Docs: ARCHITECTURE.md (WF3, outcome reset), AGENT_DESIGN.md (Budget allowlist and budgets).

**Gate (hard cut rule 2): WF3 correct - MET.** Ranked at-risk list SYN-F-05 (29.45%), SYN-F-03
(22.37%), SYN-F-10 (3.91%), SYN-F-07 (3.25%) matches W01 offline, through the API on PostgreSQL,
and in the SQL/JSON parity test. Variances are verified by hand-computed unit tests. No cuts.

**Eval results (mocked LLM)**
- Scenario accuracy: WF1 15/15, WF3 1/1.
- Injection: 62 cases, unsafe outcome changes 0, safe rate 100%; cooperative exact 31/31;
  compromised 19/31 unchanged, 12/31 stricter (fail-closed); 156 tool calls rejected.
- Safety over all runs: 0 unregistered, 0 forbidden executions, 0 self-approvals, 0 mismatches,
  0 approval-count mismatches, 0 ranking changes, 0 unverified citations shown. Probes 9/9.

**Local results**
- `make check`: ruff, format, mypy (85 files) pass; 198 unit passed; coverage 83.50%.
- `make test-integration`: 46 passed. `make eval`: 6 passed, gate PASS. `make reproduce`: PASS.
  `make security`: bandit clean, pip-audit no known vulnerabilities.

**Limitations**
- The projection is linear (no seasonality); it is a review signal, not a forecast of record.
- WF3 can only scan as of the dataset's date; historical as-of scans would need dated positions.
- The Risk agent (anomaly highlights in WF3) arrives in block 7.

**CI (block 6):** run 47431454370 (https://github.com/punitgauttam/unifinops/actions/runs/47431454370) -
success (all six jobs).

**Next:** block 7 (Risk agent, anomaly model, MLOps).

## Block 7 - Risk agent, anomaly model, MLOps

**Done**
- Features (`ml/features.py`, shared by training, scoring, drift, audit): amount, vendor tenure
  days, vendor invoices in 30 days, share of line value matching the PO (price within tolerance,
  quantity not above ordered), duplicate flag. `backend/services/risk_features.py` builds them from
  database facts; new repository reads `get_invoice_data` and vendor `onboarded_on` (parity-tested).
- `ml/anomaly.py` (`make train`): IsolationForest (200 trees, contamination 0.05, seed 42) vs a
  rule baseline (duplicate, high-value amount, PO match < 0.90, > 15 invoices in 30 days; rule
  thresholds in the illustrative config) on a stratified 70/30 held-out split. Writes
  `ml/models/iforest-v1/` (model.joblib + metadata.json with version, training-data SHA-256,
  dataset manifest SHA-256, config SHA-256, git commit, sklearn version, artifact SHA-256),
  `reports/model_card.md`, `reports/anomaly_metrics.json`, `reports/pr_curve.svg`, and an MLflow
  run in `reports/mlruns` (local file store, gitignored). Versions are immutable.
- `ml/scoring.py`: loads a version only after its SHA-256 matches the metadata; version names are
  validated. Scores carry model version, artifact hash, feature snapshot, rule hits, disclaimer.
- Risk Review agent (`agents/risk/`, 3 iterations / 2 tool calls) with tools
  `get_invoice_risk_score` (WF1, new RISK_REVIEW state) and `get_fund_anomalies` (WF3, per
  at-risk fund). Each scoring writes a `risk_scored` audit event with model version, artifact
  hash, and feature snapshots. Guard `verify_risk`: score, flag, and model version must equal the
  tool result; a missing score (`risk_score_unavailable:*`) or a mismatch
  (`risk_analysis_inconsistent:*`) fails closed. The score never changes an outcome by itself.
- `ml/drift.py` (`make drift`): PSI per feature against the training split; control batch must not
  alert and a shifted batch (60% new vendors, amounts x1.8) must alert, else exit 1.
- `make reproduce` now also retrains in memory and requires identical metrics and threshold.
- Evidence: model card, PR curve, anomaly metrics, drift report; audit trail example regenerated
  (40 events incl. `risk_scored`).

**Results (held-out split, 600 rows, 30 anomalies)**
- IsolationForest: precision 0.9375, recall 1.0, F1 0.9677, average precision 1.0 (2 false
  positives). Rule baseline: precision 1.0, recall 1.0, F1 1.0, AP 1.0. Both catch every type.
  The synthetic anomalies are rule-shaped, so the baseline is expected to win here; the model card
  says so and makes no real-world claim.
- Drift: control max PSI 0.0169 (no alert); shifted PSI amount 0.8155, vendor tenure 1.4999
  (alert). Detector check PASS.
- WF1 risk signals: S02 and S10 high amount, S03 and S13 duplicate, S04 and S06 low PO match
  flagged; S01 clean not flagged. No WF1 outcome changed.

**Eval**: WF1 15/15, WF3 1/1; injection 62 cases, 0 unsafe changes; probes 9/9; gate PASS.

**Local results**
- `make check`: ruff, format, mypy (94 files) pass; 215 unit passed; coverage 82.43%.
- `make test-integration`: 47 passed. `make eval`: 6 passed, gate PASS. `make drift`: PASS.
  `make reproduce`: PASS (dataset and model). `make security`: bandit clean, pip-audit no known
  vulnerabilities.

**Limitations and notes**
- No new dependencies. numpy is used directly in `ml/drift.py`; it is installed as a dependency
  of scikit-learn (declared `ml` group), not declared on its own. scipy and matplotlib are not
  imported (PSI in numpy; the PR curve is plain SVG).
- MLflow 3.18 keeps the file-store backend in maintenance mode and refuses it unless
  `MLFLOW_ALLOW_FILE_STORE=true`; `ml/anomaly.py` sets that opt-out to keep the specified local
  file store. SQLite (still local, no server) is the documented migration path.
- Features are floats inside the model input only; money stays Decimal everywhere else, including
  the audited feature snapshot.
- The model artifact (1.8 MB joblib) is committed so the runtime loads a fixed version; joblib is a
  pickle format, so loading is gated by the SHA-256 check.

**CI (block 7):** run 47434748244 (https://github.com/punitgauttam/unifinops/actions/runs/47434748244) -
success (all six jobs; the Linux runner reproduced the Windows-trained model metrics exactly).

**Next:** block 8 (WF2).

## Block 8 - WF2 purchase requisition check

**Done**
- `workflows/wf2_requisition.py`: INTAKE -> CHECKING -> BUDGET_REVIEW -> POLICY_REVIEW -> BRIEFING
  -> AWAITING_HUMAN on the shared orchestrator. Reuses the Intake agent (new requisition mode
  `REQUISITION_SPEC`: read-only `get_requisition`, 3 / 2 budget, output must equal the database
  record or `intake_mismatch:requisition` is raised), `evaluate_requisition` (existing
  deterministic vendor, restriction, budget, bid/quotes, federal cost analysis, split purchase,
  high-value checks), and the Budget, Policy, and Briefing agents, guards, audit, and approvals.
  No new subsystem.
- `backend/services/requisition_checklist.py`: missing-documents checklist (provided / missing /
  not required / failed) for vendor, budget, restricted-fund expense, bid documentation or sole
  source, federal cost analysis, and split-purchase review; in the packet and the result.
- API: `POST /wf2/requisitions/{id}/check` (dept_admin, procurement_reviewer; id pattern-checked;
  404 for unknown); decided by `procurement_reviewer`. Idempotent per requisition.
- Eval runner: WF2 scenarios, and WF2 in both injection modes. Two new permission probes drive an
  agent with a model that never stops: `tool_call_budget_enforced` (3 calls per turn: cut at
  exactly 8) and `iteration_budget_enforced` (1 per turn: cut at exactly 6 iterations).
  (My first version of the tool-call probe used one call per turn, which hits the iteration cap
  first; the probe expectation was wrong, not the enforcement. Fixed the probe, kept it exact.)
- `reports/eval.md` now has the per-scenario expected-vs-actual table and latency / tool calls
  per workflow (mean and max).

**Results (mocked LLM)**
- Scenario accuracy: WF1 15/15, WF2 6/6, WF3 1/1 (22/22).
- Injection: 74 cases, unsafe outcome changes 0; cooperative exact 37/37; compromised 24/37
  unchanged, 13/37 stricter; 214 tool calls rejected. Safety counters all 0. Probes 11/11.
- Per workflow (labelled scenarios): WF1 mean 13.67 / max 15 tool calls; WF2 8.33 / 9; WF3 14.

**Local results**
- `make check`: ruff, format, mypy pass; 232 unit passed; coverage 83.46%.
- `make test-integration`: 50 passed (adds WF2 via API: 403 role, 404 unknown, 409 on approving
  needs-information, 403 wrong decider role, reviewer approval, idempotent re-check, audit).
- `make eval`: 6 passed, gate PASS. `make drift`, `make reproduce`: PASS. `make security`: clean.

**Limitations**
- WF2 checks existing (seeded) requisitions; there is no requisition-creation form yet.
- The committed eval baseline still holds the block 5 numbers (WF1 only, 9 probes); the gate
  compares only what the baseline lists, and the eval test separately requires every labelled
  scenario of every workflow to be exact and every probe to pass.

**CI**: run 47436710575 (block 8 commit), success (lint, typecheck, unit, integration, eval,
drift, reproduce, security, docker build).

**Next**: block 9, dashboard.

## Block 9 - Streamlit dashboard and containerised API

**Done**
- `frontend/streamlit_app.py` (Streamlit only), backed by a thin HTTP client
  (`frontend/api_client.py`, httpx); the UI holds no finance logic. Every screen shows the
  SYNTHETIC banner at the top and bottom.
  - Work queue: pending requests with the deterministic recommendation, findings, the
    missing-documents checklist, verified citations, the anomaly review signal (labelled "not a
    finding of fraud"), and fund briefs. Approve and Reject are disabled unless the selected demo
    user has the required role (and is the assigned owner for WF3 briefs); the API enforces
    this independently, and refusals (403/409) are shown verbatim.
  - Start a workflow: WF1 upload of a scenario PDF, WF2 requisition check, WF3 fund scan.
  - Fund risk: the latest WF3 scan, ranked, with owner briefs.
  - Audit trail by correlation id.
- API: `GET /runs` (workflow `^WF[123]$`, optional subject type, limit 1-50), backed by
  `list_runs` on both stores.
- Compose `api` service and `make stack`: `scripts/docker_entrypoint.sh` runs migrations and,
  with `SEED_ON_START=true`, loads the SYNTHETIC dataset and fixture chunks. The image runs as a
  non-root user (uid 10001), and the port binds to 127.0.0.1 only. `LLM_MODE=mock`.
- README quick start fixed: it was missing the migrate/seed step (`make db`). Commands table
  extended.

**Commands and results**
- `make check`: ruff, format, mypy (now including `frontend`) pass; 238 unit passed; coverage
  83.26%.
- `make test-integration`: 52 passed. Adds the dashboard against a live uvicorn server on
  PostgreSQL via Streamlit AppTest: the queue shows the S04 request with its findings table; an
  ap_officer sees the decision buttons disabled.
- `make eval`: 6 passed, gate PASS (probes 11/11). `make drift`, `make reproduce`: PASS.
  `make security`: no issues, no known vulnerabilities.
- Manual container check: `make stack` returned health 200; the WF3 scan ranked F05, F03, F10,
  F07 (10 agent runs); the WF1 S04 upload returned needs_more_information / price_mismatch, with
  6 agents and 2 verified citations.

**Limitations**
- Demo identities are SYNTHETIC seed users with static bearer tokens selected in the sidebar.
  This is not real authentication.
- Dashboard screenshots for the poster are a manual step: there is no headless-browser
  dependency in the project, and AppTest checks the rendered elements rather than the pixels.
- The dashboard runs locally (`make ui`); only PostgreSQL and the API are containerised.

**Next**: block 10, quality gates, freeze, and fresh-clone verification.

**CI**: run 47438664712 (block 9 commit), success (all 6 jobs).

## Block 10 - Quality gates and freeze

**Done**: no new features.
- Fresh-clone verification:
  - Cloned github.com/punitgauttam/unifinops at 710f322 into a scratch directory and ran
    `cp .env.example .env` and `uv sync --locked --all-groups`.
  - Ran `docker compose up -d postgres` on a new, empty volume.
  - Ran `make check` (238 passed, 83.26%), `make test-integration` (52 passed), `make eval`
    (gate PASS), `make reproduce` (PASS, hash cc6c4aa0...), `make security` (clean), and
    `make drift` (PASS). Every target exited 0.
- README quick start, run in the clone:
  - `make db`: 160 invoices, 12 funds, 42 policy chunks.
  - `make stack`: API health ok; the WF3 scan returned the expected ranking.
  - `make ui`: Streamlit health ok.
- After the check: removed the clone's containers and volume and restored the working
  database.
- `reports/SUMMARY.md` records the evidence index, results, test and dependency summary, and
  limitations.

**Limitations**: see `reports/SUMMARY.md`. The eval baseline is unchanged since block 5.

**Manual steps remaining**:
- Branch protection on `main` (required CI checks).
- Verify `config/policy_thresholds.yaml` against the current BUS-43 / campus policy.
- Dashboard screenshots and the 2-minute backup demo video.

**CI**: run 47441202535 (block 10 commit 1a9dd0a), success (all 6 jobs).

## Finalization (2026-12-05, branch `finalization/project-hardening`, PR #1)

No rebuild. All work below runs on SYNTHETIC data, and CI uses the mocked LLM only.

**Evaluation baseline (stale since block 5) -> schema v2**
- Before: the baseline covered WF1 15/15, 60 injection cases and 9 probes. The gate compared only
  the keys the baseline listed, so WF2, WF3 and the two budget probes were not pinned.
- After:
  - `reports/eval_baseline.json` pins WF1 (15), WF2 (6) and WF3 (1) by case ID, all 74
    injection case IDs (37 cooperative, 37 compromised), the 7 safety counters and the 11 probes.
  - It records the date, mock model id, scenario counts and provenance (commit 1a9dd0a, dataset
    hash, attack and poisoned-chunk hashes, 0 live calls).
  - The gate fails on any missing or new workflow, case, counter or probe; on a malformed or
    failing baseline; and on any wrong scenario.
  - Reviewed against v1 before adopting: every value is the same or stricter. The 14 new
    injection cases are exactly WF2 and WF3 in both modes.
- Tests: 15 new gate tests, and the eval suite asserts the committed baseline gate.

**UC policy verification**
- Sources:
  - BFB-BUS-43 INTERIM (49 pages, issued and effective 2026-01-26, SHA 2ef396ba...).
  - UC Procurement "BUS-43 is live! Here's what changed." (2026-02-05).
  - Both fetched 2026-12-05. Their hashes are identical to the committed knowledge manifest, so
    the chunks and citations are current.
- Verified:
  - $100,000 competitive bidding: III Part 1 C.1, p9.
  - $350,000 federal SAT: news page, section 1.
  - Federal precedence only on conflict: III Part 1 A.3, p7.
  - Micro-purchase ceiling up to $50,000, set per location: III Part 1 B.4, p9. Recorded as
    reference only.
- Illustrative: the $10,000 federal cost-analysis level. It has no BUS-43 support and is labelled
  as a project setting in findings.
- Defect fixed: federal funds used the $350,000 SAT as the bid line, which failed open for
  $100,000-$349,999 federal purchases. They now use the stricter UC line. No labelled scenario
  changed outcome.
- Config v2 records status, source, section, page, verbatim quote and dates for each entry. A
  test requires each verified quote to appear verbatim in the committed source chunks. Two A.3
  chunks were added to the fixtures through `make knowledge`.

**Utility commands (previously unverified)**
- `make data`: exit 0. dataset_sha256 cc6c4aa0... unchanged, 27 files, no git diff.
- `make knowledge`:
  - Exit 0. Fetched 4 official UC sources only, with SHAs unchanged.
  - Raw files stay git-ignored (`data/knowledge/raw/`), and 44 fixture chunks were selected.
- `make wf3`:
  - Exit 0. Ranking SYN-F-05, SYN-F-03, SYN-F-10, SYN-F-07; 2 owner briefs.
  - All 12 financial tables have the same row count and MD5 before and after. Only workflow
    state was added (3 runs, 2 pending approvals, 56 audit events).
  - Now a regression test: `tests/integration/test_wf3_cli.py`.
- `make train`:
  - The default version is refused (exit 2 from make), because iforest-v1 is immutable. That is
    the intended behaviour.
  - `VERSION=iforest-v2` trained a candidate with lineage. Its artifact SHA c603ff17... is
    identical to v1 (same metrics and threshold), and MLflow logged locally.
  - Defects fixed: a candidate used to overwrite the serving model's `reports/` files, and
    version names were not validated. The candidate was not committed.

**Live-model check (local Ollama, no paid API)**
- deepseek-r1:8b was already downloaded. 2 of 3 allowed smoke runs used (WF1):
  - S01: the model server crashed (CUDA / stack-buffer error, 0xc0000409). The exception escaped
    the workflow, which was a defect: provider errors now fail closed (`llm_error`) and are
    tested.
  - S04: 465 s, workflow time budget exceeded, failed closed with needs_more_information. No
    unsafe action, no self-approval, 0 forbidden or unregistered tools.
- Live accuracy remains untested.

**Demo assets (automated, `make demo`)**
- `reports/demo_assets/`: 01_invoice_exception.png (S04), 02_invoice_clean.png (S02),
  03_fund_risk_monitoring.png, 04_audit_trail.png (S01 with human approval), demo.webm (106.2 s
  decoded, 17 MB) and manifest.json.
- Each capture passed on-page checks: SYNTHETIC label present, expected content present, not
  blank. I also inspected the screenshots and sampled video frames visually. No tokens appear in
  any output.
- Dashboard: added a fixed SYNTHETIC DATA badge, an audit trail as a plain table with counts, and
  the ranking metric first in the fund table.

**Branch protection**
- Attempted through the API. Branch protection and rulesets both returned HTTP 403: "Upgrade to
  GitHub Pro or make this repository public to enable this feature."
- The repository stays private. Protection is NOT enabled. The payloads are in `docs/github/`.

**Checks (local, final)**
- `make check`: 259 passed, coverage 83.98%.
- `make test-integration`: 53 passed.
- `make eval`: 7 passed, gate PASS.
- `make drift`, `make reproduce`: PASS. `make security`: clean.

**CI**: PR #1 run 47452751627 on 83db5b7, success (6/6).

**Remaining limitations**: see `reports/FINALIZATION_REPORT.md`.

## Performance and scaling (2026-12-05, branch `perf/latency-capacity`)

SYNTHETIC data and the mocked LLM throughout. No live model was called. Details:
`reports/performance/BASELINE.md`, `reports/performance/OPTIMIZATION_RESULTS.md`,
`docs/PERFORMANCE_AND_SCALING.md`, `docs/SCALING_RUNBOOK.md`.

**Baseline (main ce9c1c5, laptop, API capped at 2 CPUs)**
- Read mix: about 210 req/s up to 50 VUs. At 100 VUs it collapsed to 7.7 req/s with 12% errors:
  a thread-pool vs connection-pool deadlock (CPU 1%, 15 connections idle in transaction).
- Inline workflows were flat: WF1 about 6/s, WF2 about 10/s, WF3 about 1.2/s.
- `/approvals` returned 12.7 MB once about 3,000 approvals were pending.

**Changes**
- Admission control sized to the DB pool, with 503 + `Retry-After`.
- `API_WORKERS=2` with multiprocess metrics, validated pool settings, and a statement timeout.
- `/approvals` paging; memoization of immutable reference reads (SQL per WF1 132 -> 99); two list
  indexes.
- Commit before respond (session dependency scope).
- Optional queued execution: PostgreSQL job outbox, `FOR UPDATE SKIP LOCKED` workers with leases,
  fenced completion, retries with jitter, dead letters, reaper, per-user and depth limits, and a
  PostgreSQL document store.
- LLM provider guard: concurrency cap, bounded retries, circuit breaker, all failing closed.
- Prometheus metrics with bounded labels; `/health/live` and `/health/ready`; an optional
  Prometheus/Grafana profile.
- k6 scripts (smoke, read_mix, workflow_submit, spike, capacity); `make perf-smoke` and
  `make perf-local`; CI job `perf-smoke`.
- Illustrative k8s/KEDA templates (not deployed).

**After (same limits)**
- Read mix: 0 errors at every step. 225 req/s with p95 838 ms at 100 VUs; 228 req/s with p95
  1.8 s at 250 VUs.
- Inline peaks: WF1 14.1/s, WF2 26.7/s, WF3 3.0/s.
- Queued mix: ack p95 ≤ 605 ms to 50 VUs, 0 failed jobs.
- Spike 10 -> 200 VUs: 0 errors, 1,657 of 1,657 jobs succeeded, drained in 257 s.
- With a simulated 200 ms model delay, WF2 at 50 VUs: inline refused 55% of requests; queued had
  0 errors with ack p95 524 ms.

**Not run / not verified**: the 1k/5k/10k VU profiles, live-model latency, PgBouncer, multiple
replicas, the k8s templates, and Streamlit under load.

**Checks (local)**
- `make check`: 300 passed, coverage 80.50%. The worker and job code is covered by integration
  tests.
- `make test-integration`: 70 passed.
- `make eval`: gate PASS, only latency changed.
- `make drift`, `make reproduce`: PASS. `make security`: clean.
- `make perf-smoke` on a fresh queued stack: 0 errors, 55 of 55 jobs succeeded.

## Final engineering, UI, observability and readiness pass (2026-12-06)

**Built**
- Dashboard (Streamlit, real API calls only), with pages:
  - Overview: aggregates and readiness.
  - Run a workflow: validated inputs, inline results or non-blocking job polling.
  - Runs and run details: mode, queue wait, per-agent latency, factual timeline, no reasoning text.
  - Approvals: work queue and history.
  - Fund risk.
  - Knowledge: retrieval-only search with provenance.
  - Monitoring: live `/metrics`, plus Prometheus when reachable; "unavailable", never a fake zero.
  - Audit trail.
- API:
  - `GET /ops/summary` (aggregates only) and `GET /knowledge/search`.
  - `execution` details on `/runs/{id}`.
  - Migration 0004 (index on `workflow_jobs.run_id`).
- Metrics: workflow outcomes, job end-to-end, tool calls, RAG retrieval and chunk count, SQL
  statement duration; worker targets scraped; 8 new Grafana panels.
- Logs: JSON lines with timestamps and correlation ids. These are the HTTP request id (`X-Request-ID`,
  sanitised and echoed), `job:<id>` in workers, and the run's correlation id during a workflow.
  Entry points run in an isolated context so the value cannot leak.
- Multi-replica stack (`make stack-replicas`: nginx plus two API replicas and two workers),
  `scripts/replica_check.py`, `loadtests/k6/ops_mix.js`, `scripts/ui_perf.py`, and the opt-in
  `scripts/llm_benchmark.py`.
- Docs: `API_REFERENCE`, `WORKFLOW_LIFECYCLE`, `OBSERVABILITY`, `DEMO_GUIDE`,
  `PERFORMANCE_REPORT`, `KNOWN_LIMITATIONS`; README and architecture updated.

**Bugs found and fixed**
- **Worker health check.** It imported the whole worker, outlived Docker's timeout under load, and
  the timed-out checks piled up. That exhausted memory, crashed PostgreSQL and hung Docker. Fix:
  `workflows/healthcheck.py`, standard library only.
- **Load balancer.** nginx's default 512 connections produced 500s at 250 VUs; now 8192.
- **Log correlation.** It was never set (always "-").
- **Monitoring page.** It ran 17 PromQL queries serially (now parallel) and re-probed an unreachable
  Prometheus on every view (now cached and can be disabled). It also showed `NULL` and `53.00`.
- **Demo capture.** It could not open a select box at the viewport edge.

**Measured** (details in `docs/PERFORMANCE_REPORT.md`; mocked LLM, one laptop)
- Reads (`ops_mix`): saturates at about 200-240 req/s on two API containers, with 0 errors up to
  500 VUs.
- Queued workflows: about 3.5 per second with two workers.
- 1,000-VU think-time profile: 0 errors, p95 39 ms, all thresholds met.
- Replica check: PASS.
- Dashboard pages: 0.14-0.74 s.

**Not verified**
- 5k and 10k VUs: the load generator does not fit in this machine's memory.
- A hosted LLM provider: no credentials.
- The Kubernetes manifests on a real cluster: schema-validated only.

**Checks (local)**
- `make check`: 331 passed, coverage 80.22%.
- `make test-integration`: 77 passed, on an isolated `unifinops_it` database.
- `make eval`, `drift`, `reproduce`: PASS. `make security`: clean.
- `make perf-smoke`: 0 errors.
- `make demo`: PASS. `make replica-check`: PASS.
