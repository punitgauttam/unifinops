"""Dashboard pages (Streamlit). Every value shown comes from the API or from /metrics; nothing is
hardcoded. The UI holds no finance logic and no authority: the API enforces roles and eligibility.
"""

from __future__ import annotations

import datetime as dt
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import streamlit as st

from frontend import ui_logic as ui
from frontend.api_client import (
    SYNTHETIC_DIR,
    ApiError,
    DashboardApi,
    DemoUser,
    packet_sections,
    prometheus_query,
)

# Empty disables the Prometheus section (no probe at all).
PROMETHEUS_URL = os.environ.get("UNIFINOPS_PROMETHEUS_URL", "http://127.0.0.1:9091").strip()
POLL_SECONDS = 2.0


# ---- shared helpers ---------------------------------------------------------------------------


def show_error(exc: ApiError) -> None:
    if exc.status == 0:
        st.warning(
            f"{exc.detail}. Start the API with `make api` (and the database with `make up db`), "
            "or the containers with `make stack`."
        )
    elif exc.status in (429, 503):
        st.warning(f"The system is busy ({exc.status}): {exc.detail}. Try again in a few seconds.")
    else:
        st.error(f"API refused ({exc.status}): {exc.detail}")


def outcome_badge(outcome: str | None) -> str:
    return ui.OUTCOME_LABEL.get(outcome or "", outcome or "-")


def go_to(page: str, **state: Any) -> None:
    """Navigates on the next run (the sidebar radio reads `_goto` before it is created)."""
    st.session_state.update(state)
    st.session_state["_goto"] = page
    st.rerun()


@st.cache_data(ttl=5, show_spinner=False)
def _summary(url: str, token: str) -> dict[str, Any]:
    return DashboardApi(url, token).ops_summary()


@st.cache_data(ttl=5, show_spinner=False)
def _runs(url: str, token: str, workflow: str | None, limit: int) -> list[dict[str, Any]]:
    return DashboardApi(url, token).recent_runs(workflow, limit)


@st.cache_data(ttl=30, show_spinner=False)
def _prometheus_up(base_url: str) -> bool:
    """Cached: a refused connection can take seconds to fail (Windows retries the connect)."""
    return bool(base_url) and prometheus_query(base_url, "up") is not None


@st.cache_data(ttl=5, show_spinner=False)
def _metrics(url: str, token: str) -> str:
    return DashboardApi(url, token).metrics_text()


@st.cache_data(ttl=300, show_spinner=False)
def _requisitions() -> list[dict[str, Any]]:
    return ui.load_requisitions(SYNTHETIC_DIR)


@st.cache_data(ttl=300, show_spinner=False)
def _scenarios() -> dict[str, str]:
    return ui.load_scenarios(SYNTHETIC_DIR)


def show_packet(packet: dict[str, Any]) -> None:
    st.caption(packet.get("notice", ""))
    sections = packet_sections(packet)
    findings = sections.pop("findings", [])
    if findings:
        st.subheader("Findings (deterministic checks and guards)")
        st.table([{"code": f["code"], "severity": f["severity"], "message": f["message"],
                   "evidence": ", ".join(f.get("evidence", []))} for f in findings])  # fmt: skip
    else:
        st.success("No findings.")
    if "checklist" in sections:
        st.subheader("Missing-documents checklist")
        st.table(sections.pop("checklist"))
    if "required_documents" in sections:
        st.subheader("Documents requested")
        for doc in sections.pop("required_documents"):
            st.write(f"- {doc}")
    if "citations" in sections:
        st.subheader("Policy citations (verified against retrieval)")
        st.table([{k: c.get(k) for k in ("chunk_id", "doc_title", "page", "source_url")}
                  for c in sections.pop("citations")])  # fmt: skip
    if "risk" in sections:
        risk = sections.pop("risk")
        st.subheader("Anomaly review signal (not a finding of fraud)")
        st.write(f"Score {risk.get('score')} (flagged: {risk.get('flagged')}), model "
                 f"{risk.get('model_version')}. {risk.get('explanation', '')}")  # fmt: skip
    if "funds" in sections:
        st.subheader("Funds in this brief")
        for fund in sections.pop("funds"):
            v = fund["variance"]
            st.markdown(f"**{fund['fund_id']}** {v['fund_name']}: projected {v['projected_total']} "
                        f"of budget {v['budget']} ({v['projected_overrun_pct']}% over), "
                        f"risk {v['risk_level']}")  # fmt: skip
            if fund.get("analysis"):
                st.write(fund["analysis"]["summary"])
            if fund.get("anomalies"):
                st.caption(f"Anomaly review: {fund['anomalies'].get('explanation', '')}")
    for name, value in sections.items():
        with st.expander(name.replace("_", " ").title()):
            st.json(value)


