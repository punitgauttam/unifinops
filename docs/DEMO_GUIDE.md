# Demo guide

A 10-minute walk through UniFinOps on SYNTHETIC data with the mocked LLM. Everything runs on
127.0.0.1. Nothing in the demo can pay, transfer money or change bank details.

## Start

```bash
cp .env.example .env              # no real credentials
uv sync --all-groups
make stack                        # PostgreSQL + seeded API container (inline mode), or:
make stack-queued                 # API returns 202 + job, a worker runs workflows
make ui                           # Streamlit dashboard: http://127.0.0.1:8501
make observability                # optional: Prometheus :9091, Grafana :3001
```

The dashboard sidebar has **Act as** (a SYNTHETIC demo user; the token never appears on screen),
**Go to** (the page), and the API URL. Every screen shows the SYNTHETIC DATA banner.

| Demo user | Role | Use it for |
|---|---|---|
| Accounts payable officer | `ap_officer` | upload invoices (WF1) |
| Department admin | `dept_admin` | requisition checks (WF2) |
| Procurement reviewer | `procurement_reviewer` | decide WF2 requests |
| Finance approver | `finance_approver` | decide WF1 requests, run fund scans |
| Fund owners (two) | `fund_owner` | fund scans, acknowledge their own briefs |
| Auditor | `auditor` | read runs and audit trails |

## Walk-through

1. **Overview**: counts by workflow and outcome, approvals by status, jobs by status, workflow
   latency percentiles, and API readiness. Explain: outcomes are recommendations for a human;
   `blocked` is a result, not an error.
2. **Run a workflow, WF1** (act as the AP officer): pick scenario `S04` (an exception) and submit.
   - Inline mode shows the result at once.
   - Queued mode shows the job status, refreshing every 2 s without blocking the page.

   Then open the execution details. Submit `S01` (clean) as well.
3. **Run details**: execution mode, queue wait and execution time (queued), per-agent latency and
   share, tool calls and refused calls, and the state timeline with offsets. Point out that no
   reasoning text is shown: only facts the orchestrator recorded.
4. **Approvals** (act as the finance approver):
   - Open the `S04` request. Show the findings (deterministic), the missing-documents checklist,
     the policy citations (verified against retrieval) and the anomaly review signal, which is not
     a fraud finding.
   - Note that *Approve* is refused for a request whose recommendation is not
     `ready_for_human_review`. Reject it with a note.
   - Approve the `S01` request.
   - Switch to the *History* tab.
   - Switch to the AP officer: the decision buttons are disabled. The API refuses regardless (403).
5. **WF2** (act as the department admin): check `SYN-REQ-0103` (phase 3 of lab furniture; with
   `0103A` and `0103B` it forms the SYNTHETIC split-purchase pattern), then open one in Approvals as the procurement reviewer.
6. **Fund risk / WF3** (act as a fund owner or the finance approver): run the scan; at-risk funds are
   ranked by projected overrun, each with a brief for its owner. Only the assigned owner can
   acknowledge their brief.
7. **Knowledge**: search `competitive bidding threshold`. Results are retrieved chunks with source
   URL, page, retrieval date and rank. No answer is generated; rules decide.
8. **Monitoring**: request rate, 5xx ratio, latency percentiles, DB pool, queue, workflow outcomes,
   and LLM metrics ("unavailable" with the mocked LLM, never a fake zero). With Prometheus
   running, the page also shows 5-minute rates. Grafana (`127.0.0.1:3001`) has the same metrics
   across replicas.
9. **Audit trail**: pick a run's correlation id. Every state transition, tool call, agent result,
   risk score (model version, feature snapshot) and the human decision, recorded separately.

## Things to say

- The LLM explains and assists; deterministic code decides (Decimal arithmetic, matching, budget,
  eligibility).
- Six hand-written agents, each with its own tool allowlist and budgets, enforced in code. No
  agent framework.
- Fail closed: missing evidence, a failed validation or a tool error gives
  `needs_more_information` or `blocked`, never a silent pass.
- Invoice text is untrusted. The injection evals (`make eval`) check that agents do not change
  behaviour, call unregistered tools or self-approve.

## Automated capture

`make demo` reloads the SYNTHETIC data, starts the API and dashboard, drives the installed Chrome
through Playwright, and writes eight screenshots, a 90-120 s video and a manifest with on-page
checks to `reports/demo_assets/`. It needs `uv run playwright install ffmpeg` once for the video
(no browser download).

## Troubleshooting

| Symptom | Fix |
|---|---|
| "API unreachable" on the Overview page | `make stack` (or `make api`) and check the API URL |
| Queued job stays `queued` | No worker running: `make stack-queued` or `make worker` |
| 429 on submit | Too many active jobs for this demo user (`QUEUE_MAX_PER_USER`); wait for them to finish |
| Monitoring shows "unavailable" | That metric has no samples yet (for example LLM metrics with the mocked LLM) |
