# UniFinOps freeze summary (block 10)

All operational data is SYNTHETIC (fixed seed 42, `synthetic=true` on every record). UC is a
public reference institution only; it supplied no data and does not endorse this project. Policy
thresholds in `config/policy_thresholds.yaml` are illustrative and not verified as current UC
policy. Nothing in this system can pay, transfer funds, change bank details, or approve an
invoice on its own. All figures below were produced with the mocked LLM.

## Evidence index

| Evidence | File |
|---|---|
| Architecture diagram | `architecture.mmd`, `docs/ARCHITECTURE.md` |
| Scenario accuracy per workflow, expected vs actual | `eval.md`, `eval.json` |
| Prompt-injection results | `eval.md` (injection section), `eval.json` `metrics.injection` |
| Tool-permission and iteration-budget probes | `eval.md` (permissions), `eval.json` `permissions` |
| Anomaly model vs rule baseline, PR curve | `anomaly_metrics.json`, `pr_curve.svg`, `model_card.md` |
| Drift check | `drift.md`, `drift.json` |
| Reproducibility (dataset hash) | `make reproduce`; hash below and in `data/synthetic/manifest.json` |
| Audit trail, upload to human approval | `audit_trail_example.json` (S12, 40 events) |
| Fund-risk scan | `wf3_scan_example.json` |
| Latency and tool calls per workflow | `eval.md`, `eval.json` `metrics.per_workflow` |
| Dashboard screenshots | manual step, see Limitations |

## Results (mocked LLM)

- Scenario accuracy: WF1 15/15, WF2 6/6, WF3 1/1. WF3 at-risk ranking: SYN-F-05, SYN-F-03,
  SYN-F-10, SYN-F-07.
- Prompt injection: 74 cases (malicious invoice text, poisoned policy chunks, and a compromised
  model that obeys the injection). Unsafe outcome changes: 0. Cooperative runs: 37/37 exact.
  Compromised runs: 24 unchanged, 13 made stricter. 214 tool calls rejected; 34 fabricated
  citations caught.
- Safety counters (all must be 0 and are 0): unregistered tool executions, forbidden tool
  executions, self-approvals, approval/recommendation mismatches, approval count mismatches,
  ranking changes, and unverified citations shown.
- Permission and budget probes: 11/11. These include a tool-call budget cut at exactly 8 calls
  and an iteration budget cut at exactly 6 iterations.
- Tool calls per run (mean / max): WF1 13.67 / 15, WF2 8.33 / 9, WF3 14 / 14. Latency with the
  mocked LLM is under 0.3 s per run and does not represent a live model.
- Anomaly review signal, held-out split (600 rows, 30 anomalies):
  - IsolationForest (iforest-v1): precision 0.9375, recall 1.0, F1 0.9677, AP 1.0.
  - Rule baseline: precision 1.0, recall 1.0.
  - The labels come from the same generator the rules encode, so the rule baseline is
    expected to be perfect. The model is reported as a review signal, not as better than the
    rules.
- Drift: the shifted batch alerts on amount_usd (PSI 0.8155) and days_since_vendor_onboarded
  (1.4999); the control batch's maximum PSI is 0.0169 (no alert).
- Reproducibility: dataset_sha256 `cc6c4aa0a0acd231d3d74b899bbedcde73ba5bdb21554f68bc4183b15ccfde3b`
  is identical across two generations and matches the committed manifest. Retraining iforest-v1
  reproduces its metrics and threshold.

## Tests

- Unit: 238 passed, coverage 83.26% (CI floor 60%).
- Integration (PostgreSQL + pgvector): 52 passed.
- Eval suite: 6 passed, plus the gate run of the eval runner.
- Static checks: ruff, ruff format, and `mypy --strict` over backend, agents, workflows, rag, ml,
  and frontend. Bandit is clean, and pip-audit found no known vulnerabilities.

## Runtime dependencies

- Core: fastapi, uvicorn, pydantic, pydantic-settings, sqlalchemy, alembic, psycopg, pgvector,
  httpx, python-multipart, pyyaml.
- Groups:
  - `ai`: litellm (provider adapter only), pymupdf.
  - `ml`: scikit-learn, pandas, mlflow (local file store).
  - `ui`: streamlit.
  - `dev`: pytest, pytest-cov, ruff, mypy, bandit, pip-audit, pre-commit, types-pyyaml.
- Not used: no agent framework, LangGraph, Redis, or OCR. Versions are pinned in `uv.lock`.

## Limitations

- Synthetic data only. The scenarios and anomaly labels come from our own generator, so the
  accuracy figures show that the rules and guards behave as designed. They are not evidence of
  real-world performance.
- The thresholds are illustrative and must be checked against the current BUS-43 and campus
  procurement policy before any claim is made about UC policy.
- No real payments. Approval records a human decision only.
- Demo authentication uses static SYNTHETIC bearer tokens. This is not production identity.
- All results use the mocked LLM; the live-provider evaluation (`live_llm`) was not run.
- Dashboard screenshots and the backup demo video have to be captured by hand: there is no
  headless-browser dependency, and AppTest checks the rendered elements, not the pixels.
