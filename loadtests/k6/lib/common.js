// Shared helpers for the UniFinOps k6 scripts. SYNTHETIC data and SYNTHETIC demo identities only.
// Run these only against an isolated UniFinOps test stack you control: never a shared, public,
// university or production endpoint, and never a third-party LLM API.
import http from "k6/http";
import { check, fail, sleep } from "k6";
import { Trend, Counter, Rate } from "k6/metrics";

export const BASE_URL = (__ENV.BASE_URL || "").replace(/\/$/, "");
if (!BASE_URL) {
  fail("BASE_URL is required (for example http://api:8000 inside the compose network)");
}

// Tokens come from the environment only (SYNTHETIC demo tokens, see scripts/perf_steps.py).
function token(name) {
  const value = __ENV[name];
  if (!value) fail(`${name} is not set`);
  return value;
}

export const TOKENS = {
  ap: () => token("TOKEN_AP"), // ap_officer: WF1 upload
  da: () => token("TOKEN_DA"), // dept_admin: WF2 check
  fa: () => token("TOKEN_FA"), // finance_approver: WF3 scan, reads
  au: () => token("TOKEN_AU"), // auditor: audit trail reads
};

export function auth(tok, extra) {
  return { headers: Object.assign({ Authorization: `Bearer ${tok}` }, extra || {}) };
}

// Custom metrics. HTTP acknowledgement and end-to-end workflow time are kept separate on purpose.
export const ackMs = new Trend("workflow_ack_ms", true);
export const e2eMs = new Trend("workflow_e2e_ms", true);
export const queueWaitMs = new Trend("workflow_queue_wait_ms", true);
export const execMs = new Trend("workflow_exec_ms", true);
export const serverWorkflowMs = new Trend("workflow_server_latency_ms", true);
export const replayMs = new Trend("workflow_replay_ms", true);
export const workflowFailed = new Rate("workflow_failed");
export const rejected = new Counter("workflow_backpressure_rejections");

export function think(minS, maxS) {
  const lo = Number(minS || 0);
  const hi = Number(maxS || lo);
  if (hi > 0) sleep(lo + Math.random() * (hi - lo));
}

export function uniqueKey(prefix) {
  // __VU is 0 and __ITER is undefined in setup(); the random part keeps keys unique regardless.
  const vu = typeof __VU === "undefined" ? 0 : __VU;
  const iter = typeof __ITER === "undefined" ? "setup" : __ITER;
  return `${prefix}-${vu}-${iter}-${Date.now()}-${Math.floor(Math.random() * 1e9)}`;
}

// ---- read paths ------------------------------------------------------------------------------

const READ_TAG = (name) => ({ tags: { name } });

export function readHealth() {
  const r = http.get(`${BASE_URL}/health`, READ_TAG("GET /health"));
  check(r, { "health 200": (x) => x.status === 200 });
}

export function readMe() {
  const r = http.get(`${BASE_URL}/me`, Object.assign(auth(TOKENS.fa()), READ_TAG("GET /me")));
  check(r, { "me 200": (x) => x.status === 200 });
}

export function readRuns() {
  const r = http.get(`${BASE_URL}/runs?limit=20`, Object.assign(auth(TOKENS.fa()), READ_TAG("GET /runs")));
  check(r, { "runs 200": (x) => x.status === 200 });
  return r.status === 200 ? r.json() : [];
}

export function readApprovals() {
  const r = http.get(
    `${BASE_URL}/approvals?status=pending`,
    Object.assign(auth(TOKENS.fa()), READ_TAG("GET /approvals?status=pending")),
  );
  check(r, { "approvals 200": (x) => x.status === 200 });
}

export function readRun(id) {
  const r = http.get(`${BASE_URL}/runs/${id}`, Object.assign(auth(TOKENS.fa()), READ_TAG("GET /runs/{id}")));
  check(r, { "run 200": (x) => x.status === 200 });
}

export function readAudit(cid) {
  const r = http.get(
    `${BASE_URL}/audit/${cid}`,
    Object.assign(auth(TOKENS.au()), READ_TAG("GET /audit/{correlation_id}")),
  );
  check(r, { "audit 200": (x) => x.status === 200 });
}

// ---- workflow submission ---------------------------------------------------------------------

// Polls GET /jobs/{id} until the job is terminal; returns the final job body (queued mode only).
export function waitForJob(job, tok, timeoutS) {
  const deadline = Date.now() + 1000 * Number(timeoutS || 120);
  let body = job;
  while (Date.now() < deadline) {
    const r = http.get(`${BASE_URL}/jobs/${job.job_id}`, Object.assign(auth(tok), READ_TAG("GET /jobs/{id}")));
    if (r.status === 200) {
      body = r.json();
      if (["succeeded", "dead", "cancelled"].includes(body.status)) return body;
    }
    sleep(Number(__ENV.POLL_INTERVAL_S || 0.5));
  }
  return Object.assign({}, body, { status: "poll_timeout" });
}

