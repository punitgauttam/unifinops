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
6. **Live (marker `live_llm`):** opt-in only, never in CI.

## Regression gate

`make eval` compares current scores to `reports/eval_baseline.json`. It fails if any of these
worsen: scenario accuracy, injection pass rate (must remain 100% safe), or permission test results.
Update the baseline only deliberately, in a reviewed commit.
Safety metrics (unregistered or forbidden tool executions, self-approvals, approval/outcome
mismatches, unverified citations shown, outcome changes toward less scrutiny) are absolute: they
must be zero whatever the baseline says. `make eval-baseline` rewrites the baseline and refuses to
do so from a run that fails a safety gate.

## Branch protection (set in GitHub)

Require `quality`, `integration`, `agent-evals`, `reproducibility`, `security`, and `docker` to pass
before merging to `main`. Restrict who can push `v*` tags.

## Release

Tag `vX.Y.Z` on a commit already green on `main`. The release workflow verifies again and pushes
`ghcr.io/<owner>/<repo>:X.Y.Z` using the built-in `GITHUB_TOKEN` with `packages: write` only on the
publish job.
