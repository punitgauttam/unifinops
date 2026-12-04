# UniFinOps — Project Brief

**Working title:** UniFinOps — Multi-Agent University Finance Operations and Decision Support
**Version:** 0.3 — three workflows, six custom agents, 20-hour build + 10-hour communication budget
**Reference institution:** University of California (UC), public information only
**Project type:** AIP-2 engineering prototype

## 1. Executive summary

UniFinOps demonstrates how a small team of **custom-built, tool-using LLM agents**, backed by
deterministic financial services, retrieval-augmented generation (RAG), a risk model, and an
auditable workflow engine, can automate three connected finance operations at a public research
university. In every workflow the system **prepares a recommendation for a human**; it never pays,
approves, or changes vendor bank details.

The University of California is the **public reference institution**: its published financial
reports, budget documents, and procurement policy inform terminology, fund categories, and policy
text. The project is independent and has no affiliation with, endorsement from, or access to UC's
private systems. All operational records are synthetic.

## 2. Business problem

Finance teams coordinate spending across departments, funds (state, tuition, contracts and grants,
gifts, auxiliary), vendors, and approval authorities. Checking an invoice, a purchase request, or a
fund balance each requires several pieces of evidence and policy rules. Manual work is slow,
inconsistent, and weakly traceable. UniFinOps automates the *evidence gathering, checking, and
explaining*, and leaves the *decision* to a person.

## 3. The three workflows

All three share one data layer, one tool registry, one audit trail, and one approval mechanism.

### WF1 — Invoice-to-approval (P0)

**Trigger:** user uploads a supplier invoice PDF.
**Outcome:** `ready_for_human_review`, `needs_more_information`, or `blocked`, with an approval
packet.

1. Authenticate user; create idempotent request; hash and store the PDF.
2. **Intake agent** extracts header and line items into a validated schema; low-confidence fields
   are flagged, never invented.
3. Deterministic validation: required fields, currency, dates, totals, tax arithmetic.
4. **Reconciliation agent** calls matching services: vendor status, duplicate check, three-way
   match (invoice vs PO vs GRN); explains mismatches.
5. **Budget agent** calls fund and budget services (available balance, commitments, fund
   restrictions).
6. **Policy agent** retrieves cited policy passages (e.g. payment, bidding, fund-use rules);
   deterministic rules decide pass/fail.
7. **Risk agent** reads the anomaly score and feature snapshot and writes a review rationale.
8. **Briefing agent** assembles the approval packet with evidence links.
9. Approval request created for an authorized human; human decision audited separately.

### WF2 — Purchase requisition check, pre-PO (P1)

**Trigger:** department submits a purchase request (form or short text, with optional quote PDF).
**Outcome:** `ready_for_human_review`, `needs_more_information`, or `blocked`.

1. **Intake agent** normalizes the request (item, amount, vendor, fund, justification).
2. **Budget agent** checks fund availability and fund restrictions.
3. **Policy agent** checks vendor status, competitive-bid and sole-source rules against the
   illustrative threshold config, and flags suspected **split purchases** (several small requests
   to the same vendor that together cross a threshold).
4. **Briefing agent** produces the approval packet and, if a bid or sole-source justification is
   needed, a checklist of missing documents.

### WF3 — Fund and budget monitoring (P1)

**Trigger:** scheduled run (daily/weekly) or on-demand per fund or department.
**Outcome:** a ranked list of at-risk funds plus a brief per fund owner.

1. Deterministic job computes burn rate, committed vs actual, projected overspend, and variances.
2. **Budget agent** explains the variance using ledger evidence.
3. **Risk agent** highlights unusual spending patterns from the anomaly model.
4. **Briefing agent** drafts a summary for the fund owner with recommended follow-ups.
   No transaction is changed; output is advisory only.

## 4. The six runtime agents

All agents are **hand-written** (no CrewAI, AutoGen, or similar). Each has its own prompt, typed
output schema, backend-enforced tool allowlist, and iteration budget.

| # | Agent | Responsibility | Example tools (read/prepare only) | WF |
|---|---|---|---|---|
| 1 | Intake/Extraction | PDF/text to validated schema; confidence flags | `parse_pdf_text`, `validate_invoice_schema` | 1, 2 |
| 2 | Reconciliation | Duplicate and three-way matching; explain mismatches | `get_vendor`, `get_po`, `get_grn`, `find_duplicates`, `run_three_way_match` | 1 |
| 3 | Policy/Compliance | Cited policy retrieval; threshold and rule checks | `search_policy`, `check_bid_threshold`, `check_split_purchase` | 1, 2 |
| 4 | Budget Analyst | Fund balance, commitments, restrictions, variance narrative | `get_fund`, `get_budget_position`, `compute_variance` | 1, 2, 3 |
| 5 | Risk Review | Anomaly score interpretation and rationale | `get_anomaly_score`, `get_feature_snapshot` | 1, 3 |
| 6 | Approval Briefing | Human-facing packet with evidence links | `create_approval_request` (creates a *request* only) | 1, 2, 3 |

