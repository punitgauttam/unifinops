// Approvals, knowledge retrieval and dashboard reads, with real approval decisions.
// SYNTHETIC data only; run against an isolated UniFinOps stack you control.
//   35% list pending approvals (one page)  15% open one approval packet
//   10% decide one pending finance_approver request (approve when the deterministic recommendation
//       is ready_for_human_review, otherwise reject); 409 = another VU decided it first (expected)
//   20% knowledge search (hybrid pgvector + full-text retrieval)
//   10% dashboard summary (/ops/summary)    10% run detail
import http from "k6/http";
import { check } from "k6";
import * as c from "./lib/common.js";

const QUERIES = ["competitive bidding threshold", "sole source justification", "federal award cost principles",
  "purchase order goods receipt match", "approval authority delegation", "restricted fund expense"];
const DECISION_OK = http.expectedStatuses(200, 409);

export const options = {
  vus: Number(__ENV.VUS || 10),
  duration: __ENV.DURATION || "30s",
  summaryTrendStats: c.SUMMARY_TREND_STATS,
  thresholds: {
    http_req_failed: ["rate<0.001"],
    "http_req_duration{name:GET /approvals?status=pending&limit=50}": ["p(95)<300", "p(99)<1000"],
    "http_req_duration{name:GET /knowledge/search}": ["p(95)<300", "p(99)<1000"],
    "http_req_duration{name:GET /ops/summary}": ["p(95)<300", "p(99)<1000"],
  },
};

export function setup() {
  return { runs: c.ensureRuns() };
}

function pending(limit) {
  const r = http.get(`${c.BASE_URL}/approvals?status=pending&limit=${limit}`,
    Object.assign(c.auth(c.TOKENS.fa()), { tags: { name: `GET /approvals?status=pending&limit=${limit}` } }));
  check(r, { "approvals 200": (x) => x.status === 200 });
  return r.status === 200 ? r.json() : [];
}

export default function (data) {
  const p = Math.random();
  if (p < 0.35) {
    pending(50);
  } else if (p < 0.5) {
    const rows = pending(20);
    if (rows.length) {
      const a = rows[Math.floor(Math.random() * rows.length)];
      const r = http.get(`${c.BASE_URL}/approvals/${a.id}`,
        Object.assign(c.auth(c.TOKENS.fa()), { tags: { name: "GET /approvals/{id}" } }));
      check(r, { "approval 200": (x) => x.status === 200 });
    }
  } else if (p < 0.6) {
    const mine = pending(20).filter((a) => a.required_role === "finance_approver" && !a.packet.assigned_user_id);
    if (mine.length) {
      const a = mine[Math.floor(Math.random() * mine.length)];
      const decision = a.recommendation === "ready_for_human_review" ? "approve" : "reject";
      const r = http.post(`${c.BASE_URL}/approvals/${a.id}/decision`,
        JSON.stringify({ decision, note: "k6 load test (SYNTHETIC)" }),
        Object.assign(c.auth(c.TOKENS.fa(), { "Content-Type": "application/json" }),
          { tags: { name: "POST /approvals/{id}/decision" }, responseCallback: DECISION_OK }));
      check(r, { "decision 200 or 409": (x) => x.status === 200 || x.status === 409 });
    }
  } else if (p < 0.8) {
    const q = QUERIES[Math.floor(Math.random() * QUERIES.length)];
    const r = http.get(`${c.BASE_URL}/knowledge/search?q=${encodeURIComponent(q)}&k=5`,
      Object.assign(c.auth(c.TOKENS.au()), { tags: { name: "GET /knowledge/search" } }));
    check(r, { "knowledge 200": (x) => x.status === 200 && x.json("hits").length > 0 });
  } else if (p < 0.9) {
    const r = http.get(`${c.BASE_URL}/ops/summary`,
      Object.assign(c.auth(c.TOKENS.au()), { tags: { name: "GET /ops/summary" } }));
    check(r, { "summary 200": (x) => x.status === 200 });
  } else {
    c.readRun(data.runs[(__VU + __ITER) % data.runs.length].id);
  }
  c.think(__ENV.THINK_MIN_S || 0, __ENV.THINK_MAX_S || 0);
}

export function handleSummary(data) {
  return c.summaryOutputs(data);
}
