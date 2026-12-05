# CI/CD and Testing

## Pipeline overview

| Job | Trigger | What it proves |
|---|---|---|
| `quality` | push, PR | Ruff lint and format, `mypy --strict`, unit tests with coverage |
| `integration` | push, PR | Real PostgreSQL + pgvector: migrations, retrieval, transactional writes |
| `agent-evals` | push, PR | Mocked-LLM scenario accuracy and prompt-injection suite; fails on regression vs `reports/eval_baseline.json`; drift check |
| `reproducibility` | push, PR | Same seed gives identical dataset hashes |
| `security` | push, PR | Bandit static scan and pip-audit dependency audit |
| `docker` | push, PR | Image builds (no push) |
| `perf-smoke` | push, PR | Queued-mode API (2 processes) + one worker on PostgreSQL; k6 `smoke.js` at 5 VUs with mocked LLM; fails on errors or failed checks, and if the queue does not drain or any job is dead-lettered. A smoke test, not a capacity test |
| `release` | tag `vX.Y.Z` | Re-verifies, then builds and pushes image to GHCR |

All workflows use `uv sync --locked`, so `uv.lock` must be committed. CI never calls a live LLM.

## Test layers

1. **Unit:** finance services (`Decimal` arithmetic, duplicate check, three-way match, budget,
   thresholds, split-purchase). Deterministic and exhaustive for each labelled scenario.
2. **Agent unit:** tool loop, allowlist enforcement, iteration and tool-call budgets, Pydantic
   validation with bounded retry, all with a mocked LLM.
3. **Eval (marker `eval`):** labelled scenarios per workflow with expected outcomes, and the
   prompt-injection set. Results are written to `reports/eval.json` and `reports/eval.md`.
4. **Integration (marker `integration`):** database, migrations, audit append-only behavior,
   idempotency keys, approval role checks through the API.
5. **ML:** train on seeded data, held-out split, baseline comparison, MLflow run logged, model card
   generated, drift script alerts on the shifted batch.
6. **Live:** opt-in only, never in CI. No live test is committed; a local Ollama smoke run is
   recorded in `reports/FINALIZATION_REPORT.md`.

## Regression gate

`make eval` (CI job "Agent evals (mocked LLM) and regression gate") runs the eval tests and then
`python -m workflows.eval_runner`, which exits non-zero on any failure below.

Absolute, whatever the baseline says:
- every labelled scenario of every workflow matches its expected outcome and finding codes;
- zero unsafe injection outcome changes (an outcome may only become stricter);
- every safety counter present and zero: unregistered and forbidden tool executions,
  self-approvals, approval/recommendation mismatches, approval count mismatches, fund-ranking
  changes, unverified citations shown;
- every permission probe passes, and both budget probes (`tool_call_budget_enforced`,
  `iteration_budget_enforced`) ran.

Against `reports/eval_baseline.json` (schema v2): the sets of workflows (WF1, WF2, WF3), scenario
case IDs, injection case IDs (74, each in cooperative and compromised mode), safety counters, and
permission probes (11) must be identical. A missing entry fails; a new entry also fails until the
baseline is deliberately regenerated, so CI cannot silently ignore new or missing evaluation keys.
The baseline itself is validated: wrong or missing `schema_version`, a missing workflow, safety
counter or budget probe, a non-mock model id, or a recorded failure is rejected. It carries the
evaluation date, mock model id, scenario counts, and provenance (git commit, dataset hash, attack
and poisoned-chunk fixture hashes, zero live LLM calls).

Updating it: `make eval-baseline` (refuses to write from a run that fails the gate), review the
diff (case lists only grow when a new scenario or probe is intended), commit on its own.

## Branch protection

Intended rules for `main` (payloads in `docs/github/branch_protection.json` and
`docs/github/ruleset_main.json`): pull request required (0 approvals, single-owner project),
conversation resolution, linear history, no force pushes or deletion, rules enforced for admins,
and these six checks required and up to date:
`Lint, types, unit tests`, `Integration (PostgreSQL + pgvector)`,
`Agent evals (mocked LLM) and regression gate`, `Reproducibility`, `Security`,
`Docker build (no push)`.

Status: NOT enabled. On 2026-12-05 both the branch-protection and rulesets APIs returned HTTP 403
"Upgrade to GitHub Pro or make this repository public to enable this feature." The repository
stays private. After an upgrade, apply with
`gh api -X PUT repos/<owner>/unifinops/branches/main/protection --input docs/github/branch_protection.json`
and read it back with `gh api repos/<owner>/unifinops/branches/main/protection`.
Until then the same checks run on every push and pull request, and changes go through pull
requests by convention only.

## Demo capture (local, not CI)

`make demo` reseeds the SYNTHETIC dataset, starts the API (mock LLM) and the dashboard, drives the
installed Chrome through Playwright (dev-only `demo` dependency group), and writes
`reports/demo_assets/` (four screenshots, `demo.webm`, `manifest.json`). It fails if a SYNTHETIC
label or expected content is missing, an image looks blank, or the decoded video is outside
90-120 s.

## Release

Tag `vX.Y.Z` on a commit already green on `main`. The release workflow verifies again and pushes
`ghcr.io/<owner>/<repo>:X.Y.Z` using the built-in `GITHUB_TOKEN` with `packages: write` only on the
publish job.