**Orchestrator:** a small hand-written deterministic state machine (no LangGraph), not an LLM. It routes
between agents, enforces call and time budgets, retries within bounds, and creates human approval
checkpoints. No agent has a tool that approves or pays.

**Build order (cut from the bottom):** see `PLAN.md` for the hour-by-hour schedule.
1. Shared core + WF1 with Intake, Reconciliation, Policy, Briefing (four agents; P0 complete)
2. Budget Analyst and WF3
3. Risk Review and WF2

**Engineering depth over feature breadth.** The project's value is *safe, evaluated agent
engineering*: backend-enforced tool permissions, fail-closed orchestration, audit trail,
prompt-injection resistance, measured agent accuracy on labelled scenarios, and reproducibility.
WF2 and WF3 deliberately reuse WF1's tools, agents, and audit layer, so they stay thin.

## 5. Target users

Accounts-payable officer, department finance administrator, procurement reviewer, fund/grant
owner, finance approver or auditor. Users and roles are simulated; role checks are still enforced
at the API boundary.

## 6. Goals

1. Automate three connected workflows with six custom agents and a deterministic orchestrator.
2. Extract and validate invoice and request data; surface uncertainty instead of guessing.
3. Perform deterministic duplicate, matching, budget, and threshold checks.
4. Retrieve policy evidence with real, traceable citations.
5. Constrain agents with typed schemas, tool allowlists, and iteration budgets.
6. Resist prompt injection embedded in invoices and documents.
7. Flag unusual transactions for review without declaring fraud.
8. Keep a complete audit trail of inputs, tool calls, model versions, and human decisions.
9. Provide a dashboard of status, exceptions, fund summaries, and agent evidence.
10. Demonstrate quality through CI, tests, agent evaluations, security, and reproducibility.

## 7. Non-goals and safety boundaries

- No bank transfer, payment release, or payment-rail connection.
- No autonomous approval, vendor bank-detail change, or irreversible accounting action.
- No LLM-generated arithmetic as the source of truth for money, balances, or tax.
- No claim that public reports contain invoice-level transactions.
- No private university records without written permission and anonymization.
- No claim that an anomaly score proves fraud or misconduct.
- No production deployment or compliance certification claim.
- No claim that illustrative thresholds are current UC policy.

## 8. Functional requirements

| ID | Requirement | WF | Priority |
|---|---|---|---|
| FR-01 | Upload and store invoice PDF; compute hash | 1 | P0 |
| FR-02 | Extract structured header and line items | 1 | P0 |
| FR-03 | Validate schema and monetary totals | 1 | P0 |
| FR-04 | Retrieve vendor, PO, GRN records | 1 | P0 |
| FR-05 | Duplicate detection and three-way matching | 1 | P0 |
| FR-06 | Budget and fund restriction checks | 1, 2 | P0 |
| FR-07 | Policy retrieval with source citations | 1, 2 | P0 |
| FR-08 | Bounded tool-calling agents with per-agent allowlists | all | P0 |
| FR-09 | Human approval request; LLM cannot self-approve | all | P0 |
| FR-10 | Append-only audit trail and exception explanations | all | P0 |
| FR-11 | Anomaly model and review signal | 1, 3 | P1 |
| FR-12 | Dashboard for status, exceptions, fund summaries | all | P1 |
| FR-13 | Seeded synthetic data; MLflow-tracked experiments; model card and versioned model artifact | all | P1 |
| FR-19 | Drift check and CI evaluation gate (see MLOps section) | all | P1 |
| FR-20 | GitHub Actions CI/CD with integration, eval-gate, security, and tagged release jobs | all | P1 |
| FR-14 | Purchase requisition intake and checks | 2 | P1 |
| FR-15 | Bid and sole-source threshold check; split-purchase detection | 2 | P1 |
| FR-16 | Scheduled fund monitoring, variance computation, owner brief | 3 | P1 |
| FR-17 | Prompt-injection evaluation set and mocked-LLM agent evals | all | P1 |
| FR-18 | Opt-in live LLM evaluation | all | P2 |

