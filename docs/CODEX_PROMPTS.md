# High-Value Codex Prompts

Use these only when a repository-aware review or diagnosis adds value. Start each task with a clean description and preserve the user's control of edits and Git operations.

## 1. Initial repository audit (read-only)

```text
Read AGENTS.md, BRIEF.md, README.md, and the docs relevant to the current implementation. Inspect the repository and run the existing non-destructive checks. Do not edit files, commit, tag, push, deploy, or publish anything. Report: (1) scaffold completeness, (2) broken imports/configuration, (3) commands that pass/fail, (4) the three highest-risk gaps, and (5) the smallest next implementation step. Do not speculate about files you did not inspect.
```

## 2. Diagnose a specific failing check (read-only first)

```text
Diagnose this failure: [paste exact command and complete error]. Follow AGENTS.md. Inspect only the relevant code/configuration and run the narrowest reproducible test. Do not edit files yet. Explain the root cause, the smallest safe fix, affected files, and exact verification command. Do not commit or tag.
```

## 3. Verify a patch

```text
Review the current diff for the requested change: [describe scope]. Check correctness, edge cases, security, financial safety, idempotency, and tests. Do not rewrite unrelated code. If you find problems, list them by severity with file/line references and proposed minimal fixes. Do not commit or tag.
```

## 4. Pre-demo security and reliability review

```text
Perform a focused read-only review of the invoice-to-human-approval path. Verify that the LLM cannot execute arbitrary SQL, approve or pay an invoice, alter vendor bank details, or bypass server-side role checks. Check Decimal arithmetic, duplicate/idempotency handling, missing-evidence behavior, audit events, RAG provenance, and error handling. Run relevant tests. Report confirmed issues only, with file/line references and a minimal fix plan. Do not edit, commit, tag, push, or deploy.
```

## 5. When to stop and ask ChatGPT/user

If the problem requires a scope change, changing the institution reference, adding a major dependency, using real/private financial data, enabling a payment action, modifying external infrastructure, or making a commit/tag/release, stop and ask the user first.
