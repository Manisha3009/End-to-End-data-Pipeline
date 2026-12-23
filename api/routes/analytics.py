from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Query

from analytics import insights, metrics
from api.dependencies import AnalyticsFilters, Limit, to_rows
from api.schemas.analytics import (
    DailyRevenueOut,
    ForecastOut,
    MonthlyRevenueOut,
    ProductOut,
    RegionOut,
    SegmentOut,
    SummaryOut,
)
from config.settings import get_settings

router = APIRouter(prefix="/api/v1/analytics", tags=["Analytics"])


@router.get("/summary", summary="KPIs and key findings")
def summary(filters: AnalyticsFilters) -> SummaryOut:
    period = metrics.data_period()
    return SummaryOut(
        currency_symbol=get_settings().currency_symbol,
        data_from=period[0] if period else None,
        data_to=period[1] if period else None,
        kpis=metrics.kpis_with_change(filters),
        findings=insights.key_findings(filters) if period else [],
    )


@router.get("/monthly-revenue", summary="Revenue by month with growth")
def monthly_revenue(filters: AnalyticsFilters) -> list[MonthlyRevenueOut]:
    return to_rows(metrics.monthly_revenue(filters))


@router.get("/trends", summary="Daily revenue with moving averages")
def trends(filters: AnalyticsFilters) -> list[DailyRevenueOut]:
    frame = metrics.daily_revenue(filters)
    if not frame.empty:
        frame["order_date"] = frame["order_date"].dt.date
    return to_rows(frame)


@router.get("/products", summary="Products ranked by revenue")
def products(filters: AnalyticsFilters, limit: Limit = 20) -> list[ProductOut]:
    return to_rows(metrics.product_performance(filters, limit))


@router.get("/regions", summary="Revenue by region")
def regions(filters: AnalyticsFilters) -> list[RegionOut]:
    return to_rows(metrics.regional_performance(filters))


@router.get("/customer-segments", summary="RFM segments")
def customer_segments(filters: AnalyticsFilters) -> list[SegmentOut]:
    return to_rows(metrics.customer_segments(filters))


@router.get("/forecast", summary="Revenue forecast with its measured error")
def forecast(filters: AnalyticsFilters, months: Annotated[int, Query(ge=1, le=6)] = 3) -> ForecastOut:
    result = insights.forecast_revenue(filters, months)
    return ForecastOut(**{**asdict(result), "points": to_rows(result.points)})
