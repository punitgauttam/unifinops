// Read-heavy dashboard mix: /health, /me, /runs, /approvals, /runs/{id}, /audit/{correlation_id}.
// VUS and DURATION are set per step by scripts/perf_steps.py (stepped load).
import * as c from "./lib/common.js";

const SLO_READ_P95 = __ENV.SLO_READ_P95_MS || 300;
const SLO_READ_P99 = __ENV.SLO_READ_P99_MS || 1000;
const reads = ["GET /health", "GET /me", "GET /runs", "GET /approvals?status=pending", "GET /runs/{id}", "GET /audit/{correlation_id}"];

export const options = {
  vus: Number(__ENV.VUS || 10),
  duration: __ENV.DURATION || "30s",
  summaryTrendStats: c.SUMMARY_TREND_STATS,
  thresholds: Object.assign(
    { http_req_failed: ["rate<0.001"] },
    ...reads.map((n) => ({ [`http_req_duration{name:${n}}`]: [`p(95)<${SLO_READ_P95}`, `p(99)<${SLO_READ_P99}`] })),
  ),
};

export function setup() {
  return { runs: c.ensureRuns() };
}

export default function (data) {
  const run = data.runs[(__VU + __ITER) % data.runs.length];
  switch (__ITER % 6) {
    case 0: c.readHealth(); break;
    case 1: c.readMe(); break;
    case 2: c.readRuns(); break;
    case 3: c.readApprovals(); break;
    case 4: c.readRun(run.id); break;
    default: c.readAudit(run.correlation_id);
  }
  c.think(__ENV.THINK_MIN_S || 0, __ENV.THINK_MAX_S || 0);
}

export function handleSummary(data) {
  return c.summaryOutputs(data);
}
