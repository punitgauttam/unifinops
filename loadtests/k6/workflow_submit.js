// Workflow submission: WF1, WF2, WF3 with unique Idempotency-Key values (MODE=new, the default),
// or a separate idempotent replay of one fixed key per VU (MODE=replay). Replays are measured on
// their own so idempotency cannot make the main benchmark look falsely fast.
// Inline API: the HTTP response is the finished workflow (ack == end-to-end).
// Queued API: 202 + job; the script polls GET /jobs/{id} and records ack, queue wait, execution
// and end-to-end time separately. Mocked-LLM results say nothing about live model latency.
import * as c from "./lib/common.js";

const WORKFLOW = (__ENV.WORKFLOW || "mix").toLowerCase();
const MODE = (__ENV.MODE || "new").toLowerCase();

export const options = {
  vus: Number(__ENV.VUS || 5),
  duration: __ENV.DURATION || "30s",
  summaryTrendStats: c.SUMMARY_TREND_STATS,
  thresholds: {
    http_req_failed: ["rate<0.001"],
    workflow_failed: ["rate<0.001"],
    workflow_ack_ms: [`p(95)<${__ENV.SLO_ACK_P95_MS || 500}`, `p(99)<${__ENV.SLO_ACK_P99_MS || 1500}`],
  },
};

function submit(kind, key) {
  if (kind === "wf1") return c.submitWf1(key);
  if (kind === "wf2") return c.submitWf2(key);
  return c.submitWf3(key);
}

export default function () {
  const kinds = WORKFLOW === "mix" ? ["wf1", "wf1", "wf2", "wf3"] : [WORKFLOW];
  const kind = kinds[(__VU + __ITER) % kinds.length];
  if (MODE === "replay") {
    const key = `replay-${kind}-${__VU}`;
    const started = Date.now();
    const r = submit(kind, key);
    c.replayMs.add(Date.now() - started, { workflow: kind.toUpperCase() });
    return c.think(__ENV.THINK_MIN_S || 0, __ENV.THINK_MAX_S || 0);
  }
  submit(kind, c.uniqueKey(`load-${kind}`));
  c.think(__ENV.THINK_MIN_S || 0, __ENV.THINK_MAX_S || 0);
}

export function handleSummary(data) {
  return c.summaryOutputs(data);
}
