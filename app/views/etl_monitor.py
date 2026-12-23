"""Page 3: is the pipeline healthy?"""

import pandas as pd
import streamlit as st

from app.components import charts, ui
from app.components.theme import CLAY, GREEN, MUTED, OCHRE
from monitoring.pipeline_monitor import list_logs, list_runs, run_statistics

heading, action = st.columns([4, 1], vertical_alignment="center")
with heading:
    ui.page_header("ETL Pipeline Monitor", "Every run, what it processed and how long each step took.")
with action, st.container(horizontal_alignment="right"):
    ui.run_button("run_from_monitor")
ui.show_run_message()

runs = list_runs(limit=100)
if runs.empty:
    with ui.card("none", "No runs yet"):
        st.write("Press **Run pipeline**, or run `python scripts/setup_demo.py` to load the sample data.")
    st.stop()

statistics = run_statistics()
row = st.columns(4)
rate = statistics["run_success_rate"]
row[0].metric("Runs", f"{statistics['total_runs']:,}", border=True)
row[1].metric(
    "Run success rate", "n/a" if rate is None else f"{rate:.0f}%", border=True, help="Finished runs without any error"
)
row[2].metric("Average duration", f"{statistics['average_duration_seconds'] or 0:.1f} s", border=True)
row[3].metric("Failed or partial", f"{statistics['failed'] + statistics['partial']:,}", border=True,
              help="Partial: some sources could not be read, the others were loaded")  # fmt: skip


def label(run_id: str) -> str:
    run = runs.set_index("run_id").loc[run_id]
    return f"{ui.local_time(pd.Series([run['started_at']])).iloc[0]:%d %b %Y, %H:%M:%S} · {run['triggered_by']} · {run['status']}"


with ui.card("run", "Run details"):
    # Start with the newest run that did something; an empty run has little to show.
    busy = runs[runs["records_inserted"] + runs["records_updated"] > 0]
    default = int(busy.index[0]) if len(busy) else 0
    chosen = st.selectbox("Run", runs["run_id"], index=default, format_func=label)
    run = runs.set_index("run_id").loc[chosen]
    badge, start, end, duration, success = st.columns(5, vertical_alignment="center")
    with badge:
        ui.status_badge(run["status"])
    times = ui.local_time(pd.Series([run["started_at"], run["finished_at"]]))
    start.markdown(f"Started  \n**{times[0]:%H:%M:%S}**")
    end.markdown(f"Ended  \n**{'still running' if pd.isna(times[1]) else f'{times[1]:%H:%M:%S}'}**")
    duration.markdown(
        f"Duration  \n**{'n/a' if pd.isna(run['duration_seconds']) else f'{run["duration_seconds"]:.1f} s'}**"
    )
    success.markdown(
        f"Record success rate  \n**{'n/a' if pd.isna(run['success_rate']) else f'{run["success_rate"]:.2f}%'}**"
    )
    if run["error_message"]:
        st.error(run["error_message"])

    left, right = st.columns([1, 1.45])
    with left:
        st.markdown("**Where the records went**")
        flow = pd.DataFrame(
            [
                ("Extracted", run["records_extracted"], MUTED),
                ("Duplicates removed", run["duplicates_removed"], OCHRE),
                ("Failed (quarantined)", run["records_failed"], CLAY),
                ("Transformed", run["records_transformed"], GREEN),
                ("Loaded: new", run["records_inserted"], GREEN),
                ("Loaded: updated", run["records_updated"], GREEN),
                ("Already up to date", run["records_unchanged"], MUTED),
            ],
            columns=["step", "records", "color"],
        )
        ui.chart(charts.ranked_bars(flow["step"], flow["records"], money=False, color=flow["color"].tolist(), height=270),
                 "etl_flow", "Records at each step of the run")  # fmt: skip
    with right:
        st.markdown("**Steps**")
        steps = list_logs(run_id=chosen, limit=500).iloc[::-1]
        steps = steps[steps["duration_seconds"].notna()]
        ui.table(
            steps,
            {
                "stage": "Step", "message": st.column_config.TextColumn("Result", width=290),
                "records": st.column_config.NumberColumn("Records", format="%,d"),
                "duration_seconds": st.column_config.NumberColumn("Seconds", format="%.2f"),
            },
            height=270,
        )  # fmt: skip

with ui.card("history", "Execution history"):
    history = runs.assign(
        started_at=ui.local_time(runs["started_at"]),
        finished_at=ui.local_time(runs["finished_at"]),
        error_message=runs["error_message"].fillna(""),
    )
    ui.table(
        history,
        {
            "started_at": st.column_config.DatetimeColumn("Started", format="DD MMM YYYY, HH:mm:ss"),
            "finished_at": st.column_config.DatetimeColumn("Ended", format="HH:mm:ss"),
            "status": "Status", "triggered_by": "Trigger",
            "duration_seconds": st.column_config.NumberColumn("Seconds", format="%.1f"),
            "records_extracted": st.column_config.NumberColumn("Extracted", format="%,d"),
            "records_transformed": st.column_config.NumberColumn("Transformed", format="%,d"),
            "records_loaded": st.column_config.NumberColumn("Loaded", format="%,d"),
            "records_failed": st.column_config.NumberColumn("Failed", format="%,d"),
            "success_rate": st.column_config.NumberColumn("Success rate", format="%.2f%%"),
            "error_message": "Error",
        },
    )  # fmt: skip
    ui.download_csv(history, "pipeline_runs")
