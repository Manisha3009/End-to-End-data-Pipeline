"""Statistics on top of the metrics: a short forecast, unusual days and plain-language findings.

These are transparent statistical methods, not machine learning models or AI. Each
one reports how far it can be trusted.
"""

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from sqlalchemy import Engine

from analytics.metrics import (
    Filters,
    category_performance,
    customer_segments,
    daily_revenue,
    monthly_revenue,
    order_status,
    regional_performance,
)
from config.settings import get_settings

MIN_MONTHS = 15  # a yearly cycle needs more than a year of history
HOLDOUT = 3
Z_80 = 1.2816  # 80 % of a normal distribution lies within this many standard deviations


# --------------------------------------------------------------------------- number formatting


def format_money(value: float, symbol: str | None = None) -> str:
    """₹3.23 Cr / ₹4.1 L for rupees, $3.2M / $41K for anything else. The space never breaks across lines."""
    symbol = get_settings().currency_symbol if symbol is None else symbol
    size, sign = abs(value), "-" if value < 0 else ""
    units = [(1e7, "\u00a0Cr", 2), (1e5, "\u00a0L", 1)] if symbol == "₹" else [(1e6, "M", 2), (1e4, "K", 1)]
    for limit, suffix, digits in units:
        if size >= limit:
            divisor = 1e3 if suffix == "K" else limit
            return f"{sign}{symbol}{size / divisor:,.{digits}f}{suffix}"
    return f"{sign}{symbol}{size:,.0f}"


# --------------------------------------------------------------------------- forecast


@dataclass
class Forecast:
    available: bool
    reason: str = ""
    points: pd.DataFrame = field(default_factory=pd.DataFrame)  # month, forecast, low, high
    error_pct: float | None = None  # average error on months the model had not seen
    baseline_error_pct: float | None = None  # the same for "next month equals this month"


def _design(positions: np.ndarray, month_numbers: np.ndarray) -> np.ndarray:
    """Straight-line trend plus one yearly wave."""
    angle = 2 * np.pi * month_numbers / 12
    return np.column_stack([np.ones(len(positions)), positions, np.sin(angle), np.cos(angle)])


def _fit_predict(revenue: np.ndarray, months: pd.PeriodIndex, ahead: int) -> tuple[pd.PeriodIndex, np.ndarray, float]:
    """Least squares on log(revenue), so effects are percentages and forecasts stay positive."""
    n = len(revenue)
    x = _design(np.arange(n), months.month.to_numpy())
    y = np.log(revenue)
    coefficients, *_ = np.linalg.lstsq(x, y, rcond=None)
    spread = float(np.sqrt(np.sum((y - x @ coefficients) ** 2) / (n - x.shape[1])))
    future = pd.period_range(months[-1] + 1, periods=ahead, freq="M")
    return future, np.exp(_design(np.arange(n, n + ahead), future.month.to_numpy()) @ coefficients), spread


def forecast_revenue(filters: Filters | None = None, months_ahead: int = 3, engine: Engine | None = None) -> Forecast:
    """Forecast the next months and state the error measured on held-out months."""
    history = monthly_revenue(filters, engine)
    history = history[history["is_complete"].astype(bool)] if not history.empty else history
    if len(history) < MIN_MONTHS:
        return Forecast(False, f"Needs {MIN_MONTHS} complete months of data; this selection has {len(history)}.")
    if (history["revenue"] <= 0).any():
        return Forecast(False, "Some months have no revenue, so a percentage-based trend cannot be fitted.")

    revenue = history["revenue"].to_numpy(dtype=float)
    months = pd.PeriodIndex(history["month"], freq="M")

    # Honest test: hide the last 3 months, forecast them, compare. Then refit on everything.
    actual = revenue[-HOLDOUT:]
    _, predicted, _ = _fit_predict(revenue[:-HOLDOUT], months[:-HOLDOUT], HOLDOUT)
    error = float(np.mean(np.abs(predicted / actual - 1)) * 100)
    baseline = float(np.mean(np.abs(revenue[-HOLDOUT - 1] / actual - 1)) * 100)

    future, values, spread = _fit_predict(revenue, months, months_ahead)
    points = pd.DataFrame(
        {
            "month": future.astype(str),
            "forecast": values.round(2),
            "low": (values * np.exp(-Z_80 * spread)).round(2),
            "high": (values * np.exp(Z_80 * spread)).round(2),
        }
    )
    return Forecast(True, "", points, round(error, 1), round(baseline, 1))


