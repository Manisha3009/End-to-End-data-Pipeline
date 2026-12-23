"""Metrics checked against numbers worked out by hand from the small dataset (see conftest.py).

WEB-1  1 Feb 2025  CUST-1 South  2 x 500 - 10 % + 1 x 1000 = 1900
WEB-2 15 Feb 2025  CUST-2 West   cancelled, so never counted
WEB-3 10 Mar 2025  CUST-1 South  3 x 1000 = 3000
"""

import io
from datetime import date

import numpy as np
import pandas as pd
import pytest

from analytics import insights, metrics, reports
from analytics.metrics import Filters


def test_kpis(loaded):
    assert metrics.kpis(engine=loaded) == {
        "total_revenue": 4900.0,
        "gross_profit": 1900.0 - (2 * 300 + 600) + 3000 - 3 * 600,
        "units_sold": 6,
        "total_orders": 2,
        "total_customers": 1,
        "average_order_value": 2450.0,
        "gross_margin_pct": round(100 * 1900 / 4900, 2),
    }


@pytest.mark.parametrize(
    ("filters", "revenue"),
    [
        (Filters(start_date=date(2025, 3, 1)), 3000),
        (Filters(end_date=date(2025, 2, 28)), 1900),
        (Filters(regions=("South", "North")), 4900),
        (Filters(regions=("West",)), 0),
        (Filters(categories=("Sports",)), 4000),
        (Filters(channels=("store",)), 0),
        (Filters(regions=("South'; DROP TABLE orders; --",)), 0),
    ],
)
def test_filters_and_injection_attempt(loaded, filters, revenue):
    assert metrics.kpis(filters, loaded)["total_revenue"] == revenue
    assert metrics.kpis(engine=loaded)["total_orders"] == 2


def test_change_is_left_out_when_the_earlier_period_has_no_data(loaded):
    result = metrics.kpis_with_change(Filters(date(2025, 2, 1), date(2025, 3, 10)), loaded)
    assert result["total_revenue"] == {"value": 4900.0, "change_pct": None}


def test_monthly_revenue_marks_partial_months_and_gives_them_no_growth(loaded):
    frame = metrics.monthly_revenue(engine=loaded)
    assert frame["month"].tolist() == ["2025-02", "2025-03"]
    assert frame["revenue"].tolist() == [1900, 3000]
    assert frame["is_complete"].tolist() == [True, False]  # the data stops on 10 March
    assert frame["growth_pct"].isna().all()


def test_daily_revenue_counts_days_without_sales_as_zero(loaded):
    frame = metrics.daily_revenue(engine=loaded)
    assert len(frame) == 38 and frame["revenue"].sum() == 4900 and (frame["revenue"] == 0).sum() == 36


def test_product_ranking(loaded):
    frame = metrics.product_performance(engine=loaded)
    assert frame[["product_name", "revenue", "revenue_rank", "category_rank"]].values.tolist() == [
        ["Yoga Mat", 4000, 1, 1],
        ["Steel Bottle", 900, 2, 1],
    ]


def test_region_and_status(loaded):
    assert metrics.regional_performance(engine=loaded)[["region", "revenue", "revenue_share_pct"]].values.tolist() == [
        ["South", 4900, 100]
    ]
    status = metrics.order_status(engine=loaded).set_index("status")["orders"].to_dict()
    assert status == {"delivered": 1, "cancelled": 1, "shipped": 1}


def test_grouping_accepts_known_columns_only(loaded):
    with pytest.raises(ValueError, match="Cannot group by"):
        metrics._performance_by("region; DROP TABLE orders", None, loaded)


def test_every_metric_copes_with_an_empty_warehouse(engine):
    assert metrics.data_period(engine) is None and metrics.kpis(engine=engine)["total_revenue"] == 0
    for function in (
        metrics.monthly_revenue, metrics.daily_revenue, metrics.weekday_pattern, metrics.product_performance,
        metrics.regional_performance, metrics.customer_rfm, metrics.customer_segments, metrics.new_and_returning, insights.unusual_days,
    ):  # fmt: skip
        assert function(engine=engine).empty
    assert not insights.forecast_revenue(engine=engine).available and insights.key_findings(engine=engine) == []