def show_result(result: dict[str, Any], api: DashboardApi) -> None:
    """Final output of a workflow run (WorkflowResult), with what was system-generated."""
    outcome = result.get("outcome")
    text = (
        f"**{outcome_badge(outcome)}** ({result['workflow']} {result['subject_type']} "
        f"{result['subject_id']}{', existing run reused' if result.get('reused') else ''})"
    )
    (st.success if outcome == "ready_for_human_review" else st.warning)(text)
    c1, c2, c3 = st.columns(3)
    c1.metric("Server time", ui.fmt(result.get("latency_s"), "s"))
    c2.metric("Findings", len(result.get("findings", [])))
    c3.metric("Agents run", len(result.get("agents", [])))
    st.caption(f"Run id `{result['run_id']}` | correlation id `{result['correlation_id']}` | "
               f"approval id `{result.get('approval_id') or '-'}`")  # fmt: skip
    briefing = result.get("briefing") or {}
    if briefing:
        st.markdown(f"#### Briefing: {briefing.get('headline', '')}")
        st.write(briefing.get("summary", ""))
        for step in briefing.get("next_steps", []):
            st.write(f"- {step}")
    findings = result.get("findings", [])
    if findings:
        st.markdown("#### Findings (deterministic)")
        st.table([{"code": f["code"], "severity": f["severity"], "message": f["message"]}
                  for f in findings])  # fmt: skip
    details = result.get("details") or {}
    if "checklist" in details:
        st.markdown("#### Checklist")
        st.table(details["checklist"])
    if "at_risk_ranked" in details:
        st.markdown(
            f"#### Funds at risk (ranked): {', '.join(details['at_risk_ranked']) or 'none'}"
        )
    if result.get("citations"):
        st.markdown("#### Citations")
        st.table([{k: c.get(k) for k in ("chunk_id", "doc_title", "page")}
                  for c in result["citations"]])  # fmt: skip
    if "invoice" in details:
        with st.expander("System-generated: invoice fields extracted from the PDF"):
            st.json(details["invoice"])
    if st.button("Open execution details", key=f"open-{result['run_id']}"):
        go_to("Runs", selected_run=result["run_id"])


# ---- Overview ---------------------------------------------------------------------------------


