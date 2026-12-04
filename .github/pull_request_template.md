## Summary

<!-- What changed and why? -->

## Scope

- [ ] Invoice/document processing
- [ ] Finance rules / budget logic
- [ ] Agent / tool / harness
- [ ] RAG / policy ingestion
- [ ] ML / MLOps
- [ ] UI / API
- [ ] CI/CD / infrastructure
- [ ] Documentation

## Validation

- [ ] `uv run ruff check .`
- [ ] `uv run ruff format --check .`
- [ ] `uv run mypy backend agents workflows rag ml`
- [ ] `uv run pytest -q`
- [ ] Integration tests (when relevant)
- [ ] Reproducibility check (when relevant)
- [ ] Security check (when relevant)

## Financial safety and data

- [ ] No autonomous payment or LLM self-approval capability added
- [ ] Monetary arithmetic uses `Decimal` and deterministic services
- [ ] Authorization is enforced server-side
- [ ] Synthetic data is clearly labelled; no secrets/real private records added
- [ ] Audit trail and idempotency considered for state-changing operations

## Risks / limitations

<!-- Known risks, migrations, config changes, screenshots, follow-up work -->
