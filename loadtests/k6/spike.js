// Spike: normal load -> burst over RAMP -> HOLD -> ramp down -> RECOVERY at normal load.
// Defaults are laptop-safe (peak 100 VUs). The staging profile (PEAK_VUS=5000, or 10000) is for an
// isolated, provisioned staging stack with a separate load generator only (see
// docs/PERFORMANCE_AND_SCALING.md); it must not be run against a laptop or any public endpoint.
import { fail } from "k6";
import * as c from "./lib/common.js";

const BASE = Number(__ENV.BASE_VUS || 10);
const PEAK = Number(__ENV.PEAK_VUS || 100);
if (PEAK > 500 && __ENV.CONFIRM_ISOLATED_STAGING !== "yes") {
  fail("PEAK_VUS above 500 needs CONFIRM_ISOLATED_STAGING=yes (isolated staging stack only)");
}
const SUBMIT_SHARE = Number(__ENV.SUBMIT_SHARE || 0.05); // share of iterations that submit work

export const options = {
  summaryTrendStats: c.SUMMARY_TREND_STATS,
  scenarios: {
    spike: {
      executor: "ramping-vus",
      startVUs: BASE,
      stages: [
        { duration: __ENV.WARM || "30s", target: BASE },
        { duration: __ENV.RAMP || "60s", target: PEAK },
        { duration: __ENV.HOLD || "120s", target: PEAK },
        { duration: __ENV.RAMP_DOWN || "30s", target: BASE },
        { duration: __ENV.RECOVERY || "60s", target: BASE },
      ],
      gracefulRampDown: "30s",
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.001"],
    "http_req_duration{name:GET /runs}": [`p(95)<${__ENV.SLO_READ_P95_MS || 300}`],
    "http_req_duration{name:GET /me}": [`p(95)<${__ENV.SLO_READ_P95_MS || 300}`],
    workflow_ack_ms: [`p(95)<${__ENV.SLO_ACK_P95_MS || 500}`],
  },
};

export function setup() {
  return { runs: c.ensureRuns() };
}

export default function (data) {
  if (Math.random() < SUBMIT_SHARE) {
    const pick = Math.random();
    if (pick < 0.5) c.submitWf1(c.uniqueKey("spike-wf1"));
    else if (pick < 0.85) c.submitWf2(c.uniqueKey("spike-wf2"));
    else c.submitWf3(c.uniqueKey("spike-wf3"));
  } else {
    const run = data.runs[(__VU + __ITER) % data.runs.length];
    const pick = __ITER % 4;
    if (pick === 0) c.readMe();
    else if (pick === 1) c.readRuns();
    else if (pick === 2) c.readApprovals();
    else c.readRun(run.id);
  }
  c.think(__ENV.THINK_MIN_S || 1, __ENV.THINK_MAX_S || 3);
}

export function handleSummary(data) {
  return c.summaryOutputs(data);
}