def page_overview(api: DashboardApi, url: str, user: DemoUser) -> None:
    st.header("Overview")
    with st.expander("First time here? A 3-minute demo path", expanded=False):
        st.markdown(
            "1. In the sidebar, act as **Avery Chen - ap_officer** and open **Run a workflow**.\n"
            "2. Choose *WF1 Invoice to approval*, pick scenario **S04** (price above the PO) and "
            "submit. Watch the status until the result appears.\n"
            "3. Click **Open execution details** to see the agent timeline and latency.\n"
            "4. Switch to **finance_approver** and open **Approvals** to decide the request "
            "(approving records a human decision; no payment exists).\n"
            "5. Open **Monitoring** to see the request, workflow and database metrics move."
        )
    ready = api.ready()
    if ready.get("status") == "ready":
        st.success("API ready, database reachable.")
    elif ready.get("status") == "unreachable":
        st.warning(f"API unreachable at {api.base_url} ({ready.get('database')}). Start it with "
                   "`make stack` (containers) or `make up db api`.")  # fmt: skip
        return
    else:
        st.error(f"API not ready: {ready.get('status')} ({ready.get('database')}). "
                 "Start it with `make stack` or `make api`.")  # fmt: skip
        return
    try:
        s = _summary(url, user.token)
    except ApiError as exc:
        show_error(exc)
        return
    jobs = s["jobs_by_status"]
    approvals = s["approvals_by_status"]
    outcomes = s["runs_by_outcome"]
    lat = s["workflow_latency"]
    c = st.columns(4)
    c[0].metric("Workflow runs", s["runs_total"])
    c[1].metric("Ready for review", outcomes.get("ready_for_human_review", 0))
    c[2].metric("Needs info / blocked",
                outcomes.get("needs_more_information", 0) + outcomes.get("blocked", 0))  # fmt: skip
    c[3].metric("Pending approvals", approvals.get("pending", 0))
    c = st.columns(4)
    c[0].metric("Active jobs", jobs.get("queued", 0) + jobs.get("running", 0),
                help="Queued + running (queued execution mode only)")  # fmt: skip
    c[1].metric("Failed jobs (dead)", jobs.get("dead", 0),
                help="System failures after retries; a 'blocked' outcome is not a failure.")  # fmt: skip
    c[2].metric("Workflow time, mean", ui.fmt(lat["mean_s"], "s"))
    c[3].metric("Workflow time, p95", ui.fmt(lat["p95_s"], "s"))
    st.caption(f"Execution mode: **{s['execution_mode']}**. Latency over the newest "
               f"{lat['sample']} runs. As of {s['as_of'][:19]}Z. " + " ".join(s["notes"]))  # fmt: skip
    st.subheader("Recent workflow runs")
    try:
        runs = _runs(url, user.token, None, 15)
    except ApiError as exc:
        show_error(exc)
        return
    if not runs:
        st.info("No runs yet. Start one from **Run a workflow**.")
        return
    st.dataframe([{"when (UTC)": r["created_at"][:19].replace("T", " "), "workflow": r["workflow"],
                   "subject": f"{r['subject_type']} {r['subject_id']}",
                   "outcome": outcome_badge(r["outcome"]), "state": r["state"],
                   "server time": ui.fmt(r.get("latency_s"), "s"), "run id": r["id"]}
                  for r in runs], width="stretch", hide_index=True)  # fmt: skip
    pick = st.selectbox("Open a run", [r["id"] for r in runs],
                        format_func=lambda i: next(f"{r['workflow']} {r['subject_id']} ({i[:8]})"
                                                   for r in runs if r["id"] == i))  # fmt: skip
    if st.button("Open run details"):
        go_to("Runs", selected_run=pick)


# ---- Run a workflow ---------------------------------------------------------------------------


def page_run(api: DashboardApi, user: DemoUser) -> None:
    st.header("Run a workflow")
    code = st.radio("Workflow", list(ui.WORKFLOWS), horizontal=True,
                    format_func=lambda c: f"{c} - {ui.WORKFLOWS[c].title}")  # fmt: skip
    spec = ui.WORKFLOWS[code]
    st.markdown(spec.summary)
    st.markdown(f"**Input:** {spec.input_help}  \n**Output:** {spec.output_help}  \n"
                f"**Who may start it:** {', '.join(spec.roles)}")  # fmt: skip
    allowed = user.role in spec.roles
    if not allowed:
        st.warning(f"You are acting as **{user.role}**. Switch user in the sidebar to one of: "
                   f"{', '.join(spec.roles)}. (The API refuses other roles regardless.)")  # fmt: skip
    st.divider()
    st.markdown("##### Your input")
    error: str | None = None
    submit_args: dict[str, Any] = {}
    if code == "WF1":
        scenarios = _scenarios()
        source = st.radio("Invoice source", ["SYNTHETIC scenario invoice", "Upload a PDF"],
                          horizontal=True)  # fmt: skip
        if source == "SYNTHETIC scenario invoice":
            pick = st.selectbox("Scenario", sorted(scenarios),
                                format_func=lambda s: f"{s}: {scenarios[s]}")  # fmt: skip
            data = (SYNTHETIC_DIR / "invoices_pdf" / f"{pick}.pdf").read_bytes()
            name = f"{pick}.pdf"
        else:
            uploaded = st.file_uploader("Invoice PDF (text layer, max 5 MB)", type=["pdf"])
            data = uploaded.getvalue() if uploaded else b""
            name = Path(uploaded.name).name if uploaded else ""
            if not uploaded:
                error = "Choose a PDF to upload."
        if data:
            error = ui.validate_pdf(data)
            st.caption(f"{name}: {len(data):,} bytes")
        submit_args = {"name": name, "pdf": data}
    elif code == "WF2":
        reqs = _requisitions()
        by_id = {r["id"]: r for r in reqs}
        req_id = st.selectbox("Requisition", list(by_id),
                              format_func=lambda i: f"{i}: {by_id[i]['description']} "
                                                    f"({by_id[i]['amount']} USD)")  # fmt: skip
        error = ui.validate_requisition_id(req_id)
        with st.expander("Requisition as submitted (SYNTHETIC seed record)"):
            st.json(by_id[req_id])
        submit_args = {"requisition_id": req_id}
    else:
        st.caption("No input needed; the scan covers all funds as of the dataset date.")
    with st.expander("Advanced: idempotency key"):
        st.caption("Re-sending the same key returns the stored result instead of a new run. Leave "
                   "it empty to let the API derive one (same PDF or requisition = same run).")  # fmt: skip
        key = st.text_input("Idempotency-Key (optional)", max_chars=128).strip() or None
        if st.button("Generate a fresh key"):
            st.session_state["fresh_key"] = str(uuid.uuid4())
        if st.session_state.get("fresh_key"):
            st.code(st.session_state["fresh_key"])
    if error:
        st.info(error)
    if st.button(f"Submit {code}", type="primary", disabled=bool(error) or not allowed):
        try:
            if code == "WF1":
                sub = api.submit_invoice(submit_args["name"], submit_args["pdf"], key)
            elif code == "WF2":
                sub = api.submit_requisition(submit_args["requisition_id"], key)
            else:
                sub = api.submit_fund_scan(key)
        except ApiError as exc:
            show_error(exc)
        else:
            st.session_state["submission"] = {
                "workflow": code, "kind": sub.kind, "body": sub.body,
                "submitted_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
            }  # fmt: skip
    render_submission(api)


