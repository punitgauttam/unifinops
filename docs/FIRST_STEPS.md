# First Steps — Getting the Starter Pack Running

## 1. Extract and open

Extract the ZIP, open the `unifinops_starter_pack` folder in VS Code, and confirm that `AGENTS.md`, `BRIEF.md`, and `README.md` are at the repository root.

## 2. Check tools

From WSL/Linux terminal:

```bash
python --version   # Python 3.12.x
uv --version       # uv 0.10.x for this starter config
docker --version
docker compose version
```

If the installed uv version is outside the range in `pyproject.toml`, either install the pinned compatible release or deliberately update the `required-version`, Dockerfile, and GitHub Actions setup together.

## 3. Create the lockfile and install

```bash
bash scripts/bootstrap.sh
```

This requires package-registry access. It creates `uv.lock`; keep it with `pyproject.toml` in version control. The archive does not contain a fabricated lockfile.

## 4. Start local services and smoke-test

```bash
cp .env.example .env
make up
make api
```

In a second terminal:

```bash
make ui
```

Open `http://127.0.0.1:8000/health` to check the API. Then run:

```bash
make check
make test-integration
make reproduce
```

`make test-integration` expects local PostgreSQL (pgvector) to be running. Stop them with `make down`.

## 5. First GitHub push

Create the remote repository yourself, review the files, generate and include `uv.lock`, then push using your normal Git workflow. Do not enable release publishing or create a version tag until you intentionally want a container release. The release workflow publishes to GHCR when a `v*` tag is pushed.

## 6. First Codex task

Use the read-only initial repository-audit prompt in [`CODEX_PROMPTS.md`](CODEX_PROMPTS.md). Ask Codex to inspect and report; do not ask it to rewrite the project.