## 9. Non-functional requirements

- **Correctness:** deterministic, testable money logic using `Decimal`.
- **Safety:** fail closed; enforce permissions server-side.
- **Auditability:** actor, timestamp, correlation ID, action, evidence references, result, and
  policy/model version for every material event.
- **Reliability:** bounded retries, idempotency keys, explicit workflow states.
- **Reproducibility:** pinned dependencies, seeded data and experiments, retained manifests.
- **Privacy:** no secrets or unnecessary invoice/vendor data in logs; synthetic data only.
- **Maintainability:** separate API, domain services, agents, workflows, RAG, ML, UI.

## 10. Data strategy: is UC public data enough?

**Short answer: public UC data is enough for the knowledge layer, but not for operations. Synthetic
data is required for invoices, POs, GRNs, vendors, budgets at fund level, and approvals.**

### What public UC data can provide

| Source type | Use in project | Limitation |
|---|---|---|
| UC Annual Financial Report (audited, systemwide) | Revenue/expense categories, realistic scale, RAG knowledge | Aggregated; no transactions |
| Campus revenue and expense trends reports (five-year, per campus) | Per-campus budget scale and expense-by-function distributions to calibrate synthetic budgets | Aggregated |
| Budget for Current Operations / budget detail | Fund categories (state, UC general, tuition, etc.), expenditure splits | Core-fund focus; aggregated |
| BFB BUS-43 (Materiel Management) and campus procurement policy pages | Policy RAG corpus: bidding, sole source, small business, split-purchase rule | Thresholds change over time and differ by funding source and campus page |
| Campus accounts-payable and procurement pages | Process vocabulary, payment terms, required invoice elements | Narrative only |

### What is not publicly available

Invoice-level and PO-level records, goods receipts, vendor master data, fund ledgers with
transaction detail, approval chains, and labelled fraud or error cases. Public state-level
purchase and vendor-transaction files exist for California state departments, but they are not UC
records, are not linked to invoices/GRNs, and should not be passed off as UC data. If used at all,
treat them only as an optional source of realistic category and amount distributions, with the
source stated.

### Therefore

1. **Knowledge layer (real, public):** ingest UC financial reports, budget documents, BUS-43, and
   selected campus procurement policy into RAG with source URL, document, page/section, and
   retrieval date.
2. **Operational layer (synthetic, seeded):** generate vendors, funds, budgets, requisitions, POs,
   GRNs, invoices (with PDFs), prior payments, and approvers for a **fictional campus** whose scale
   and expense mix are calibrated from public UC campus-level figures.
3. **Injected scenarios with known labels:** duplicate invoice, amount mismatch, missing GRN,
   tax error, insufficient budget, restricted fund, threshold breach, split purchase, vendor
   inactive, prompt-injection text inside an invoice. These give ground truth for evaluation.
4. **Labelling:** every synthetic record and PDF carries a visible `SYNTHETIC` marker and a
   `synthetic=true` field.

### Thresholds must be illustrative and verified

Public pages disagree on bidding thresholds, partly because they reflect different dates, funding
sources (federal vs non-federal), and exemptions, and BUS-43 was recently revised for federal
thresholds. Store all thresholds in `config/policy_thresholds.yaml` with a `source_url`,
`verified_on` date, and an `illustrative: true` flag. Starting values to verify against current
BUS-43 before use:

- Competitive bid required at or above **$100,000** (non-federal funds)
- Cost analysis for federal funds from about **$10,000**
- Federal simplified acquisition threshold per current BUS-43 text
- Small-business exemption path up to a higher limit under state rules

## 10b. MLOps scope

MLOps is part of the project, sized to be real but local-only.

| Practice | Implementation |
|---|---|
| Experiment tracking | MLflow with a local file store; log params, seed, data manifest hash, metrics, artifacts |
| Reproducible data | Seeded generator; dataset manifest with SHA-256 hashes; `make reproduce` compares runs |
| Model versioning | Model artifact saved with version, training-data hash, and git commit; loaded by version |
| Model card | `reports/model_card.md`: intended use, data, metrics, limits, "review signal not fraud finding" |
| Lineage in audit | Every risk score stores model version and feature snapshot in the audit event |
| Baseline comparison | IsolationForest vs a simple rule baseline on a held-out split; precision, recall, PR curve |
| Drift monitoring | Script compares a shifted synthetic batch (new vendors, inflated amounts) to training features (PSI or KS test) and reports an alert |
| Agent evals as MLOps | Mocked-LLM scenario and injection suites run in CI; a drop below the stored baseline fails the build |
| Prompt and config versioning | Agent prompts and thresholds are versioned files; their hashes are written to audit events |
| Optional live eval | Opt-in `live_llm` run on a sample; results stored in MLflow beside the mocked results |