def render_submission(api: DashboardApi) -> None:
    sub = st.session_state.get("submission")
    if not sub:
        return
    st.divider()
    st.markdown(f"##### Submission ({sub['workflow']}, submitted {sub['submitted_at']}Z)")
    if sub["kind"] == "result":
        st.caption("Executed inline: the API ran the workflow within the request.")
        show_result(sub["body"], api)
        return
    job = sub.get("final") or sub["body"]
    st.caption(f"Queued: job `{job['job_id']}`. The page checks its status every "
               f"{POLL_SECONDS:.0f} s until it finishes, then stops.")  # fmt: skip
    if sub.get("final") is None:
        _poll_job(api)
        return
    _show_job(job)
    if job["status"] == "succeeded" and sub.get("result"):
        show_result(sub["result"], api)
    elif job["status"] == "dead":
        st.error(f"The job failed after {job['attempts']} attempt(s) ({job.get('last_error')}). "
                 "Nothing was written for it; resubmit with a new idempotency key.")  # fmt: skip


def _show_job(job: dict[str, Any]) -> None:
    c = st.columns(4)
    c[0].metric("Job status", job["status"])
    c[1].metric("Attempts", f"{job['attempts']}/{job['max_attempts']}")
    c[2].metric("Queue wait", ui.fmt(job.get("queue_wait_s"), "s"))
    c[3].metric("Execution", ui.fmt(job.get("execution_s"), "s"))


@st.fragment(run_every=POLL_SECONDS)
def _poll_job(api: DashboardApi) -> None:
    sub = st.session_state.get("submission")
    if not sub or sub.get("final") is not None:
        return
    try:
        job = api.job(sub["body"]["status_url"])
    except ApiError as exc:
        show_error(exc)
        return
    _show_job(job)
    if job["status"] in ui.TERMINAL_JOB_STATUSES:
        sub["final"] = job
        if job["status"] == "succeeded" and job.get("result_url"):
            try:
                sub["result"] = api.run(job["result_url"].removeprefix("/runs/"))["result"]
            except ApiError as exc:
                show_error(exc)
        st.rerun()  # full rerun: the polling fragment is no longer rendered, so polling stops


# ---- Runs -------------------------------------------------------------------------------------


