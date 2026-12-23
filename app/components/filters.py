"""The filter row above every analytics page. Choices stay when moving between pages."""

from datetime import date

import pandas as pd
import streamlit as st

from analytics.metrics import Filters
from app.components import data

PERIODS = {"Last 3 months": 3, "Last 6 months": 6, "Last 12 months": 12, "All data": None, "Custom range": 0}


def _period_start(end: date, months: int, first: date) -> date:
    """12 months back from 30 Nov 2026 is 1 Dec 2025, so whole months stay whole."""
    start = (pd.Timestamp(end) + pd.Timedelta(days=1) - pd.DateOffset(months=months)).date()
    return max(start, first)


def filter_row() -> Filters:
    version = data.data_version()
    first, last = data.period(version)
    options = data.filter_options(version)
    with st.container(key="filters"):
        period, dates, region, channel, category = st.columns([1.05, 1.4, 1.1, 1.1, 1.2])
        choice = period.selectbox("Period", PERIODS, index=2, key="f_period", persist_state="session")
        months = PERIODS[choice]
        if months == 0:
            chosen = dates.date_input(
                "Date range", (_period_start(last, 12, first), last), min_value=first, max_value=last,
                format="DD/MM/YYYY", key="f_dates", persist_state="session",
            )  # fmt: skip
            # While the user has picked only the first day, Streamlit returns a single date.
            start, end = chosen if len(chosen) == 2 else (chosen[0] if chosen else first, last)
        else:
            start, end = (first if months is None else _period_start(last, months, first)), last
            dates.text_input(
                "Date range", f"{start:%d %b %y} – {end:%d %b %y}", disabled=True, key=f"range_{start}_{end}"
            )
        regions = region.multiselect(
            "Region", options["regions"], placeholder="All", key="f_region", persist_state="session"
        )
        channels = channel.multiselect(
            "Channel",
            options["channels"],
            placeholder="All",
            format_func=str.title,
            key="f_channel",
            persist_state="session",
        )
        categories = category.multiselect(
            "Category", options["categories"], placeholder="All", key="f_category", persist_state="session"
        )
    return Filters(start, end, tuple(regions), tuple(channels), tuple(categories))