# --------------------------------------------------------------------------- unusual days


def unusual_days(
    filters: Filters | None = None, threshold: float = 4.0, window: int = 29, engine: Engine | None = None
) -> pd.DataFrame:
    """Days far from their surroundings, measured with median and MAD.

    The mean and standard deviation would be pulled towards the very spikes being
    looked for. The median and the median absolute deviation are not.
    """
    daily = daily_revenue(filters, engine)
    columns = ["order_date", "revenue", "expected", "score", "direction"]
    if len(daily) < window:
        return pd.DataFrame(columns=columns)
    rolling = daily["revenue"].rolling(window, center=True, min_periods=window // 2)
    daily["expected"] = rolling.median().round(2)
    spread = (
        rolling.apply(lambda v: np.median(np.abs(v - np.median(v))), raw=True) * 1.4826
    )  # MAD -> standard deviation
    daily["score"] = ((daily["revenue"] - daily["expected"]) / spread.replace(0, np.nan)).round(1)
    unusual = daily[daily["score"].abs() >= threshold].copy()
    unusual["direction"] = np.where(unusual["score"] > 0, "spike", "drop")
    return unusual.sort_values("score", key=abs, ascending=False)[columns].reset_index(drop=True)


# --------------------------------------------------------------------------- findings in words


def key_findings(filters: Filters | None = None, engine: Engine | None = None) -> list[str]:
    """A few sentences built by fixed rules from the numbers above."""
    findings = []
    months = monthly_revenue(filters, engine)
    complete = months[months["is_complete"].astype(bool)] if not months.empty else months
    if len(complete) >= 2 and pd.notna(complete.iloc[-1]["growth_pct"]):
        last = complete.iloc[-1]
        name = pd.Period(last["month"]).strftime("%B %Y")
        direction = "up" if last["growth_pct"] >= 0 else "down"
        sentence = f"{name} brought in {format_money(last['revenue'])}, {direction} {abs(last['growth_pct']):.1f}% on the month before"
        year_ago = complete[complete["month"] == str(pd.Period(last["month"]) - 12)]
        if len(year_ago) and year_ago.iloc[0]["revenue"] > 0:
            yearly = 100 * (last["revenue"] / year_ago.iloc[0]["revenue"] - 1)
            sentence += f" and {'up' if yearly >= 0 else 'down'} {abs(yearly):.1f}% on the same month last year"
        findings.append(sentence + ".")

    categories = category_performance(filters, engine)
    if len(categories) >= 2:
        top = categories.iloc[0]
        findings.append(f"{top['category']} is the largest category with {top['revenue_share_pct']:.0f}% of revenue.")
    regions = regional_performance(filters, engine)
    if len(regions) >= 2:
        best = regions.sort_values("revenue_per_customer", ascending=False).iloc[0]
        findings.append(
            f"{regions.iloc[0]['region']} sells the most ({regions.iloc[0]['revenue_share_pct']:.0f}% of revenue); "
            f"{best['region']} earns the most per customer ({format_money(best['revenue_per_customer'])})."
        )
    segments = customer_segments(filters, engine).set_index("segment")
    if "At risk" in segments.index:
        risk = segments.loc["At risk"]
        findings.append(
            f"{int(risk['customers']):,} valuable customers have gone quiet (last order {risk['average_recency_days']:.0f} days ago "
            f"on average). They account for {risk['revenue_share_pct']:.0f}% of revenue."
        )
    status = order_status(filters, engine).set_index("status")["share_pct"]
    lost = status.get("cancelled", 0) + status.get("returned", 0)
    if lost:
        findings.append(f"{lost:.1f}% of orders were cancelled or returned.")
    return findings