def page_runs(api: DashboardApi, url: str, user: DemoUser) -> None:
    st.header("Workflow runs")
    wf = st.selectbox("Workflow filter", ["all", "WF1", "WF2", "WF3"])
    try:
        runs = _runs(url, user.token, None if wf == "all" else wf, 50)
    except ApiError as exc:
        show_error(exc)
        return
    ids = [r["id"] for r in runs]
    selected = st.session_state.get("selected_run")
    if selected and selected not in ids:
        ids.insert(0, selected)
    if not ids:
        st.info("No runs yet.")
        return
    labels = {r["id"]: f"{r['created_at'][:19]} {r['workflow']} {r['subject_id']} "
                       f"- {outcome_badge(r['outcome'])}" for r in runs}  # fmt: skip
    run_id = st.selectbox("Run", ids, index=ids.index(selected) if selected in ids else 0,
                          format_func=lambda i: labels.get(i, i))  # fmt: skip
    st.session_state["selected_run"] = run_id
    try:
        run = api.run(run_id)
    except ApiError as exc:
        show_error(exc)
        return
    result = run.get("result") or {}
    ex = run.get("execution") or {}
    st.subheader(
        f"{run['workflow']} - {ui.WORKFLOWS.get(run['workflow'], ui.WORKFLOWS['WF1']).title}"
    )
    c = st.columns(4)
    c[0].metric("Status", run["state"])
    c[1].metric("Outcome", outcome_badge(run.get("outcome")))
    c[2].metric("Execution mode", ex.get("mode", "-"))
    c[3].metric("Server time", ui.fmt(ex.get("latency_s"), "s"))
    st.caption(f"Run id `{run['id']}` | correlation id `{run['correlation_id']}` | "
               f"idempotency key `{run['idempotency_key']}`")  # fmt: skip
    job = ex.get("job")
    times = {"run created": ex.get("created_at"), "run updated": ex.get("updated_at")}
    if job:
        times = {"job submitted": job["created_at"], "job started": job["started_at"],
                 "job finished": job["finished_at"], **times}  # fmt: skip
    st.markdown("##### Timing")
    st.table(
        [{"event": k, "time (UTC)": (v or "-")[:23].replace("T", " ")} for k, v in times.items()]
    )
    if job:
        st.caption(f"Queue wait {ui.fmt(job['queue_wait_s'], 's')}, execution "
                   f"{ui.fmt(job['execution_s'], 's')}, attempts {job['attempts']}.")  # fmt: skip
    st.markdown("##### Submitted input")
    st.write(f"{run['subject_type']} **{run['subject_id']}**")
    if run["workflow"] == "WF2":
        seed = {r["id"]: r for r in _requisitions()}.get(run["subject_id"])
        if seed:
            with st.expander("Requisition as submitted (SYNTHETIC seed record)"):
                st.json(seed)
    elif run["workflow"] == "WF1":
        st.caption(
            "Input: the uploaded invoice PDF (stored by SHA-256; fields extracted from it "
            "are system-generated and shown under Final output)."
        )
    st.markdown("##### Final output")
    if result:
        _result_body(result)
    approval_id = result.get("approval_id")
    if approval_id:
        try:
            a = api.approval(approval_id)
            st.markdown(f"##### Approval: **{a['status']}** (decided by role {a['required_role']}"
                        + (f"; {a['decided_by']} at {str(a.get('decided_at'))[:19]}" if a.get("decided_by") else "")
                        + ")")  # fmt: skip
            if a.get("decision_note"):
                st.caption(f"Note: {a['decision_note']}")
        except ApiError as exc:
            show_error(exc)
    agents = result.get("agents") or []
    if agents:
        st.markdown("##### Latency breakdown by agent (measured by the orchestrator)")
        rows = ui.agent_breakdown(agents)
        st.bar_chart({r["agent"]: r["seconds"] for r in rows}, horizontal=True, y_label="seconds")
        st.dataframe(rows, hide_index=True, width="stretch")
    st.markdown("##### Execution timeline (from the append-only audit trail)")
    st.caption(
        "Factual events only: state changes, tool calls, agent start/finish, decisions. "
        "Model reasoning is not recorded or shown."
    )
    try:
        events = api.audit(run["correlation_id"])
    except ApiError as exc:
        if exc.status == 403:
            st.info(
                "Your role cannot read the audit trail (auditor, finance_approver or "
                "ap_officer can)."
            )
        else:
            show_error(exc)
        return
    st.dataframe(ui.timeline(events), hide_index=True, width="stretch")


