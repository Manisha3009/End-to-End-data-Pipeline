"""Page 8: the detailed trail behind each run."""

import pandas as pd
import streamlit as st

from app.components import ui
from monitoring.pipeline_monitor import list_logs, list_runs

STAGES = ["start", "extract", "validate_raw", "transform", "validate", "validate_clean", "load", "finish"]

ui.page_header(
    "Pipeline Logs", "Step-by-step events from every run. Passwords and keys are removed before anything is written."
)
runs = list_runs(limit=100)
if runs.empty:
    with ui.card("none", "No log entries yet"):
        st.write("Entries appear with the first pipeline run.")
    st.stop()

times = dict(zip(runs["run_id"], ui.local_time(runs["started_at"]), strict=True))
with st.container(key="filters"):
    one, two, three, four = st.columns([1.5, 1, 1, 1.5])
    run_id = one.selectbox("Run", runs["run_id"], index=None, placeholder="All runs",
                           format_func=lambda r: f"{times[r]:%d %b %Y, %H:%M:%S}")  # fmt: skip
    level = two.selectbox("Level", ["INFO", "WARNING", "ERROR"], index=None, placeholder="All levels")
    stage = three.selectbox("Step", STAGES, index=None, placeholder="All steps")
    search = four.text_input("Message contains", max_chars=100)

logs = list_logs(run_id, level, stage, search or None, limit=500)
logs["logged_at"] = ui.local_time(logs["logged_at"]) if len(logs) else pd.Series(dtype="datetime64[ns]")
with ui.card("logs"):
    errors = int((logs["level"] == "ERROR").sum())
    st.caption(
        f"{len(logs):,} entries, newest first"
        + (f", {errors} errors" if errors else "")
        + (". Showing the latest 500." if len(logs) == 500 else ".")
    )
    if logs.empty:
        st.write("No entries match these filters.")
    else:
        ui.table(
            logs,
            {
                "logged_at": st.column_config.DatetimeColumn("Time", format="DD MMM, HH:mm:ss", width=130),
                "level": st.column_config.TextColumn("Level", width="small"),
                "stage": st.column_config.TextColumn("Step", width=115),
                "message": st.column_config.TextColumn("Message", width="large"),
                "records": st.column_config.NumberColumn("Records", format="%,d", width="small"),
                "duration_seconds": st.column_config.NumberColumn("Seconds", format="%.2f", width="small"),
            },
            height=560,
        )
        ui.download_csv(logs, "pipeline_logs")
