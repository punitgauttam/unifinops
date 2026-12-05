"""UniFinOps dashboard (Streamlit). Every screen is SYNTHETIC data from an academic prototype.

Run: `make up db api` in one terminal and `make ui` in another. The dashboard calls the API with a
SYNTHETIC demo user's token; the API enforces roles. Nothing here can pay, transfer, or approve
outside the audited approval endpoint.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import streamlit as st

from frontend.api_client import SYNTHETIC_DIR, Api, ApiError, demo_users, packet_sections

SYNTHETIC_BANNER = (
    "SYNTHETIC DATA - academic prototype, not a UC system. All invoices, vendors, funds, budgets, "
    "and users are generated. No real payment can be made from this system."
)
OUTCOME_LABEL = {
    "ready_for_human_review": "Ready for human review",
    "needs_more_information": "Needs more information",
    "blocked": "Blocked",
}

st.set_page_config(page_title="UniFinOps (SYNTHETIC)", layout="wide")
# A fixed badge keeps the SYNTHETIC label on screen while scrolling (constant markup, no user data).
st.markdown(
    '<div data-testid="synthetic-badge" style="position:fixed;top:3.4rem;right:1.2rem;'
    "z-index:999990;background:#b3261e;color:#fff;padding:3px 12px;border-radius:4px;"
    'font-weight:700;letter-spacing:.04em">SYNTHETIC DATA</div>',
    unsafe_allow_html=True,
)
st.error(SYNTHETIC_BANNER)
st.title("UniFinOps - finance operations work queue")

# ---- identity --------------------------------------------------------------------------------

users = demo_users()
with st.sidebar:
    st.header("Synthetic demo user")
    api_url = st.text_input("API URL", os.environ.get("UNIFINOPS_API_URL", "http://127.0.0.1:8000"))
    labels = [f"{u.name} - {u.role}" for u in users]
    chosen = users[labels.index(st.selectbox("Act as", labels))]
    st.caption("Identities and tokens are SYNTHETIC seed data for the demo.")
api = Api(api_url, chosen.token)


def show_error(exc: ApiError) -> None:
    if exc.status == 0:
        st.warning(
            f"{exc.detail}. Start the API with `make api` (and the database with `make up db`)."
        )
    else:
        st.error(f"API refused ({exc.status}): {exc.detail}")


def outcome_badge(outcome: str | None) -> str:
    return OUTCOME_LABEL.get(outcome or "", outcome or "-")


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


tab_queue, tab_start, tab_funds, tab_audit = st.tabs(
    ["Work queue", "Start a workflow", "Fund risk", "Audit trail"]
)

# ---- work queue ------------------------------------------------------------------------------

with tab_queue:
    try:
        pending = api.approvals("pending")
    except ApiError as exc:
        show_error(exc)
        pending = []
    st.write(
        f"{len(pending)} pending request(s) shown (newest first, up to 200). "
        f"Your role: **{chosen.role}**."
    )
    if pending:
        st.dataframe([{"subject": f"{a['subject_type']} {a['subject_id']}",
                       "recommendation": outcome_badge(a["recommendation"]),
                       "decided by role": a["required_role"],
                       "assigned to": a["packet"].get("assigned_user_id") or "-",
                       "workflow": a["packet"].get("workflow")} for a in pending],
                     use_container_width=True)  # fmt: skip
        options = {f"{a['subject_type']} {a['subject_id']} ({a['id'][:8]})": a for a in pending}
        approval = options[st.selectbox("Open request", list(options))]
        st.markdown(f"### {approval['subject_type']} {approval['subject_id']}")
        st.info(f"Deterministic recommendation: {outcome_badge(approval['recommendation'])}. "
                "Approving here records a human decision only; no payment is released.")  # fmt: skip
        briefing = approval["packet"].get("agent_briefing") or {}
        if briefing:
            st.markdown(f"**Briefing:** {briefing.get('headline', '')}")
            st.write(briefing.get("summary", ""))
        show_packet(approval["packet"])
        st.divider()
        may_decide = chosen.role == approval["required_role"] and (
            not approval["packet"].get("assigned_user_id")
            or approval["packet"]["assigned_user_id"] == chosen.id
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

# ---- start a workflow ------------------------------------------------------------------------

with tab_start:
    st.subheader("WF1 - upload a SYNTHETIC invoice PDF (ap_officer)")
    pdfs = sorted(p.name for p in (SYNTHETIC_DIR / "invoices_pdf").glob("*.pdf"))
    pick = st.selectbox("Synthetic scenario invoice", pdfs)
    uploaded = st.file_uploader("...or upload a text PDF", type=["pdf"])
    if st.button("Run invoice workflow"):
        data = (
            uploaded.getvalue()
            if uploaded
            else (SYNTHETIC_DIR / "invoices_pdf" / pick).read_bytes()
        )
        name = uploaded.name if uploaded else pick
        try:
            result = api.upload_invoice(Path(name).name, data)
            st.success(f"{outcome_badge(result['outcome'])} "
                       f"({'existing run' if result.get('reused') else 'new run'})")  # fmt: skip
            st.json({"findings": [f["code"] for f in result["findings"]],
                     "approval_id": result["approval_id"],
                     "correlation_id": result["correlation_id"]})  # fmt: skip
        except ApiError as exc:
            show_error(exc)
    st.subheader("WF2 - check a requisition (dept_admin, procurement_reviewer)")
    req_id = st.selectbox("Synthetic requisition", ["SYN-REQ-0101", "SYN-REQ-0102", "SYN-REQ-0103",
                                                    "SYN-REQ-0104", "SYN-REQ-0105", "SYN-REQ-0106"])  # fmt: skip
    if st.button("Run requisition check"):
        try:
            result = api.check_requisition(req_id)
            st.success(outcome_badge(result["outcome"]))
            st.table(result["details"]["checklist"])
        except ApiError as exc:
            show_error(exc)
    st.subheader("WF3 - fund scan (fund_owner, finance_approver)")
    if st.button("Run fund scan"):
        try:
            result = api.fund_scan()
            st.success(
                f"At risk (ranked): {', '.join(result['details']['at_risk_ranked']) or 'none'}"
            )
        except ApiError as exc:
            show_error(exc)

# ---- fund risk -------------------------------------------------------------------------------

with tab_funds:
    try:
        scans = api.runs("WF3", "fund_scan")
        latest = api.run(scans[0]["id"]) if scans else None
    except ApiError as exc:
        show_error(exc)
        latest = None
    if latest is None:
        st.info(
            "No fund scan yet. Run one from 'Start a workflow' (fund_owner or finance_approver)."
        )
    else:
        details = latest["result"]["details"]
        st.caption(details.get("notice", ""))
        st.markdown(
            f"Scan as of **{details['as_of']}**. At-risk funds, ranked by projected overrun:"
        )
        st.dataframe([{k: f[k] for k in ("fund_id", "fund_name", "risk_level",
                                          "projected_overrun_pct", "projected_total", "budget",
                                          "actual", "commitments", "burn_rate_per_day",
                                          "owner_user_id")}
                      for f in details["funds"]], use_container_width=True)  # fmt: skip
        for brief in details["owner_briefs"]:
            with st.expander(f"Brief for {brief['owner_user_id']}: {', '.join(brief['funds'])} "
                             f"({outcome_badge(brief['outcome'])})"):  # fmt: skip
                if brief.get("briefing"):
                    st.markdown(f"**{brief['briefing']['headline']}**")
                    st.write(brief["briefing"]["summary"])
                    for step in brief["briefing"].get("next_steps", []):
                        st.write(f"- {step}")

# ---- audit trail -----------------------------------------------------------------------------

with tab_audit:
    st.caption("Append-only audit log (auditor, finance_approver, ap_officer).")
    cid = st.text_input("Correlation id (shown on each workflow result)")
    if cid:
        try:
            events = api.audit(cid.strip())
            humans = [e for e in events if e["actor_type"] == "user"]
            st.caption(f"{len(events)} event(s); {len(humans)} human decision(s), recorded "
                       "separately from agent recommendations.")  # fmt: skip
            # A plain table so the trail can be read, printed and searched as text.
            st.table([{"time": e.get("occurred_at"), "actor": e["actor"], "type": e["actor_type"],
                       "action": e["action"], "model": e.get("model_version") or "",
                       "evidence": ", ".join(e.get("evidence_refs", []))} for e in events])  # fmt: skip
        except ApiError as exc:
            show_error(exc)

st.divider()
st.caption(SYNTHETIC_BANNER)
