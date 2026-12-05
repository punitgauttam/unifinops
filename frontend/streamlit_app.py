"""UniFinOps dashboard (Streamlit). Every screen is SYNTHETIC data from an academic prototype.

Run: `make stack` (or `make up db api`) and then `make ui`. The dashboard calls the API with a
SYNTHETIC demo user's token; the API enforces roles. Nothing here can pay, transfer, or approve
outside the audited approval endpoint.
"""

from __future__ import annotations

import os

import streamlit as st

from frontend import views
from frontend.api_client import DashboardApi, demo_users

SYNTHETIC_BANNER = (
    "SYNTHETIC DATA - academic prototype, not a UC system. All invoices, vendors, funds, budgets, "
    "and users are generated. No real payment can be made from this system."
)
PAGES = ("Overview", "Run a workflow", "Runs", "Approvals", "Fund risk", "Knowledge",
         "Monitoring", "Audit trail")  # fmt: skip

st.set_page_config(page_title="UniFinOps (SYNTHETIC)", layout="wide")
# A fixed badge keeps the SYNTHETIC label on screen while scrolling (constant markup, no user data).
st.markdown(
    '<div data-testid="synthetic-badge" style="position:fixed;top:3.4rem;right:1.2rem;'
    "z-index:999990;background:#b3261e;color:#fff;padding:3px 12px;border-radius:4px;"
    'font-weight:700;letter-spacing:.04em">SYNTHETIC DATA</div>',
    unsafe_allow_html=True,
)
st.error(SYNTHETIC_BANNER)
st.title("UniFinOps - finance operations")

users = demo_users()
with st.sidebar:
    st.header("Synthetic demo user")
    labels = [f"{u.name} - {u.role}" for u in users]
    chosen = users[labels.index(st.selectbox("Act as", labels))]
    st.caption("Identities and tokens are SYNTHETIC seed data for the demo.")
    st.divider()
    if "_goto" in st.session_state:  # set by a button on the previous run
        st.session_state["page"] = st.session_state.pop("_goto")
    page = st.radio("Go to", PAGES, key="page")
    st.divider()
    api_url = st.text_input("API URL", os.environ.get("UNIFINOPS_API_URL", "http://127.0.0.1:8000"))
api = DashboardApi(api_url, chosen.token)

if page == "Overview":
    views.page_overview(api, api_url, chosen)
elif page == "Run a workflow":
    views.page_run(api, chosen)
elif page == "Runs":
    views.page_runs(api, api_url, chosen)
elif page == "Approvals":
    views.page_approvals(api, chosen)
elif page == "Fund risk":
    views.page_funds(api)
elif page == "Knowledge":
    views.page_knowledge(api)
elif page == "Monitoring":
    views.page_monitoring(api, api_url, chosen)
else:
    views.page_audit(api)

st.divider()
st.caption(SYNTHETIC_BANNER)
