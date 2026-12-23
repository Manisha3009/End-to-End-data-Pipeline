from datetime import date

from pydantic import BaseModel, Field


class Kpi(BaseModel):
    value: float
    change_pct: float | None = Field(description="Against the period just before; null when it is not covered by data")


class SummaryOut(BaseModel):
    currency_symbol: str
    data_from: date | None
    data_to: date | None
    kpis: dict[str, Kpi]
    findings: list[str]


class MonthlyRevenueOut(BaseModel):
    month: str = Field(examples=["2026-11"])
    revenue: float
    orders: int
    customers: int
    average_order_value: float | None
    is_complete: bool
    growth_pct: float | None


class ProductOut(BaseModel):
    revenue_rank: int
    category_rank: int
    product_id: str
    product_name: str
    category: str
    brand: str
    units_sold: int
    orders: int
    revenue: float
    profit: float
    revenue_share_pct: float
    margin_pct: float | None


class RegionOut(BaseModel):
    region: str
    revenue: float
    profit: float
    units_sold: int
    orders: int
    customers: int
    revenue_share_pct: float
    average_order_value: float
    revenue_per_customer: float


class SegmentOut(BaseModel):
    segment: str
    customers: int
    revenue: float
    average_orders: float
    average_recency_days: float
    customer_share_pct: float
    revenue_share_pct: float


class DailyRevenueOut(BaseModel):
    order_date: date
    revenue: float
    orders: int
    average_7d: float | None
    average_28d: float | None


class ForecastPoint(BaseModel):
    month: str
    forecast: float
    low: float
    high: float


class ForecastOut(BaseModel):
    available: bool
    reason: str
    error_pct: float | None = Field(description="Average error on three months hidden from the model")
    baseline_error_pct: float | None = Field(description="The same for simply repeating the last known month")
    points: list[ForecastPoint]