def _result_body(result: dict[str, Any]) -> None:
    outcome = result.get("outcome")
    (st.success if outcome == "ready_for_human_review" else st.warning)(outcome_badge(outcome))
    briefing = result.get("briefing") or {}
    if briefing:
        st.markdown(f"**{briefing.get('headline', '')}**")
        st.write(briefing.get("summary", ""))
    if result.get("findings"):
        st.table([{"code": f["code"], "severity": f["severity"], "message": f["message"]}
                  for f in result["findings"]])  # fmt: skip
    details = result.get("details") or {}
    if "at_risk_ranked" in details:
        st.write(f"Funds at risk (ranked): {', '.join(details['at_risk_ranked']) or 'none'}")
    if "invoice" in details:
        with st.expander("System-generated: invoice fields extracted from the PDF"):
            st.json(details["invoice"])
    with st.expander("Full result (JSON)"):
        st.json(result)


# ---- Approvals --------------------------------------------------------------------------------


def page_approvals(api: DashboardApi, user: DemoUser) -> None:
    st.header("Approvals")
    pending_tab, history_tab = st.tabs(["Work queue", "History"])
    with pending_tab:
        try:
            pending = api.approvals("pending")
        except ApiError as exc:
            show_error(exc)
            pending = []
        st.write(f"{len(pending)} pending request(s) shown (newest first, up to 200). "
                 f"Your role: **{user.role}**.")  # fmt: skip
        if pending:
            st.dataframe([{"subject": f"{a['subject_type']} {a['subject_id']}",
                           "recommendation": outcome_badge(a["recommendation"]),
                           "decided by role": a["required_role"],
                           "assigned to": a["packet"].get("assigned_user_id") or "-",
                           "workflow": a["packet"].get("workflow")} for a in pending],
                         width="stretch", hide_index=True)  # fmt: skip
            options = {f"{a['subject_type']} {a['subject_id']} ({a['id'][:8]})": a for a in pending}
            approval = options[st.selectbox("Open request", list(options))]
            _decision_panel(api, user, approval)
    with history_tab:
        status = st.radio("Status", ["approved", "rejected"], horizontal=True)
        try:
            decided = api.approvals_page(status, limit=50)
        except ApiError as exc:
            show_error(exc)
            decided = []
        if not decided:
            st.info(f"No {status} requests yet.")
        else:
            st.dataframe([{"subject": f"{a['subject_type']} {a['subject_id']}",
                           "recommendation": outcome_badge(a["recommendation"]),
                           "decided by": a.get("decided_by"), "role": a.get("decided_role"),
                           "decided at (UTC)": str(a.get("decided_at") or "")[:19],
                           "note": a.get("decision_note") or ""} for a in decided],
                         width="stretch", hide_index=True)  # fmt: skip


def _decision_panel(api: DashboardApi, user: DemoUser, approval: dict[str, Any]) -> None:
    st.markdown(f"### {approval['subject_type']} {approval['subject_id']}")
    st.info(f"Deterministic recommendation: {outcome_badge(approval['recommendation'])}. "
            "Approving here records a human decision only; no payment is released.")  # fmt: skip
    briefing = approval["packet"].get("agent_briefing") or {}
    if briefing:
        st.markdown(f"**Briefing:** {briefing.get('headline', '')}")
        st.write(briefing.get("summary", ""))
    show_packet(approval["packet"])
    st.divider()
    may_decide = user.role == approval["required_role"] and (
        not approval["packet"].get("assigned_user_id")
        or approval["packet"]["assigned_user_id"] == user.id
    )
    if not may_decide:
        st.caption(f"Only a {approval['required_role']} can decide this request "
                   "(the API enforces this as well).")  # fmt: skip
    with st.form(f"decide-{approval['id']}"):
        note = st.text_area("Decision note", max_chars=1000)
        approve_col, reject_col = st.columns(2)
        approve = approve_col.form_submit_button("Approve", disabled=not may_decide)
        reject = reject_col.form_submit_button("Reject", disabled=not may_decide)
    if approve or reject:
        try:
            done = api.decide(approval["id"], "approve" if approve else "reject", note)
            st.success(f"Recorded: {done['status']} by {done['decided_by']}.")
        except ApiError as exc:
            show_error(exc)