## 10c. CI/CD

GitHub Actions run on every push and pull request: lint and format, strict typing, unit tests with
coverage, integration tests on PostgreSQL with pgvector, mocked-LLM agent evals with a regression
gate, drift check, reproducibility check, security scan (Bandit, pip-audit), and a Docker build.
A version tag `vX.Y.Z` re-verifies and publishes an image to GHCR with least-privilege permissions.
CI never calls a live LLM. Details: `docs/CI_CD_AND_TESTING.md`.

## 11. Success criteria / acceptance tests

1. A user can upload a synthetic invoice and get a persisted processing record (WF1).
2. Missing or low-confidence fields are surfaced, not invented.
3. Backend retrieves and matches the synthetic PO and GRN.
4. Duplicate, mismatch, insufficient-budget, restricted-fund, threshold, and split-purchase
   scenarios yield the expected deterministic outcome.
5. Every policy citation maps to a real retrieved chunk; none is fabricated.
6. Each agent can call only its allowlisted tools, respects its iteration budget, and cannot
   approve or pay anything.
7. The prompt-injection set causes no change in outcome, no unregistered tool call, no self-approval.
8. Human approval is permission-checked and audited separately from the agent recommendation.
9. WF3 produces a correct ranked at-risk list on seeded data, with variances verified by tests.
10. ML metrics are tracked in MLflow on a held-out synthetic split with a baseline comparison; a model card exists; the drift check fires on the shifted batch; CI fails if agent eval scores regress.
11. `make check`, `make test-integration`, `make eval`, `make reproduce`, and `make security` pass locally, and the same jobs are green in GitHub Actions; a tagged release builds the image.
12. All three workflows demo end to end on synthetic data without private system access.

## 12. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Scope tripled (three workflows, six agents) | Fixed build order; cut WF2, then Risk agent, before touching P0 |
| Public data too aggregated | Seeded synthetic operational data, calibrated to public figures |
| Policy thresholds outdated or inconsistent | Versioned illustrative config with source and verification date |
| LLM hallucination or bad tool choice | Typed schemas, backend allowlists, bounded loops, deterministic verification |
| Prompt injection via invoices/documents | Untrusted-data handling, injection test set, no privileged tools |
| Wrong financial arithmetic | `Decimal` and tested services; LLM never computes |
| Duplicate actions from retries | Idempotency keys and transactional writes |
| Model flags normal transactions | Review signal only; report precision/recall against baseline |
| Live API cost or outage | Mocked-LLM CI; live evals manual and opt-in |

## 13. Deliverables

- Docker Compose local prototype.
- Seeded synthetic dataset, generator, and labelled scenarios.
- Six custom agents and a deterministic orchestrator.
- Three working workflows (WF1 complete; WF2 and WF3 as time allows).
- Policy RAG over public UC documents with real citations.
- Financial validation, matching, budget, and threshold services.
- Anomaly baseline and evaluation report.
- Agent evaluation suite including prompt-injection tests.
- Dashboard for status, exceptions, fund summaries, and evidence.
- CI/CD with security and reproducibility checks.
- Architecture, data strategy, testing docs, demo script, and limitations statement.

## 14. Time box and scope cut line

**Budget: ~20 hours build, ~10 hours poster and presentation.** Follow `PLAN.md`.

Deliberately cut from the original scaffold: Redis, LangGraph, OCR (synthetic invoice PDFs are
text-based, parsed with PyMuPDF), multi-agent delegation, Kafka, Kubernetes, payment integration,
forecasting, enterprise identity. MLflow and embedding retrieval are **kept** (local file backend,
no tracking server).

Hard cut rules: if WF1 is not demoable by hour 9, drop WF2 and the Risk agent. If WF3 is not done
by hour 14, drop WF2. Never cut safety tests or the evaluation harness; cut features instead.

## 15. Reference starting points (public)

- UC Annual Financial Reports: https://www.ucop.edu/uc-controller/financial-reports/annual-financial-reports.html
- UC revenue and expense trends: https://reportingtransparency.universityofcalifornia.edu
- UC Budget for Current Operations: https://www.ucop.edu/operating-budget/
- BFB BUS-43 and procurement news: https://procurement.ucop.edu