def fake_buyers(monkeypatch, records):
    frame = pd.DataFrame(records, columns=["customer_id", "last_order", "frequency", "monetary"])
    frame = frame.assign(full_name="x", region="South", state="Kerala", first_order=frame["last_order"])
    monkeypatch.setattr(metrics, "_run", lambda *_a, **_k: frame.copy())
    monkeypatch.setattr(metrics, "data_period", lambda _e=None: (date(2024, 1, 1), date(2025, 12, 31)))


def test_rfm_segments(monkeypatch):
    fake_buyers(
        monkeypatch,
        [("star", "2025-12-30", 20, 90000), ("quiet", "2025-01-10", 15, 70000), ("first", "2025-12-29", 1, 500),
         ("gone", "2024-02-01", 1, 300), ("mid", "2025-08-01", 5, 9000)],
    )  # fmt: skip
    segments = metrics.customer_rfm().set_index("customer_id")["segment"].to_dict()
    assert segments == {"star": "Champions", "quiet": "At risk", "first": "New", "gone": "Lapsed", "mid": "Loyal"}


def test_equal_customers_get_equal_scores(monkeypatch):
    fake_buyers(monkeypatch, [(f"c{i}", "2025-06-01", 2, 1000) for i in range(10)])
    assert metrics.customer_rfm()["segment"].nunique() == 1


def monthly_history(months: int, revenue) -> pd.DataFrame:
    index = pd.period_range("2024-01", periods=months, freq="M")
    return pd.DataFrame(
        {"month": index.astype(str), "revenue": revenue(np.arange(months), index.month), "is_complete": True}
    )


def test_forecast_recovers_a_known_trend_and_season(monkeypatch):
    def known(n, month):
        return 1000 * np.exp(0.02 * n + 0.2 * np.sin(2 * np.pi * month / 12))

    monkeypatch.setattr(insights, "monthly_revenue", lambda *_a: monthly_history(24, known))
    result = insights.forecast_revenue()
    expected = known(np.arange(24, 27), np.array([1, 2, 3]))
    assert result.points["forecast"].to_numpy() == pytest.approx(expected, rel=0.001)
    assert result.points["month"].tolist() == ["2026-01", "2026-02", "2026-03"]
    assert result.error_pct == 0 and result.baseline_error_pct > 0


def test_forecast_declines_when_history_is_short(monkeypatch):
    monkeypatch.setattr(insights, "monthly_revenue", lambda *_a: monthly_history(8, lambda n, _m: 1000.0 + n))
    result = insights.forecast_revenue()
    assert not result.available and "has 8" in result.reason


def test_unusual_days_finds_a_planted_spike(monkeypatch):
    values = np.random.default_rng(1).normal(1000, 50, 90)
    values[40] = 5000
    daily = pd.DataFrame({"order_date": pd.date_range("2025-01-01", periods=90), "revenue": values})
    monkeypatch.setattr(insights, "daily_revenue", lambda *_a: daily.copy())
    found = insights.unusual_days()
    assert found.iloc[0]["order_date"] == pd.Timestamp("2025-02-10") and found.iloc[0]["direction"] == "spike"


@pytest.mark.parametrize(
    ("value", "symbol", "text"),
    [
        (32340930, "₹", "₹3.23 Cr"),
        (410000, "₹", "₹4.1 L"),
        (3890, "₹", "₹3,890"),
        (-250000, "₹", "-₹2.5 L"),
        (1500000, "$", "$1.50M"),
    ],
)
def test_money_format(value, symbol, text):
    assert insights.format_money(value, symbol).replace("\u00a0", " ") == text


def test_excel_report_opens_and_agrees_with_the_kpis(loaded):
    sheets = pd.read_excel(io.BytesIO(reports.business_report(engine=loaded)), sheet_name=None)
    assert {"Summary", "Monthly revenue", "Products", "Regions", "Customer segments"} <= set(sheets)
    summary = sheets["Summary"].set_index("Item")["Value"]
    assert float(summary["Total revenue"]) == 4900 == sheets["Monthly revenue"]["Revenue"].sum()


def test_downloads_cannot_carry_formulas():
    text = reports.to_csv(pd.DataFrame({"name": ["=HYPERLINK(1)", "@cmd", "Asha"], "n": [-1, 2, 3]})).decode(
        "utf-8-sig"
    )
    assert "'=HYPERLINK(1),-1" in text and "'@cmd" in text and "\nAsha,3" in text.replace("\r", "")
