// Capacity profiles for an isolated, provisioned STAGING stack with a separate load generator.
// NOT for a laptop, a shared service, or any public/production endpoint. Requires
// CONFIRM_ISOLATED_STAGING=yes. Results from these profiles are NOT VERIFIED until actually run.
//
// PROFILE=1k|5k|10k sets the concurrent virtual users (VUs). Each VU is a reviewer session with
// think time THINK_MIN_S..THINK_MAX_S (default 10-30 s), so 5,000 VUs is about 250 requests/s and
// 10,000 VUs about 500 requests/s for the read mix, plus SUBMIT_SHARE of iterations that submit a
// workflow. EXECUTOR=arrival instead holds an explicit request rate (RATE iterations/s) with a
// pre-allocated VU pool, so the offered load does not drop when the system slows down.
import { fail } from "k6";
import * as c from "./lib/common.js";

if (__ENV.CONFIRM_ISOLATED_STAGING !== "yes") {
  fail("capacity.js runs only against an isolated staging stack: set CONFIRM_ISOLATED_STAGING=yes");
}
const PROFILES = { "1k": 1000, "5k": 5000, "10k": 10000 };
const VUS = Number(__ENV.VUS || PROFILES[__ENV.PROFILE || "1k"]);
const SUBMIT_SHARE = Number(__ENV.SUBMIT_SHARE || 0.02);

const scenario = (__ENV.EXECUTOR || "vus") === "arrival"
  ? {
      executor: "constant-arrival-rate",
      rate: Number(__ENV.RATE || 250),
      timeUnit: "1s",
      duration: __ENV.HOLD || "10m",
      preAllocatedVUs: Number(__ENV.PREALLOCATED_VUS || 500),
      maxVUs: Number(__ENV.MAX_VUS || VUS),
    }
  : {
      executor: "ramping-vus",
      startVUs: 0,
      stages: [
        { duration: __ENV.RAMP || "5m", target: VUS },
        { duration: __ENV.HOLD || "10m", target: VUS },
        { duration: __ENV.RAMP_DOWN || "2m", target: 0 },
      ],
      gracefulRampDown: "60s",
    };

export const options = {
  summaryTrendStats: c.SUMMARY_TREND_STATS,
  scenarios: { capacity: scenario },
  thresholds: {
    http_req_failed: ["rate<0.001"],
    "http_req_duration{name:GET /me}": ["p(95)<300", "p(99)<1000"],
    "http_req_duration{name:GET /runs}": ["p(95)<300", "p(99)<1000"],
    "http_req_duration{name:GET /approvals?status=pending}": ["p(95)<300", "p(99)<1000"],
    "http_req_duration{name:GET /runs/{id}}": ["p(95)<300", "p(99)<1000"],
    workflow_ack_ms: ["p(95)<500", "p(99)<1500"],
  },
};

export function setup() {
  return { runs: c.ensureRuns() };
}

export default function (data) {
  if (Math.random() < SUBMIT_SHARE) {
    const pick = Math.random();
    if (pick < 0.5) c.submitWf1(c.uniqueKey("cap-wf1"));
    else if (pick < 0.85) c.submitWf2(c.uniqueKey("cap-wf2"));
    else c.submitWf3(c.uniqueKey("cap-wf3"));
  } else {
    const run = data.runs[(__VU + __ITER) % data.runs.length];
    const pick = __ITER % 5;
    if (pick === 0) c.readMe();
    else if (pick === 1) c.readRuns();
    else if (pick === 2) c.readApprovals();
    else if (pick === 3) c.readRun(run.id);
    else c.readAudit(run.correlation_id);
  }
  if ((__ENV.EXECUTOR || "vus") !== "arrival") c.think(__ENV.THINK_MIN_S || 10, __ENV.THINK_MAX_S || 30);
}

export function handleSummary(data) {
  return c.summaryOutputs(data);
}
