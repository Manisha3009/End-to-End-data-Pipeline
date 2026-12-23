"""Building blocks shared by the pages."""

from collections.abc import Iterator
from contextlib import contextmanager

import pandas as pd
import streamlit as st

from analytics.insights import format_money
from analytics.reports import to_csv
from app.components import data
from app.components.auth import actions_unlocked
from app.components.charts import CONFIG
from app.components.theme import STATUS_STYLE
from config.settings import get_settings
from pipeline.errors import PipelineBusyError
from pipeline.orchestrator import run_pipeline


def page_header(title: str, subtitle: str) -> None:
    st.title(title, anchor=False)
    st.html(f'<p class="page-subtitle">{subtitle}</p>')


@contextmanager
def card(key: str, title: str | None = None, caption: str | None = None) -> Iterator[None]:
    """White panel. `key` must be unique on the page. Panels side by side get the same height."""
    with st.container(key=f"card_{key}", gap="small", height="stretch"):
        if title:
            st.subheader(title, anchor=False)
        if caption:
            st.caption(caption)
        yield


def chart(figure, key: str, description: str) -> None:
    """`description` is read out by screen readers."""
    st.plotly_chart(figure, theme=None, config=CONFIG, key=key, alt=description)


def status_badge(status: str) -> None:
    color, icon = STATUS_STYLE.get(status, ("gray", ":material/help:"))
    st.badge(status.title(), color=color, icon=icon)


def money(value: float) -> str:
    return format_money(value)


def local_time(values: pd.Series) -> pd.Series:
    """Stored as UTC, shown in the configured time zone."""
    zone = get_settings().display_timezone
    return pd.to_datetime(values, utc=True).dt.tz_convert(zone).dt.tz_localize(None)


def table(frame: pd.DataFrame, columns: dict | None = None, height: int | str = "auto", key: str | None = None) -> None:
    order = list(columns) if columns else None
    st.dataframe(
        frame, hide_index=True, column_config=columns, column_order=order, height=height, key=key, placeholder=""
    )


def download_csv(frame: pd.DataFrame, name: str, label: str = "Download CSV", key: str | None = None) -> None:
    st.download_button(
        label,
        to_csv(frame),
        f"{name}.csv",
        "text/csv",
        icon=":material/download:",
        on_click="ignore",
        key=key or f"dl_{name}",
    )


def rupee_column(label: str, **options):
    """Full amounts in tables, so they can be compared digit by digit."""
    return st.column_config.NumberColumn(label, format=f"{get_settings().currency_symbol} %,.0f", **options)


def require_data() -> None:
    """Stop the page with a helpful message while the warehouse is empty."""
    if data.period(data.data_version()) is not None:
        return
    with card("empty", "No orders loaded yet"):
        st.write(
            "Run `python scripts/setup_demo.py` to load the sample data, or upload your own files on the "
            "**Data Ingestion** page and start a run."
        )
    st.stop()


def run_button(key: str) -> None:
    """Start the pipeline and show the outcome. Locked for visitors who are not admin."""
    unlocked = actions_unlocked()
    if st.button(
        "Run pipeline", type="primary", icon=":material/play_arrow:", key=key, disabled=not unlocked,
        help=None if unlocked else "Only an admin can start a run",
    ):  # fmt: skip
        with st.spinner("Running: extract, validate, transform, load"):
            try:
                summary = run_pipeline("dashboard")
            except PipelineBusyError as error:
                st.warning(str(error))
                return
        counters = summary.counters
        message = (
            f"Run finished: {counters.records_inserted:,} new, {counters.records_updated:,} updated, "
            f"{counters.records_unchanged:,} unchanged, {counters.records_failed:,} rejected."
        )
        if summary.errors:
            message += " " + " ".join(summary.errors)
        st.session_state["run_message"] = (summary.status, message)
        st.rerun()


def show_run_message() -> None:
    """Shown after the rerun, so the numbers on the page already include the new run."""
    if "run_message" in st.session_state:
        status, message = st.session_state.pop("run_message")
        {"success": st.success, "partial": st.warning}.get(status, st.error)(message)
