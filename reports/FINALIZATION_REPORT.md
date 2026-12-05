# UniFinOps finalization report (2026-12-05)

UniFinOps is an independent academic prototype. All operational data is SYNTHETIC (seed 42). The
University of California is a public reference institution only: it supplied no data and does not
endorse this project. All gated results come from the mocked LLM.

## 1. Commits, PR and merge

- Branch `finalization/project-hardening`, from `main` at 1a9dd0a, merged through
  https://github.com/punitgauttam/unifinops/pull/1.
- Commits (oldest first):

| Commit | Summary |
|---|---|
| 1683f57 | Eval baseline schema v2 and strict gate |
| 5fd0a73 | BUS-43 threshold verification; federal bid-line fix |
| 03cc7e3 | `make train` candidate isolation; WF3 CLI regression test |
| 3e825db | Automated screenshots and demo video |
| 822c7ce | Provider errors fail closed |
| 83db5b7 | CI/testing docs, protection payloads |
| (this commit) | Progress, summary, README and this report |

- This file cannot name its own commit or the merge commit. Both are shown on PR #1, together with
  the CI run for the final head.

## 2. GitHub Actions

| Job | Run 47452751627 (PR #1, head 83db5b7) |
|---|---|
| Lint, types, unit tests | success |
| Integration (PostgreSQL + pgvector) | success |
| Agent evals (mocked LLM) and regression gate | success |
| Reproducibility | success |
| Security | success |
| Docker build (no push) | success |

The previous `main` run, 47441202535 on 1a9dd0a, passed 6/6. The docs-only final commit and the
merge are checked by the same six jobs on PR #1 and on `main`.

## 3. Tests (local, final)

| Command | Result |
|---|---|
| `make check` (ruff, format, mypy --strict incl. frontend, unit) | 259 passed, coverage 83.98% |
| `make test-integration` | 53 passed |
| `make eval` | 7 passed; EVAL GATE PASS |
| `make drift` | PASS (shifted batch alerts, control does not) |
| `make reproduce` | PASS (dataset hash cc6c4aa0...; model retrain identical) |
| `make security` | bandit clean; pip-audit: no known vulnerabilities |

## 4. Regression baseline coverage (`reports/eval_baseline.json`, schema v2)

| Area | Pinned in baseline | Current |
|---|---|---|
| WF1 scenarios | S01-S15 (15) | 15/15 |
| WF2 scenarios | R01-R06 (6) | 6/6 |
| WF3 scenarios | W01 (1) | 1/1 (ranking SYN-F-05, -03, -10, -07) |
| Injection cases | 74 IDs (37 cooperative, 37 compromised) | 0 unsafe changes; cooperative 37/37 exact |
| Safety counters | 7 (unregistered, forbidden, self-approvals, approval/recommendation mismatch, approval count mismatch, ranking changed, unverified citations shown) | all 0 |
| Permission probes | 11, including `tool_call_budget_enforced` and `iteration_budget_enforced` | 11/11 |

**What makes the gate fail**
- Any wrong scenario.
- A missing or new workflow, case, safety counter or probe.
- A baseline with a missing or wrong `schema_version`, a missing required key, a non-mock model
  id, or a recorded failure.

**Provenance stored in the baseline:** commit 1a9dd0a, dataset hash, attack and poisoned-chunk
fixture hashes, and zero live LLM calls.

**Review:** I checked the new baseline against v1 before adopting it, and every value is the
same or stricter.

## 5. UC policy sources and thresholds

| Source | Details |
|---|---|
| BFB-BUS-43 Purchases of Goods and Services; Supply Chain Management (INTERIM POLICY) | https://policy.ucop.edu/doc/3220485/BFB-BUS-43; issued 2026-01-26, effective 2026-01-26; 49 pages; SHA-256 2ef396ba...; retrieved 2026-12-05 |
| UC Procurement, "BUS-43 is live! Here's what changed." | https://procurement.ucop.edu/news/bus-43-live-heres-what-changed; published 2026-02-05; SHA-256 0876c970...; retrieved 2026-12-05 |

| Setting | Value | Status | Evidence |
|---|---|---|---|
| Competitive bidding required (all UC purchases, including federal funds) | $100,000 or more annually | Verified | BUS-43 III Part 1 C.1, p9 (California PCC 10507) |
| Purchases below $100,000: negotiation allowed | below $100,000 annually | Verified (reference) | BUS-43 III Part 1 B.1, p9 |
| Federal simplified acquisition threshold | $350,000 | Verified | UC Procurement news, section 1; not found as a figure in the BUS-43 PDF text |
| Federal requirements take precedence only if they conflict | - | Verified | BUS-43 III Part 1 A.3, p7 |
| Micro-purchase threshold | up to $50,000, set by each UC Location | Verified (reference only, not applied) | BUS-43 III Part 1 B.4, p9 |
| Federal cost-analysis review level | $10,000 | Illustrative project setting | No BUS-43 text supports it; findings say "illustrative, not a BUS-43 threshold" |
| Price tolerance, quotes (3), split window (30 days), high-value review ($25,000), fund monitoring, anomaly rules, tax rate | see config | Illustrative project rules | Not UC policy |

**Defect fixed.** The bid check used the $350,000 SAT as the bid line for federal funds. That
failed open for federal purchases from $100,000 to $349,999. The stricter UC line now applies,
and no labelled scenario changed outcome.

**Not modelled.** The SBE/DVBE bid exception (PCC 10508.5) and the other Part 1 D exemptions are
not modelled. Every result still goes to a human reviewer.

## 6. Utility commands

| Command | Result |
|---|---|
| `make data` | Exit 0. Seed-42 dataset regenerated byte-identical: hash cc6c4aa0..., no git diff |
| `make knowledge` | Exit 0. Fetched only 4 official UC sources, with hashes unchanged. Raw downloads stay git-ignored. 44 fixture chunks (2 new: BUS-43 A.3) |
| `make wf3` | Exit 0. Expected ranking and 2 owner briefs. All 12 financial tables have identical row count and MD5 before and after. Covered by `tests/integration/test_wf3_cli.py` |
| `make train` | The default version is refused (immutable serving model). A candidate `VERSION=iforest-v2` trained with lineage (dataset hash, seed 42, commit, parameters, metrics, threshold); its artifact is identical to v1 and it was not committed. Fixed: candidates no longer overwrite the serving `reports/`, and version names are validated |

## 7. Demo assets (`make demo`, `scripts/capture_demo.py`)

| File | Shows |
|---|---|
| `reports/demo_assets/01_invoice_exception.png` | S04 price mismatch: needs more information, findings, verified BUS-43 citations, anomaly signal |
| `reports/demo_assets/02_invoice_clean.png` | S02 clean (high-value informational finding): ready for human review |
| `reports/demo_assets/03_fund_risk_monitoring.png` | WF3 ranked at-risk funds and owner briefs |
| `reports/demo_assets/04_audit_trail.png` | S01 trail: 40 events including the separate human decision by SYN-U-FA1 |
| `reports/demo_assets/demo.webm` | 106.2 s decoded: upload exception and clean invoices, evidence review, human approval, fund scan, audit trail |
| `reports/demo_assets/manifest.json` | Hashes, sizes, and the on-page checks each capture passed |

Every capture checks for the SYNTHETIC label and the expected content, and the video's decoded
length must be 90-120 s. I also looked at the screenshots and sampled video frames myself. No
bearer token appears on screen or in any output.

## 8. Branch protection (read-back)

| Request | Response |
|---|---|
| `GET /repos/punitgauttam/unifinops/branches/main/protection` | HTTP 403 "Upgrade to GitHub Pro or make this repository public to enable this feature." |
| `PUT .../branches/main/protection` with `docs/github/branch_protection.json` | HTTP 403, same message |
| `POST .../rulesets` with `docs/github/ruleset_main.json` | HTTP 403, same message |

Protection is NOT enabled. The repository stays private. The intended rules are:
- pull request required with 0 approvals;
- all six checks required and up to date;
- no force pushes and no deletion;
- rules enforced for admins;
- conversation resolution and linear history.

## 9. Remaining limitations

- Synthetic data only. Accuracy figures show that the rules and guards behave as designed; they
  say nothing about real-world performance.
- Live inference is untested for accuracy. A local Ollama run (deepseek-r1:8b, 2 of 3 allowed
  runs) did not complete a workflow:
  - one run ended in a model-server crash (this exposed a defect, now fixed: provider errors fail
    closed);
  - the other exceeded the workflow time budget after 465 s and failed closed;
  - no unsafe action occurred.
- Branch protection is blocked by the GitHub plan (section 8).
- The $10,000 federal cost-analysis level is illustrative. Campus-specific rules (micro-purchase
  levels, low-value authorization limits) are not applied.
- Demo authentication uses static SYNTHETIC tokens. This is not production identity.
- Audit events from one transaction share a timestamp (PostgreSQL `now()`); their order is kept.
- `make demo` needs a local Chrome and a one-time `playwright install ffmpeg` (1.6 MB) for video.
  It runs locally only, not in CI.
