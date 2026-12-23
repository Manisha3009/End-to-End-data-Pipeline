"""Pieces shared by several routes."""

from datetime import date
from typing import Annotated, Any

import pandas as pd
from fastapi import Depends, HTTPException, Query, status

from analytics.metrics import Filters


def analytics_filters(
    start_date: Annotated[date | None, Query(description="First order date to include (YYYY-MM-DD)")] = None,
    end_date: Annotated[date | None, Query(description="Last order date to include (YYYY-MM-DD)")] = None,
    region: Annotated[list[str] | None, Query(description="Repeat for several regions", max_length=20)] = None,
    channel: Annotated[list[str] | None, Query(description="web, marketplace, store", max_length=10)] = None,
    category: Annotated[list[str] | None, Query(description="Repeat for several categories", max_length=50)] = None,
) -> Filters:
    if start_date and end_date and start_date > end_date:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "start_date must not be after end_date")
    return Filters(start_date, end_date, tuple(region or ()), tuple(channel or ()), tuple(category or ()))


AnalyticsFilters = Annotated[Filters, Depends(analytics_filters)]
Limit = Annotated[int, Query(ge=1, le=500, description="Rows to return")]
Offset = Annotated[int, Query(ge=0, description="Rows to skip")]


def to_rows(frame: pd.DataFrame) -> list[dict[str, Any]]:
    """DataFrame to JSON-ready rows. JSON has no NaN, so missing values become null."""
    return frame.astype(object).where(frame.notna(), None).to_dict("records")
