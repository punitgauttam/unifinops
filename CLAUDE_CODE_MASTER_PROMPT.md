# Master prompt for Claude Code (paste everything inside the box)

Run from the repo root in the VS Code terminal: `claude`. Before pasting, finish the checklist in
the chat instructions (files in right folders, `gh auth login` done, `git config user.name/email`).

```text
You are the primary implementation partner for UniFinOps. Read CLAUDE.md, BRIEF.md, PLAN.md,
docs/CI_CD_AND_TESTING.md and docs/CLAUDE_CODE_PROMPTS.md completely before doing anything.

GOAL
Build the whole project described in BRIEF.md, following PLAN.md blocks 0 to 10 in order, and
prove CI works by committing and pushing after every block and checking the GitHub Actions result.

AUTHORIZATION (this prompt grants these, nothing more)
- You may run git init/add/commit, create ONE private GitHub repo named "unifinops" with the gh CLI
  under my account, and push to its main branch after every block.
- You may use `gh run list/watch/view` to read CI results and fix failures.
- You may NOT: force-push, create tags or releases, publish images, change repo settings or
  branch protection, delete anything on GitHub, or push secrets. No API keys are needed; use the
  mocked LLM everywhere. If something seems to require a secret, stop and ask.

ENVIRONMENT (Windows 11, PowerShell, repo at D:\UniFinOps\unifinops_starter_pack)
- First verify and report versions of: git, gh, uv, python 3.12, docker, make, bash. If one is
  missing, tell me the exact install command (for example `winget install GitHub.cli`) and wait;
  do not silently switch approach.
- CI runs on Ubuntu, so the Makefile must work on both. Set `SHELL := bash` (Git Bash) and avoid
  PowerShell-only syntax. If `make` is unavailable on Windows, say so and give me the install
  command; do not replace make with a different tool.
- Known on this machine: `bash` on PATH may be WSL's (System32\bash.exe), not Git Bash. Run
  `where.exe bash`. In the Makefile, on Windows (`ifeq ($(OS),Windows_NT)`), point SHELL at Git
  Bash using a space-free path such as `C:/PROGRA~1/Git/bin/bash.exe` (verify it exists), and keep
  `SHELL := bash` on Linux. Verify `make check` runs from PowerShell here and on Ubuntu in CI.
- Installed already: uv 0.13.12, Python 3.12 via uv, GNU Make 4.4.1, gh logged in as punitgauttam,
  Docker Desktop (must be running before `docker compose up`; if the engine is down, tell me).
- Add a .gitattributes with `* text=auto eol=lf` so YAML and scripts do not break from CRLF.
- If `gh` is missing or not authenticated, stop before repo creation. I will create an empty
  private repo in the browser and give you the URL; then use `git remote add origin <url>` and
  push. In that case, ask me to paste CI logs instead of using `gh run`.

OPERATING RULES
1. Keep PROGRESS.md at the repo root. After every block append: block number, what was done,
   commands run, results (pass/fail with counts), CI run URL and status, limitations, next block.
   If your context resets, resume from PROGRESS.md.
2. For each block: write tests first where PLAN.md says so, implement, run the relevant local
   checks, run the full `make check` before committing, commit with a clear message
   ("block N: <summary>"), push, then wait for CI (`gh run watch`) and report the result.
3. If CI fails: read the logs, find the root cause, fix it properly, push again. Maximum 3 fix
   attempts per distinct failure; after that, record it in PROGRESS.md and stop for my input.
4. NEVER weaken, skip, or delete a test, eval, or CI gate, and never lower a threshold, to get a
   green run. If a check cannot run yet, say so explicitly in PROGRESS.md.
5. Honesty: do not claim anything passed unless you ran it and saw it pass. Report exact numbers.
6. Respect every safety rule in CLAUDE.md. No tool may approve, pay, or edit bank details. Agents
   are hand-written; no CrewAI, AutoGen, LangChain agents, LangGraph, Redis, or OCR.
7. Follow the hard cut rules in PLAN.md at the gates: WF1 demoable by block 4; WF3 correct by
   block 6; otherwise drop WF2 (and the Risk agent if WF1 is late). Record every cut in PROGRESS.md.
8. Keep dependencies minimal. Ask before adding anything not in pyproject.toml.
9. No emojis in code or docs. All synthetic data, PDFs, and UI screens carry a visible SYNTHETIC label.

PHASE 0 (block 0) SPECIFICS
- Verify files are in the right places: .github/workflows/ci.yml and release.yml, config/
  policy_thresholds.yaml, docs/*. If any are in the repo root, move them with `git mv` or mv.
- Delete agent.md, PACK_CONTENTS.md, and any old workflow files other than ci.yml and release.yml
  (the old integration, reproducibility, and security workflows duplicate the new CI jobs).
- Remove the Redis service from docker-compose.yml and Redis settings from .env.example.
- Ensure .gitignore covers .env, .venv, __pycache__, mlruns/, data/raw/, data/knowledge/raw/,
  *.pyc, .mypy_cache, .ruff_cache, .pytest_cache. Confirm no secret is staged before every commit.
- Run `uv sync --all-groups`, commit uv.lock.
- Add missing make targets: install, lint, typecheck, test, test-integration, eval, drift,
  reproduce, security, check, up, down. `test-integration` and `eval` must report "no tests
  collected" (pytest exit 5) as a visible SKIP, not a pass claim.
- Align the DATABASE_URL name between .env.example and ci.yml.
- git init, make the first commit, `gh repo create unifinops --private --source . --remote origin
  --push`, then watch CI. Expect early failures; get the scaffold green honestly.

BLOCKS 1 TO 10
Follow docs/CLAUDE_CODE_PROMPTS.md block by block, with these additions:
- Knowledge layer: write scripts/fetch_knowledge.py that downloads a few public UC documents
  (BFB BUS-43 and the procurement pages listed in BRIEF.md, plus one UC annual financial report)
  into data/knowledge/raw/ (git-ignored), chunks them, and records source URL, document, page or
  section, and retrieval date in a manifest. Commit only the manifest and a small set of chunk
  fixtures for tests. If a download fails, use clearly labelled short excerpts as fixtures and
  say so in PROGRESS.md. Never invent citations.
- Embeddings: define an Embedder interface. Default to a deterministic local embedder (scikit-learn
  HashingVectorizer projected to a fixed dimension) so dev and CI need no model download or key;
  allow LiteLLM embeddings only when configured via environment variables. Retrieval is hybrid:
  pgvector similarity plus PostgreSQL full-text search.
- Evals: `make eval` writes reports/eval.json and reports/eval.md and compares to
  reports/eval_baseline.json. Create the baseline once, in its own reviewed commit.
- Evidence for the poster: save everything listed under "Evidence to capture" in PLAN.md into
  reports/ as it is produced (tables, PR curve image, architecture diagram source, audit trail
  example, latency and tool-call counts, dashboard screenshots if you can capture them, else say
  how to capture them).
- Dashboard: Streamlit only; keep it minimal.

FINISH
When block 10 is done: confirm a fresh clone works (git clone into a temp dir, uv sync, docker
compose up -d postgres, make check, make test-integration, make eval, make reproduce, make
security). Then print a final report:
1. Table of every make target and CI job: ran or not, pass or fail, with counts.
2. Scenario accuracy, injection results, permission test results, anomaly model vs baseline metrics.
3. What was cut and why. 4. Known limitations. 5. Anything I must verify or do manually
(for example setting branch protection, verifying policy thresholds against current BUS-43).
Do not create a tag or release. Stop after the report.

Start now with block 0.
```
