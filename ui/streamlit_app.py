"""Streamlit front end for the vet lab data app.

    streamlit run ui/streamlit_app.py

It talks to the REST API when that is running, and otherwise reads the DuckDB file
directly. The mode in use shows in the sidebar.
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # so "vetlab" and "ui" import

from ui.client import ClientError, get_client  # noqa: E402
from vetlab import assistant, config  # noqa: E402

st.set_page_config(page_title="Vet Lab Data", page_icon=":microscope:", layout="wide")

try:
    client = get_client()
    health = client.health()
except ClientError as exc:
    st.error(str(exc))
    st.stop()

with st.sidebar:
    st.title("Vet Lab Data")
    st.caption("Synthetic sample data for a veterinary diagnostic lab. No real clients, animals or results.")
    st.write(f"**Data as of:** {health['as_of']}")
    st.write(f"**Connected through:** {client.mode}")
    st.write(f"**AI step:** {'on' if health['ai_enabled'] else 'off (built-in questions only)'}")

tests = pd.DataFrame(client.tests())
test_labels = dict(zip(tests["test_code"], tests["test_name"] + " (" + tests["species"] + ")"))

overview, cases, work, chat = st.tabs(["Overview", "Cases", "Pending work", "Ask the lab data"])

# ---------- Overview ----------
with overview:
    pending = pd.DataFrame(client.pending())
    tat = pd.DataFrame(client.turnaround())
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Submissions", f"{health['submissions']:,}")
    c2.metric("Final results", f"{int(tat['n_final'].sum()):,}")
    c3.metric("Pending tests", len(pending))
    c4.metric("Past target", int(pending["overdue"].sum()) if len(pending) else 0)

    left, right = st.columns([2, 1])
    with left:
        st.subheader("Monthly positivity")
        a, b = st.columns(2)
        code = a.selectbox("Test", list(test_labels), format_func=test_labels.get)
        state = b.selectbox("State", ["All", "IA", "MN", "IL", "NE", "SD", "MO", "IN"])
        trend = pd.DataFrame(client.positivity(code, None if state == "All" else state))
        if trend.empty:
            st.info("No final results for that choice.")
        else:
            trend["month"] = pd.to_datetime(trend["month"])
            st.line_chart(trend, x="month", y="pct_positive", y_label="% positive")
            st.caption(f"{int(trend['n_positive'].sum())} positive of {int(trend['n_final'].sum())} final results. "
                       "Months with few results swing widely.")
    with right:
        st.subheader("Turnaround")
        st.dataframe(tat[["test_name", "turnaround_target_days", "avg_days", "pct_on_time"]]
                     .rename(columns={"test_name": "Test", "turnaround_target_days": "Target (days)",
                                      "avg_days": "Average (days)", "pct_on_time": "% on time"}),
                     hide_index=True, width="stretch")

# ---------- Cases ----------
with cases:
    a, b, c = st.columns(3)
    f_state = a.selectbox("State ", ["All", "IA", "MN", "IL", "NE", "SD", "MO", "IN"])
    f_species = b.selectbox("Species", ["All", "Swine", "Bovine", "Poultry"])
    f_status = c.selectbox("Case status", ["All", "Received", "In progress", "Reported"])
    rows = client.submissions(state=None if f_state == "All" else f_state,
                              species=None if f_species == "All" else f_species,
                              case_status=None if f_status == "All" else f_status, limit=200)
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")

    accession = st.text_input("Open a case by accession number", placeholder="2026-001790")
    if accession:
        try:
            case = client.submission(accession.strip())
            st.write(f"**{case['accession_no']}** received {case['received_date']} from {case['clinic_name']}, "
                     f"site {case['site_code']} ({case['species']}, {case['county']} County, {case['state']}). "
                     f"Status: {case['case_status']}.")
            st.dataframe(pd.DataFrame(case["results"]), hide_index=True, width="stretch")
        except ClientError as exc:
            st.warning(str(exc))

# ---------- Pending work ----------
with work:
    st.subheader("Work queue")
    if pending.empty:
        st.success("Nothing is pending.")
    else:
        st.dataframe(pending, hide_index=True, width="stretch")
        with st.form("record"):
            st.write("**Record a result**")
            options = {int(r.result_id): f"{r.result_id} · {r.accession_no} · {r.test_name}"
                       for r in pending.itertuples()}
            rid = st.selectbox("Pending test", list(options), format_func=options.get)
            outcome = st.radio("Outcome", ["Negative", "Positive", "Suspect"], horizontal=True)
            method = tests.set_index("test_code").loc[pending.set_index("result_id").loc[rid, "test_code"], "method"]
            ct = st.number_input("Ct value (PCR positives)", 5.0, 45.0, 28.0) if method == "PCR" else None
            sp = st.number_input("S/P ratio (ELISA)", 0.0, 10.0, 0.1) if method == "ELISA" else None
            reported = st.date_input("Report date", value=config.AS_OF)
            if st.form_submit_button("Save result"):
                body = {"outcome": outcome, "reported_date": reported.isoformat(),
                        "ct_value": ct if (method == "PCR" and outcome == "Positive") else None,
                        "sp_ratio": sp}
                try:
                    saved = client.record_result(rid, body)
                    st.success(f"Saved: {saved['accession_no']} {saved['test_name']} is {saved['outcome']}.")
                    st.rerun()
                except ClientError as exc:
                    st.error(str(exc))

    with st.expander("Log a new submission"):
        clinics = client.clinics()
        clinic = st.selectbox("Clinic", clinics, format_func=lambda c: c["name"])
        site = st.selectbox("Site", clinic["premises"], format_func=lambda p: f"{p['site_code']} ({p['species']})")
        site_tests = tests[tests["species"] == site["species"]]
        with st.form("new_case"):
            received = st.date_input("Received", value=config.AS_OF)
            reason = st.selectbox("Reason", ["Diagnostic", "Surveillance", "Pre-movement"])
            specimen = st.text_input("Specimen type", "Oral fluid" if site["species"] == "Swine" else "Serum")
            n = st.number_input("Number of samples", 1, 20, 1)
            chosen = st.multiselect("Tests", list(site_tests["test_code"]), format_func=test_labels.get)
            if st.form_submit_button("Create submission"):
                body = {"clinic_id": clinic["clinic_id"], "premises_id": site["premises_id"],
                        "received_date": received.isoformat(), "reason": reason,
                        "samples": [{"specimen_type": specimen, "tests": chosen} for _ in range(int(n))]}
                try:
                    made = client.create_submission(body)
                    st.success(f"Created {made['accession_no']} with {made['n_tests']} pending tests.")
                except ClientError as exc:
                    st.error(str(exc))

# ---------- Ask the lab data ----------
with chat:
    st.write("Ask a question in plain English. Every answer shows the SQL behind it.")
    if "history" not in st.session_state:
        st.session_state.history = []
    cols = st.columns(3)
    picked = None
    for i, example in enumerate(assistant.EXAMPLES[:6]):
        if cols[i % 3].button(example, key=f"ex{i}", width="stretch"):
            picked = example
    question = st.chat_input("e.g. What is the PRRSV positivity rate in Iowa this year?") or picked
    if question:
        try:
            st.session_state.history.append((question, client.ask(question)))
        except ClientError as exc:
            st.error(str(exc))
    for q, a in reversed(st.session_state.history):
        with st.chat_message("user"):
            st.write(q)
        with st.chat_message("assistant"):
            st.write(a["answer"])
            if a.get("sql"):
                with st.expander(f"SQL ({'written by AI' if a['source'] == 'ai' else 'built-in'})"):
                    st.code(a["sql"], language="sql")
            if a.get("rows"):
                st.dataframe(pd.DataFrame(a["rows"]), hide_index=True, width="stretch")
