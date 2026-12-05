// Smoke: a few VUs for a short run. Safe for CI against an ephemeral, SYNTHETIC-only test API.
// Fails on errors or failed checks; latency thresholds here are smoke limits, not rated-load SLOs.
import { group } from "k6";
import * as c from "./lib/common.js";

export const options = {
  vus: Number(__ENV.VUS || 5),
  duration: __ENV.DURATION || "30s",
  summaryTrendStats: c.SUMMARY_TREND_STATS,
  thresholds: {
    http_req_failed: ["rate<0.01"],
    checks: ["rate>0.99"],
    workflow_failed: ["rate<0.01"],
    "http_req_duration{name:GET /health}": [`p(95)<${__ENV.SMOKE_READ_P95_MS || 1000}`],
    "http_req_duration{name:GET /me}": [`p(95)<${__ENV.SMOKE_READ_P95_MS || 1000}`],
    "http_req_duration{name:GET /runs}": [`p(95)<${__ENV.SMOKE_READ_P95_MS || 1000}`],
    "http_req_duration{name:GET /approvals?status=pending}": [`p(95)<${__ENV.SMOKE_READ_P95_MS || 1000}`],
  },
};

export function setup() {
  return { runs: c.ensureRuns() };
}

export default function (data) {
  group("reads", () => {
    c.readHealth();
    c.readMe();
    c.readRuns();
    c.readApprovals();
    if (data.runs.length) {
      const run = data.runs[__ITER % data.runs.length];
      c.readRun(run.id);
    }
  });
  // One new workflow every few iterations per VU, each with a unique idempotency key.
  if (__ITER % 5 === 0) {
    const pick = (__VU + __ITER) % 3;
    if (pick === 0) c.submitWf1(c.uniqueKey("smoke-wf1"));
    else if (pick === 1) c.submitWf2(c.uniqueKey("smoke-wf2"));
    else c.submitWf3(c.uniqueKey("smoke-wf3"));
  }
  c.think(__ENV.THINK_MIN_S || 0.2, __ENV.THINK_MAX_S || 0.5);
}

export function handleSummary(data) {
  return c.summaryOutputs(data);
}