# ---- Fund risk --------------------------------------------------------------------------------


def page_funds(api: DashboardApi) -> None:
    st.header("Fund risk")
    try:
        scans = api.runs("WF3", "fund_scan")
        latest = api.run(scans[0]["id"]) if scans else None
    except ApiError as exc:
        show_error(exc)
        latest = None
    if latest is None:
        st.info("No fund scan yet. Run one from 'Run a workflow' (fund_owner or finance_approver).")
        return
    details = latest["result"]["details"]
    st.caption(details.get("notice", ""))
    st.markdown(f"Scan as of **{details['as_of']}**. At-risk funds, ranked by projected overrun:")
    st.dataframe([{k: f[k] for k in ("fund_id", "fund_name", "risk_level",
                                      "projected_overrun_pct", "projected_total", "budget",
                                      "actual", "commitments", "burn_rate_per_day",
                                      "owner_user_id")}
                  for f in details["funds"]], width="stretch", hide_index=True)  # fmt: skip
    for brief in details["owner_briefs"]:
        with st.expander(f"Brief for {brief['owner_user_id']}: {', '.join(brief['funds'])} "
                         f"({outcome_badge(brief['outcome'])})"):  # fmt: skip
            if brief.get("briefing"):
                st.markdown(f"**{brief['briefing']['headline']}**")
                st.write(brief["briefing"]["summary"])
                for step in brief["briefing"].get("next_steps", []):
                    st.write(f"- {step}")


# ---- Knowledge --------------------------------------------------------------------------------


def page_knowledge(api: DashboardApi) -> None:
    st.header("Knowledge search")
    st.caption("Hybrid retrieval (pgvector similarity + PostgreSQL full-text, fused with RRF) over "
               "the public UC reference chunks the Policy agent may cite. Retrieval only: no answer "
               "is generated on this page. Reference documents are ingested offline with "
               "`make knowledge` / `make db`; there is no upload here.")  # fmt: skip
    with st.form("knowledge"):
        q = st.text_input("Query", placeholder="e.g. competitive bidding threshold", max_chars=300)
        k = st.slider("Results", 1, 10, 5)
        go = st.form_submit_button("Search")
    if not go:
        return
    if len(q.strip()) < 3:
        st.info("Type at least 3 characters.")
        return
    try:
        res = api.knowledge(q.strip(), k)
    except ApiError as exc:
        show_error(exc)
        return
    st.caption(f"{len(res['hits'])} chunk(s) in {res['retrieval_ms']:.1f} ms (embedder "
               f"{res['embedder']}). {res['notice']}")  # fmt: skip
    if not res["hits"]:
        st.info("No matching chunks.")
    for h in res["hits"]:
        tag = " [SYNTHETIC test fixture]" if h["synthetic"] else ""
        with st.expander(f"{h['doc_title']}, p. {h['page'] or '-'}{tag} "
                         f"(score {h['score']:.4f})"):  # fmt: skip
            st.write(h["excerpt"])
            st.caption(f"{h['chunk_id']} | section {h['section'] or '-'} | vector rank "
                       f"{h['vector_rank'] or '-'} | text rank {h['text_rank'] or '-'} | "
                       f"retrieved {h['retrieved_on']} | {h['source_url']}")  # fmt: skip


# ---- Monitoring -------------------------------------------------------------------------------


