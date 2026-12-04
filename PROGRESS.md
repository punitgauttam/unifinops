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
