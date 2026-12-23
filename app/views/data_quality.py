"""Page 4: how good is the incoming data?"""

import pandas as pd
import streamlit as st

from app.components import charts, ui
from app.components.auth import actions_unlocked
from app.components.theme import CLAY
from monitoring.pipeline_monitor import list_runs
from pipeline.contracts import CONTRACTS
from pipeline.load import list_rejected
from validation.quality_checks import latest_run_with_reports, list_reports, quality_score

CHECK_ORDER = [
    "Schema validation", "Null values", "Duplicate records", "Data types", "Invalid dates", "Negative amounts", "Outliers",
    "Referential integrity customer ID", "Referential integrity order ID", "Referential integrity product ID",
]  # fmt: skip
MARKS = {"passed": "✓ Passed", "warning": "▲ Warning", "failed": "✕ Failed"}

ui.page_header(
    "Data Quality",
    "Checks run on the data as it arrives, and again as a gate before loading. Rows that break a rule are quarantined with the reason.",
)
newest = latest_run_with_reports()
if newest is None:
    with ui.card("none", "No report yet"):
        st.write("A report is created by the first run that receives data.")
    st.stop()

runs = list_runs(limit=100)
runs = runs[runs["records_extracted"] > 0].reset_index(drop=True)
# Prefer the newest run that rejected something: that is the one worth reading.
interesting = runs[runs["records_failed"] > 0]
default = int(interesting.index[0]) if len(interesting) else 0
starts = ui.local_time(runs["started_at"])
names = {
    r.run_id: f"{t:%d %b %Y, %H:%M:%S} · {r.records_extracted:,} records · {r.records_failed:,} rejected"
    for r, t in zip(runs.itertuples(), starts, strict=True)
}
run_id = st.selectbox("Run", list(names), index=default, format_func=names.get)
reports = list_reports(run_id)
if reports.empty:
    st.info("This run stopped before any check was made.")
    st.stop()
run = runs.set_index("run_id").loc[run_id]

counts = reports["status"].value_counts()
gate = reports[reports["stage"] == "clean"]
row = st.columns(4)
row[0].metric(
    "Quality score",
    f"{quality_score(reports):.1f} / 100",
    border=True,
    help="Average share of raw records that pass a check",
)
row[1].metric("Checks passed", f"{counts.get('passed', 0)} of {len(reports)}", border=True)
row[2].metric("Records quarantined", f"{run['records_failed']:,}", border=True)
row[3].metric(
    "Gate before loading",
    "Not reached" if gate.empty else ("Passed" if (gate["status"] == "passed").all() else "Failed"),
    border=True,
)

raw = reports[reports["stage"] == "raw"].copy()
raw["check"] = raw["check_name"].str.replace("_", " ").str.capitalize().str.replace(" id", " ID")
raw["result"] = raw["status"].map(MARKS) + raw["records_failed"].map(lambda n: f" ({n:,})" if n else "")
matrix = raw.pivot(index="check", columns="dataset", values="result").reindex(
    columns=[d for d in CONTRACTS if d in set(raw["dataset"])]
)
matrix = matrix.loc[[c for c in CHECK_ORDER if c in matrix.index]].fillna("–").rename_axis("Check")
matrix.columns = [c.replace("_", " ").title() for c in matrix.columns]


def shade(value: str) -> str:
    if value.startswith("✓"):
        return "color: #2c6a3e"
    if value.startswith("▲"):
        return "background-color: #fbf1e4; color: #8a4a22"
    return "background-color: #f8e6ea; color: #8c2f47" if value.startswith("✕") else "color: #a8a496"


with ui.card("matrix", "Checks on the data as received", "The number is how many records did not pass."):
    st.dataframe(matrix.style.map(shade), key="matrix")

rejected = list_rejected(run_id, limit=5000)
left, right = st.columns([1, 1.25])
with left, ui.card("reasons", "Why records were quarantined"):
    if rejected.empty:
        st.caption("No records were rejected in this run.")
    else:
        reasons = rejected.groupby(["dataset", "reason"]).size().reset_index(name="records").nlargest(10, "records")
        ui.chart(charts.ranked_bars(reasons["reason"], reasons["records"], [f"in {d}" for d in reasons["dataset"]], money=False, color=CLAY),
                 "dq_reasons", "Rejected records by reason")  # fmt: skip
with right, ui.card("details", "Report"):
    ui.table(
        reports,
        {
            "dataset": "Dataset", "check_name": "Check", "status": "Status",
            "message": st.column_config.TextColumn("Finding", width="medium"),
            "failure_rate": st.column_config.NumberColumn("Failure rate", format="percent"),
            "stage": "Stage",
        },
        height=300,
    )  # fmt: skip
    ui.download_csv(reports.assign(details=reports["details"].map(str)), "data_quality_report", "Download report (CSV)")

if not rejected.empty:
    with ui.card(
        "quarantine", "Quarantined records", "The row as received. Contact details are masked before they are stored."
    ):
        if actions_unlocked():
            shown = rejected.assign(
                payload=rejected["payload"].map(
                    lambda p: ", ".join(f"{k}={v}" for k, v in (p or {}).items() if v is not None)
                )
            )
            wanted = st.segmented_control(
                "Dataset", [d for d in CONTRACTS if d in set(rejected["dataset"])], key="dq_dataset"
            )
            shown = shown[shown["dataset"] == wanted] if wanted else shown
            ui.table(
                shown,
                {
                    "dataset": "Dataset", "record_key": "Record", "reason": st.column_config.TextColumn("Reason", width="medium"),
                    "source": "Source", "payload": st.column_config.TextColumn("Row as received", width="large"),
                },
                height=320,
            )  # fmt: skip
            ui.download_csv(pd.DataFrame(shown), "rejected_records")
        else:
            st.caption("Visible to admins only.")