def page_monitoring(api: DashboardApi, url: str, user: DemoUser) -> None:
    st.header("Monitoring")
    live = _prometheus_up(PROMETHEUS_URL)
    if live:
        st.success(
            f"Prometheus at {PROMETHEUS_URL}: rates and percentiles over the last 5 minutes."
        )
        queries = list(ui.PROMQL.items())
        with ThreadPoolExecutor(max_workers=8) as pool:  # independent instant queries, in parallel
            values = list(pool.map(lambda q: prometheus_query(PROMETHEUS_URL, q[1][0]), queries))
        rows = [{"metric": name, "value (last 5 min)": ui.fmt(value, unit)}
                for (name, (_, unit)), value in zip(queries, values, strict=True)]  # fmt: skip
        st.dataframe(rows, hide_index=True, width="stretch")
        st.caption(
            "Grafana dashboard 'UniFinOps performance': http://127.0.0.1:3001 "
            "(`make observability`)."
        )
    else:
        where = f"reachable at {PROMETHEUS_URL}" if PROMETHEUS_URL else "configured"
        st.info(f"Prometheus is not {where}, so request rates and CPU/memory "
                "are unavailable. Start it with `make observability`. Below: cumulative values "
                "from the API's /metrics since its processes started.")  # fmt: skip
    try:
        snap = ui.snapshot(_metrics(url, user.token))
    except ApiError as exc:
        show_error(exc)
        return
    st.subheader("API /metrics snapshot (cumulative since process start)")
    lat = snap["http_latency"]
    c = st.columns(4)
    c[0].metric("HTTP requests", ui.fmt(snap["http_requests_total"]))
    c[1].metric("5xx ratio", ui.fmt(snap["http_error_ratio"], "ratio"))
    c[2].metric("Admission refusals", ui.fmt(snap["http_rejected_total"]))
    c[3].metric("In flight now", ui.fmt(snap["http_inflight"]))
    q = st.columns(3)
    q[0].metric("API p50", ui.fmt(lat["p50_ms"], "ms"))
    q[1].metric("API p95", ui.fmt(lat["p95_ms"], "ms"))
    q[2].metric("API p99", ui.fmt(lat["p99_ms"], "ms"))
    st.markdown("##### Stage latency (ms)")
    st.dataframe([{"stage": s, "count": int(v["count"]), "p50": ui.fmt(v["p50_ms"], "ms"),
                   "p95": ui.fmt(v["p95_ms"], "ms"), "p99": ui.fmt(v["p99_ms"], "ms")}
                  for s, v in snap["stages"].items()], hide_index=True, width="stretch")  # fmt: skip
    left, right = st.columns(2)
    with left:
        st.markdown("##### Workflows")
        st.json(snap["workflow_runs"] or {"runs": "none since start"})
        st.markdown("##### Queue (from PostgreSQL at scrape time)")
        st.json(
            {
                **{k: ui.fmt(v) for k, v in snap["queue_jobs"].items()},
                "oldest queued age": ui.fmt(snap["queue_oldest_age_s"], "s"),
            }
        )
    with right:
        st.markdown("##### Database")
        st.json({"pool checked out": ui.fmt(snap["db_pool_checked_out"]),
                 "pool wait p95": ui.fmt(snap["db_pool_wait"]["p95_ms"], "ms"),
                 "pool timeouts": ui.fmt(snap["db_pool_timeouts"]),
                 "query p95": ui.fmt(snap["db_query"]["p95_ms"], "ms"),
                 "queries": ui.fmt(snap["db_query"]["count"])})  # fmt: skip
        st.markdown("##### Model calls and tools")
        st.json({"LLM p95": ui.fmt(snap["llm_latency"]["p95_ms"], "ms"),
                 "LLM tokens": snap["llm_tokens"] or "none reported (mocked LLM reports no usage)",
                 "LLM events": snap["llm_events"] or "none", "tool calls": snap["tool_calls"]})  # fmt: skip
    st.caption(
        "Inline runs execute in the API, so their agent and model timings appear here. "
        "Queued runs execute in workers, whose metrics are scraped by Prometheus only."
    )


# ---- Audit ------------------------------------------------------------------------------------


def page_audit(api: DashboardApi) -> None:
    st.header("Audit trail")
    st.caption("Append-only audit log (auditor, finance_approver, ap_officer).")
    cid = st.text_input("Correlation id (shown on each workflow result)")
    if cid:
        try:
            events = api.audit(cid.strip())
            humans = [e for e in events if e["actor_type"] == "user"]
            st.caption(f"{len(events)} event(s); {len(humans)} human decision(s), recorded "
                       "separately from agent recommendations.")  # fmt: skip
            st.table([{"time": e.get("occurred_at"), "actor": e["actor"], "type": e["actor_type"],
                       "action": e["action"], "model": e.get("model_version") or "",
                       "evidence": ", ".join(e.get("evidence_refs", []))} for e in events])  # fmt: skip
        except ApiError as exc:
            show_error(exc)
