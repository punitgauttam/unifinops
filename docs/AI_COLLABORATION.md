# AI-Assisted Development Workflow

## Roles

### ChatGPT — primary implementation partner

Use ChatGPT for architecture decisions, complete file generation, scoped code modules, schema design, tests, documentation, error interpretation, and targeted patches. Ask for exact file paths and complete replacement files or unified diffs. Keep the implementation aligned with `BRIEF.md` and `AGENTS.md`.

### User — project owner and integrator

The user owns requirements, runs commands, reviews changes, applies file updates, controls API credentials, and decides when to use Codex. The user must retain control of Git operations, commits, tags, pushes, and deployments.

### Codex — limited-budget reviewer and diagnostician

Use Codex when its repository-wide context or terminal access provides clear additional value:

1. A short initial repository audit after the scaffold is placed in the working tree.
2. A difficult failure that remains unresolved after inspecting the exact traceback and running the documented local command.
3. A focused integration/security review before the project freeze.

Do not spend Codex usage on routine boilerplate, simple single-file generation, README edits, or questions that can be answered from a pasted error and the relevant files.

## Recommended loop

1. User describes one bounded feature or shares the exact error.
2. ChatGPT proposes the smallest change and supplies complete file contents or a patch.
3. User applies the change and runs the specified commands.
4. If it passes, update the engineering log and move on.
5. If it fails, share the full command, traceback, environment details, and affected files with ChatGPT.
6. Use Codex only if the problem requires repository-wide inspection, independent review, or difficult debugging.
7. Codex should report root cause and a minimal fix; it should not perform broad rewrites by default.
8. User applies/approves the change, reruns checks, and reports the result.

## Evidence to share when debugging

- Exact command and working directory.
- Full traceback/error output, with secrets redacted.
- `git status --short` and relevant diff when useful.
- Python and uv versions.
- Relevant environment variable names (never their secret values).
- Expected versus actual behavior.

## Codex budget discipline

Prefer one focused request with a clear scope and required checks over a long open-ended task. Ask Codex to inspect first and report, then authorize a patch only if required. Avoid asking it to reimplement the full project or repeatedly summarize the entire repository.