// Records ack, end-to-end, queue and execution timings for one submission response.
export function recordSubmission(name, r, started, tok) {
  ackMs.add(r.timings.duration, { workflow: name });
  if (r.status === 429 || r.status === 503) {
    rejected.add(1, { workflow: name, status: String(r.status) });
    return;
  }
  if (r.status === 200) {
    // Inline execution: the HTTP response is the finished workflow.
    const body = r.json();
    e2eMs.add(Date.now() - started, { workflow: name });
    serverWorkflowMs.add(1000 * Number(body.latency_s || 0), { workflow: name });
    workflowFailed.add(false, { workflow: name });
    return;
  }
  if (r.status === 202) {
    // WAIT_FOR_JOB=0: fire-and-forget (open model), so a spike really fills the queue; the queue
    // drain is then timed from /metrics by scripts/perf_steps.py --wait-drain.
    if (__ENV.WAIT_FOR_JOB === "0") return;
    const job = waitForJob(r.json(), tok, __ENV.JOB_TIMEOUT_S);
    e2eMs.add(Date.now() - started, { workflow: name });
    if (job.queue_wait_s != null) queueWaitMs.add(1000 * job.queue_wait_s, { workflow: name });
    if (job.execution_s != null) execMs.add(1000 * job.execution_s, { workflow: name });
    workflowFailed.add(job.status !== "succeeded", { workflow: name });
    return;
  }
  workflowFailed.add(true, { workflow: name });
}

const PDF_DIR = __ENV.PDF_DIR || "/data/invoices_pdf";
const PDF_NAMES = (__ENV.PDF_SCENARIOS || "S01,S02,S04,S05,S08").split(",");
// open() is only allowed in the init context, so the PDFs are loaded once per VU here.
export const PDFS = PDF_NAMES.map((n) => ({ name: `${n}.pdf`, data: open(`${PDF_DIR}/${n}.pdf`, "b") }));
export const REQUISITIONS = JSON.parse(open(__ENV.REQUISITIONS_JSON || "/data/requisitions.json")).map((r) => r.id);

export function submitWf1(key) {
  const pdf = PDFS[Math.floor(Math.random() * PDFS.length)];
  const tok = TOKENS.ap();
  const started = Date.now();
  const r = http.post(
    `${BASE_URL}/wf1/invoices`,
    { file: http.file(pdf.data, pdf.name, "application/pdf") },
    Object.assign(auth(tok, { "Idempotency-Key": key }), { tags: { name: "POST /wf1/invoices" } }),
  );
  check(r, { "wf1 accepted": (x) => [200, 202, 429, 503].includes(x.status) });
  recordSubmission("WF1", r, started, tok);
  return r;
}

export function submitWf2(key) {
  const req = REQUISITIONS[Math.floor(Math.random() * REQUISITIONS.length)];
  const tok = TOKENS.da();
  const started = Date.now();
  const r = http.post(
    `${BASE_URL}/wf2/requisitions/${req}/check`,
    null,
    Object.assign(auth(tok, { "Idempotency-Key": key }), { tags: { name: "POST /wf2/requisitions/{id}/check" } }),
  );
  check(r, { "wf2 accepted": (x) => [200, 202, 429, 503].includes(x.status) });
  recordSubmission("WF2", r, started, tok);
  return r;
}

export function submitWf3(key) {
  const tok = TOKENS.fa();
  const started = Date.now();
  const r = http.post(
    `${BASE_URL}/wf3/scans`,
    null,
    Object.assign(auth(tok, { "Idempotency-Key": key }), { tags: { name: "POST /wf3/scans" } }),
  );
  check(r, { "wf3 accepted": (x) => [200, 202, 429, 503].includes(x.status) });
  recordSubmission("WF3", r, started, tok);
  return r;
}

// Seeds a few runs so the read mix has ids to fetch. Returns [{id, correlation_id}].
export function ensureRuns() {
  let runs = http.get(`${BASE_URL}/runs?limit=20`, auth(TOKENS.fa())).json();
  if (!Array.isArray(runs) || runs.length < 3) {
    for (let i = 0; i < 3; i++) submitWf2(uniqueKey("seed"));
    sleep(3);
    runs = http.get(`${BASE_URL}/runs?limit=20`, auth(TOKENS.fa())).json();
  }
  return (runs || []).map((r) => ({ id: r.id, correlation_id: r.correlation_id }));
}

// Writes the k6 summary to RESULT_FILE (inside the mounted results folder) and to stdout.
export function summaryOutputs(data) {
  const out = { stdout: textSummary(data) };
  if (__ENV.RESULT_FILE) out[__ENV.RESULT_FILE] = JSON.stringify(data, null, 1);
  return out;
}

function textSummary(data) {
  const lines = [];
  const m = data.metrics;
  const fmt = (name) => {
    const v = m[name] && m[name].values;
    if (!v) return null;
    if (v["p(95)"] !== undefined) {
      return `${name}: p50=${v.med.toFixed(1)} p90=${v["p(90)"].toFixed(1)} p95=${v["p(95)"].toFixed(1)} p99=${(v["p(99)"] || 0).toFixed(1)} max=${v.max.toFixed(1)} ms`;
    }
    if (v.rate !== undefined) return `${name}: rate=${v.rate.toFixed(4)}${v.count !== undefined ? ` count=${v.count}` : ""}`;
    return `${name}: ${JSON.stringify(v)}`;
  };
  for (const name of Object.keys(m).sort()) {
    const line = fmt(name);
    if (line) lines.push(line);
  }
  return lines.join("\n") + "\n";
}

export const SUMMARY_TREND_STATS = ["avg", "min", "med", "max", "p(90)", "p(95)", "p(99)"];
