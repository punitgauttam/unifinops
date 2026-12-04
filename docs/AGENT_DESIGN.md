# Agent design

Six hand-written runtime agents share one bounded loop in `agents/base.py`. No agent framework
(CrewAI, AutoGen, LangChain agents, LangGraph) is used. LiteLLM is only a provider adapter.

## Loop contract

1. System prompt = safety preamble + agent `prompt.md` + JSON schema of the output model.
2. Task data and every tool result are wrapped in `<untrusted_data>` tags.
3. Only tools that are both registered and in the agent's allowlist are offered and executed.
   Anything else is rejected, audited (`tool_call_rejected`), reported to the model, and counted
   against the tool-call budget.
4. Tool arguments are validated by the tool's Pydantic model before execution.
5. Iteration and tool-call budgets stop the loop (`budget_exhausted`).
6. Final output must validate against the agent's Pydantic model; at most 2 retries.
7. Every LLM-driven event is audited with model version, prompt SHA-256, and config SHA-256.

## Agents

| Agent | Allowlist | Budgets (iterations / tool calls) |
|---|---|---|
| Intake (invoice, WF1) | parse_pdf_text, validate_invoice_schema, get_requisition | 5 / 4 |
| Intake (requisition, WF2) | get_requisition | 3 / 2 |
| Reconciliation | get_vendor, get_po, get_grn, find_duplicates, run_three_way_match | 6 / 8 |
| Policy | search_policy, check_bid_threshold, check_split_purchase, check_fund_restriction | 6 / 8 |
| Budget Analyst | get_fund, get_budget_position, get_fund_variance, get_fund_spend_breakdown | 5 / 4 |
| Risk Review | get_invoice_risk_score, get_fund_anomalies | 3 / 2 |
| Briefing | create_approval_request (pending request only) | 3 / 2 |

Matching and duplicate tools run on the workflow's validated invoice record, not on numbers the
model passes. `create_approval_request` takes its recommendation and required role from the
deterministic workflow context; the model cannot set them.

## Mocked LLM

`agents/mock_policies.py` holds deterministic cooperative behaviours used by CI, evals, and the
offline demo. Live providers are opt-in (`LLM_MODE=live`, `LLM_MODEL=...`) and never used in CI.
