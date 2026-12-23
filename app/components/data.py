"""Cached access to the data layer.

Streamlit reruns the whole page on every click. Caching keeps that cheap. Each
cached function takes `version`, which changes when a pipeline run finishes, so
new data shows up at once instead of after a timeout.
"""

import pandas as pd
import streamlit as st

from analytics import insights, metrics, reports
from analytics.metrics import Filters
from database import explorer
from database.init_db import init_database
from monitoring import pipeline_monitor


@st.cache_resource(show_spinner=False)
def prepare_database() -> bool:
    """Create missing tables once per server start."""
    init_database()
    return True


def data_version() -> str:
    latest = pipeline_monitor.list_runs(limit=1)
    return "empty" if latest.empty else f"{latest.iloc[0]['run_id']}:{latest.iloc[0]['status']}"


@st.cache_data(ttl=600, show_spinner=False)
def period(version: str):
    return metrics.data_period()


@st.cache_data(ttl=600, show_spinner=False)
def filter_options(version: str) -> dict[str, list[str]]:
    return metrics.filter_options()


_METRICS = {
    "kpis": metrics.kpis_with_change,
    "monthly": metrics.monthly_revenue,
    "daily": metrics.daily_revenue,
    "weekday": metrics.weekday_pattern,
    "products": metrics.product_performance,
    "categories": metrics.category_performance,
    "regions": metrics.regional_performance,
    "states": metrics.state_performance,
    "channels": metrics.channel_performance,
    "channel_months": metrics.monthly_revenue_by_channel,
    "status": metrics.order_status,
    "rfm": metrics.customer_rfm,
    "segments": metrics.customer_segments,
    "new_returning": metrics.new_and_returning,
    "forecast": insights.forecast_revenue,
    "unusual": insights.unusual_days,
    "findings": insights.key_findings,
    "report": reports.business_report,
}


@st.cache_data(ttl=600, max_entries=300, show_spinner=False)
def _cached(name: str, filters: Filters, version: str):
    return _METRICS[name](filters)


def metric(name: str, filters: Filters):
    """`metric("monthly", filters)` runs analytics.metrics.monthly_revenue(filters), cached."""
    return _cached(name, filters, data_version())


@st.cache_data(ttl=600, show_spinner=False)
def table_overview(version: str) -> pd.DataFrame:
    return explorer.table_overview()
