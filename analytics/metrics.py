"""Business metrics.

SQL does the joining, filtering and grouping inside the database. Pandas does the
steps that are awkward in SQL: growth rates, moving averages and RFM scoring.

One definition of a sale is used everywhere (`_SALES`): order lines whose order
was not cancelled or returned. Every revenue figure in the dashboard, the API and
the reports comes from it, so they always agree.
"""

from dataclasses import dataclass, fields
from datetime import date, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import Date, Engine, bindparam, text

from database.connection import get_engine

_SALES = """
WITH sales AS (
    SELECT o.order_id, o.order_date, o.order_month, o.day_of_week, o.sales_channel, o.customer_id,
           c.full_name, c.region, c.state, c.city,
           p.product_id, p.product_name, p.category, p.brand,
           i.quantity, i.line_total AS revenue,
           i.line_total - i.quantity * p.cost_price AS profit
    FROM order_items i
    JOIN orders o    ON o.order_id = i.order_id
    JOIN customers c ON c.customer_id = o.customer_id
    JOIN products p  ON p.product_id = i.product_id
    WHERE o.status NOT IN ('cancelled', 'returned')
    {filters}
)
"""


@dataclass(frozen=True)
class Filters:
    """What the user chose. Empty means "everything"."""

    start_date: date | None = None
    end_date: date | None = None
    regions: tuple[str, ...] = ()
    channels: tuple[str, ...] = ()
    categories: tuple[str, ...] = ()

    def without_dates(self) -> "Filters":
        return Filters(regions=self.regions, channels=self.channels, categories=self.categories)

    def between(self, start: date, end: date) -> "Filters":
        return Filters(start, end, self.regions, self.channels, self.categories)


# Each filter maps to one fixed SQL fragment. User values only ever travel as bound
# parameters, never as part of the SQL text, which is what prevents SQL injection.
_CONDITIONS = {
    "start_date": "AND o.order_date >= :start_date",
    "end_date": "AND o.order_date <= :end_date",
    "regions": "AND c.region IN :regions",
    "channels": "AND o.sales_channel IN :channels",
    "categories": "AND p.category IN :categories",
}


def _run(sql: str, filters: Filters | None = None, engine: Engine | None = None, **params) -> pd.DataFrame:
    values = {f.name: getattr(filters, f.name) for f in fields(Filters)} if filters else {}
    values = {name: value for name, value in values.items() if value}
    conditions = " ".join(_CONDITIONS[name] for name in values)
    statement = text(sql.replace("{filters}", conditions))
    statement = statement.bindparams(
        *(
            bindparam(name, expanding=True) if isinstance(value, tuple) else bindparam(name, type_=Date)
            for name, value in values.items()
        )
    )
    bound = {name: list(value) if isinstance(value, tuple) else value for name, value in values.items()}
    with (engine or get_engine()).connect() as connection:
        result = connection.execute(statement, {**bound, **params})
        return pd.DataFrame(result.fetchall(), columns=list(result.keys()))


def _numeric(frame: pd.DataFrame, *columns: str) -> pd.DataFrame:
    """PostgreSQL returns NUMERIC as Decimal. Pandas maths needs float."""
    for column in columns:
        frame[column] = pd.to_numeric(frame[column]).astype(float)
    return frame


def _share(values: pd.Series) -> pd.Series:
    total = values.sum()
    return (100 * values / total).round(1) if total else values * 0.0


# --------------------------------------------------------------------------- overview


def data_period(engine: Engine | None = None) -> tuple[date, date] | None:
    """First and last order date in the warehouse, or None when it is empty."""
    row = _run("SELECT MIN(order_date) AS first_day, MAX(order_date) AS last_day FROM orders", engine=engine).iloc[0]
    if row["first_day"] is None:
        return None
    return pd.Timestamp(row["first_day"]).date(), pd.Timestamp(row["last_day"]).date()


def filter_options(engine: Engine | None = None) -> dict[str, list[str]]:
    return {
        "regions": _run("SELECT DISTINCT region AS v FROM customers ORDER BY 1", engine=engine)["v"].tolist(),
        "channels": _run("SELECT DISTINCT sales_channel AS v FROM orders ORDER BY 1", engine=engine)["v"].tolist(),
        "categories": _run("SELECT DISTINCT category AS v FROM products ORDER BY 1", engine=engine)["v"].tolist(),
    }


def kpis(filters: Filters | None = None, engine: Engine | None = None) -> dict[str, float]:
    filters = filters or Filters()
    row = _run(
        _SALES
        + """
        SELECT COALESCE(SUM(revenue), 0)     AS total_revenue,
               COALESCE(SUM(profit), 0)      AS gross_profit,
               COALESCE(SUM(quantity), 0)    AS units_sold,
               COUNT(DISTINCT order_id)      AS total_orders,
               COUNT(DISTINCT customer_id)   AS total_customers
        FROM sales""",
        filters,
        engine,
    ).iloc[0]
    result = {name: float(value) for name, value in row.items()}
    result["average_order_value"] = result["total_revenue"] / result["total_orders"] if result["total_orders"] else 0.0
    result["gross_margin_pct"] = (
        100 * result["gross_profit"] / result["total_revenue"] if result["total_revenue"] else 0.0
    )
    for name in ("units_sold", "total_orders", "total_customers"):
        result[name] = int(result[name])
    return {name: round(value, 2) if isinstance(value, float) else value for name, value in result.items()}


def kpis_with_change(filters: Filters, engine: Engine | None = None) -> dict[str, dict[str, float | None]]:
    """Each KPI with its % change against the period of equal length just before.

    The change is None when the earlier period is not fully covered by data. Comparing
    two years with nothing would show growth that never happened.
    """
    current = kpis(filters, engine)
    previous: dict[str, float] = {}
    period = data_period(engine)
    if period and filters.start_date and filters.end_date:
        length = (filters.end_date - filters.start_date).days + 1
        start, end = filters.start_date - timedelta(days=length), filters.start_date - timedelta(days=1)
        if start >= period[0]:
            previous = kpis(filters.between(start, end), engine)
    # A percentage change of a percentage confuses everyone, so the margin is reported without one.
    comparable = {name for name in previous if previous[name] and not name.endswith("_pct")}
    return {
        name: {
            "value": value,
            "change_pct": round(100 * (value / previous[name] - 1), 1) if name in comparable else None,
        }
        for name, value in current.items()
    }


def order_status(filters: Filters | None = None, engine: Engine | None = None) -> pd.DataFrame:
    """All orders, including the cancelled and returned ones that revenue leaves out."""
    return _run(
        """
        SELECT o.status, COUNT(DISTINCT o.order_id) AS orders
        FROM orders o
        JOIN customers c        ON c.customer_id = o.customer_id
        LEFT JOIN order_items i ON i.order_id = o.order_id
        LEFT JOIN products p    ON p.product_id = i.product_id
        WHERE 1 = 1 {filters}
        GROUP BY o.status
        ORDER BY orders DESC""",
        filters or Filters(),
        engine,
    ).assign(share_pct=lambda d: _share(d["orders"]))


# --------------------------------------------------------------------------- time


def monthly_revenue(filters: Filters | None = None, engine: Engine | None = None) -> pd.DataFrame:
    """Revenue per calendar month with month-on-month growth.

    `is_complete` is False for a month the data or the filter only partly covers.
    Growth is left empty for those: 20 days compared with 31 always looks like a fall.
    """
    filters = filters or Filters()
    frame = _run(
        _SALES
        + """
        SELECT order_month AS month, SUM(revenue) AS revenue, COUNT(DISTINCT order_id) AS orders,
               COUNT(DISTINCT customer_id) AS customers
        FROM sales GROUP BY order_month ORDER BY order_month""",
        filters,
        engine,
    )
    columns = ["month", "revenue", "orders", "customers", "average_order_value", "is_complete", "growth_pct"]
    period = data_period(engine)
    if frame.empty or period is None:
        return pd.DataFrame(columns=columns)
    _numeric(frame, "revenue")

    # A month with no sales is a real zero, so give it a row.
    months = pd.period_range(frame["month"].iloc[0], frame["month"].iloc[-1], freq="M")
    frame = frame.set_index("month").reindex(months.astype(str), fill_value=0).rename_axis("month").reset_index()
    frame["average_order_value"] = (frame["revenue"] / frame["orders"].replace(0, np.nan)).round(2)

    first = pd.Timestamp(max(period[0], filters.start_date or period[0]))
    last = pd.Timestamp(min(period[1], filters.end_date or period[1]))
    frame["is_complete"] = (months.start_time >= first) & (months.end_time.normalize() <= last)
    comparable = frame["is_complete"] & frame["is_complete"].shift(fill_value=False)
    growth = 100 * frame["revenue"].pct_change()
    frame["growth_pct"] = growth.where(comparable).replace([np.inf, -np.inf], np.nan).round(1)
    return frame[columns]


def daily_revenue(filters: Filters | None = None, engine: Engine | None = None) -> pd.DataFrame:
    """Revenue per day with 7 and 28 day moving averages. Days without sales count as zero."""
    filters = filters or Filters()
    frame = _run(
        _SALES
        + """
        SELECT order_date, SUM(revenue) AS revenue, COUNT(DISTINCT order_id) AS orders
        FROM sales GROUP BY order_date ORDER BY order_date""",
        filters,
        engine,
    )
    if frame.empty:
        return pd.DataFrame(columns=["order_date", "revenue", "orders", "average_7d", "average_28d"])
    _numeric(frame, "revenue")
    frame["order_date"] = pd.to_datetime(frame["order_date"])
    days = pd.date_range(frame["order_date"].min(), frame["order_date"].max())
    frame = frame.set_index("order_date").reindex(days, fill_value=0).rename_axis("order_date").reset_index()
    frame["average_7d"] = frame["revenue"].rolling(7).mean().round(2)
    frame["average_28d"] = frame["revenue"].rolling(28).mean().round(2)
    return frame


def weekday_pattern(filters: Filters | None = None, engine: Engine | None = None) -> pd.DataFrame:
    """Average revenue on each day of the week."""
    daily = daily_revenue(filters, engine)
    if daily.empty:
        return pd.DataFrame(columns=["weekday", "average_revenue", "average_orders"])
    names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    grouped = daily.groupby(daily["order_date"].dt.dayofweek)[["revenue", "orders"]].mean().round(2)
    grouped = grouped.reindex(range(7), fill_value=0)
    return pd.DataFrame(
        {
            "weekday": names,
            "average_revenue": grouped["revenue"].to_numpy(),
            "average_orders": grouped["orders"].to_numpy(),
        }
    )


# --------------------------------------------------------------------------- products, regions, channels


def product_performance(filters: Filters | None = None, limit: int = 20, engine: Engine | None = None) -> pd.DataFrame:
    """Products ranked by revenue, overall and within their category (window functions)."""
    frame = _run(
        _SALES
        + """,
        per_product AS (
            SELECT product_id, product_name, category, brand, SUM(quantity) AS units_sold,
                   COUNT(DISTINCT order_id) AS orders, SUM(revenue) AS revenue, SUM(profit) AS profit
            FROM sales GROUP BY product_id, product_name, category, brand
        )
        SELECT RANK() OVER (ORDER BY revenue DESC) AS revenue_rank,
               RANK() OVER (PARTITION BY category ORDER BY revenue DESC) AS category_rank,
               per_product.*,
               100.0 * revenue / SUM(revenue) OVER () AS revenue_share_pct,
               CASE WHEN revenue > 0 THEN 100.0 * profit / revenue END AS margin_pct
        FROM per_product ORDER BY revenue DESC, product_id LIMIT :limit""",
        filters or Filters(),
        engine,
        limit=limit,
    )
    return _numeric(frame, "revenue", "profit", "revenue_share_pct", "margin_pct").round(2)


def _performance_by(column: str, filters: Filters | None, engine: Engine | None) -> pd.DataFrame:
    allowed = {"category", "region", "sales_channel"}
    if column not in allowed:  # the name goes into the SQL text, so it must come from this fixed list
        raise ValueError(f"Cannot group by '{column}'")
    frame = _run(
        _SALES
        + f"""
        SELECT {column}, SUM(revenue) AS revenue, SUM(profit) AS profit, SUM(quantity) AS units_sold,
               COUNT(DISTINCT order_id) AS orders, COUNT(DISTINCT customer_id) AS customers
        FROM sales GROUP BY {column} ORDER BY revenue DESC""",
        filters or Filters(),
        engine,
    )
    _numeric(frame, "revenue", "profit")
    frame["revenue_share_pct"] = _share(frame["revenue"])
    frame["average_order_value"] = (frame["revenue"] / frame["orders"].astype(float)).round(2)
    frame["revenue_per_customer"] = (frame["revenue"] / frame["customers"].astype(float)).round(2)
    return frame.round(2)


def category_performance(filters: Filters | None = None, engine: Engine | None = None) -> pd.DataFrame:
    return _performance_by("category", filters, engine)


def regional_performance(filters: Filters | None = None, engine: Engine | None = None) -> pd.DataFrame:
    return _performance_by("region", filters, engine)


def channel_performance(filters: Filters | None = None, engine: Engine | None = None) -> pd.DataFrame:
    return _performance_by("sales_channel", filters, engine)


def state_performance(filters: Filters | None = None, engine: Engine | None = None) -> pd.DataFrame:
    frame = _run(
        _SALES
        + """
        SELECT region, state, SUM(revenue) AS revenue, COUNT(DISTINCT order_id) AS orders,
               COUNT(DISTINCT customer_id) AS customers
        FROM sales GROUP BY region, state ORDER BY revenue DESC""",
        filters or Filters(),
        engine,
    )
    return _numeric(frame, "revenue")


def monthly_revenue_by_channel(filters: Filters | None = None, engine: Engine | None = None) -> pd.DataFrame:
    frame = _run(
        _SALES
        + """
        SELECT order_month AS month, sales_channel, SUM(revenue) AS revenue
        FROM sales GROUP BY order_month, sales_channel ORDER BY order_month""",
        filters or Filters(),
        engine,
    )
    return _numeric(frame, "revenue")


# --------------------------------------------------------------------------- customers


def customer_rfm(filters: Filters | None = None, engine: Engine | None = None) -> pd.DataFrame:
    """Score every buyer on Recency, Frequency and Monetary value, then name their segment."""
    filters = filters or Filters()
    frame = _run(
        _SALES
        + """
        SELECT customer_id, full_name, region, state, MIN(order_date) AS first_order, MAX(order_date) AS last_order,
               COUNT(DISTINCT order_id) AS frequency, SUM(revenue) AS monetary
        FROM sales GROUP BY customer_id, full_name, region, state""",
        filters,
        engine,
    )
    if frame.empty:
        return frame.assign(recency_days=[], r_score=[], f_score=[], m_score=[], segment=[])
    _numeric(frame, "monetary")
    for column in ("first_order", "last_order"):
        frame[column] = pd.to_datetime(frame[column])
    # Measure from the end of the data, not from today, or every customer drifts to "lapsed" as the data ages.
    period = data_period(engine)
    as_of = pd.Timestamp(filters.end_date or period[1])
    frame["recency_days"] = (min(as_of, pd.Timestamp(period[1])) - frame["last_order"]).dt.days

    frame["r_score"] = _quintile(-frame["recency_days"])
    frame["f_score"] = _quintile(frame["frequency"])
    frame["m_score"] = _quintile(frame["monetary"])
    recent, value = frame["r_score"], (frame["f_score"] + frame["m_score"]) / 2
    frame["segment"] = np.select(
        [
            (recent >= 4) & (value >= 4),
            (recent >= 3) & (value >= 3),
            (recent >= 4) & (frame["frequency"] == 1),
            (recent >= 3),
            (recent <= 2) & (value >= 3),
        ],
        ["Champions", "Loyal", "New", "Promising", "At risk"],
        default="Lapsed",
    )
    return frame.sort_values("monetary", ascending=False, ignore_index=True)


def _quintile(values: pd.Series) -> pd.Series:
    """1 (lowest fifth) to 5 (highest fifth). Ties share a score, so equal customers are treated equally."""
    return np.ceil(values.rank(pct=True, method="average") * 5).clip(1, 5).astype(int)


SEGMENT_ORDER = ["Champions", "Loyal", "New", "Promising", "At risk", "Lapsed"]


def customer_segments(filters: Filters | None = None, engine: Engine | None = None) -> pd.DataFrame:
    """One row per segment: size, value and how recently its members bought."""
    rfm = customer_rfm(filters, engine)
    if rfm.empty:
        return pd.DataFrame(columns=["segment", "customers", "revenue", "average_orders", "average_recency_days"])
    summary = rfm.groupby("segment").agg(
        customers=("customer_id", "count"),
        revenue=("monetary", "sum"),
        average_orders=("frequency", "mean"),
        average_recency_days=("recency_days", "mean"),
    )
    summary = summary.reindex([s for s in SEGMENT_ORDER if s in summary.index]).reset_index()
    summary["customer_share_pct"] = _share(summary["customers"])
    summary["revenue_share_pct"] = _share(summary["revenue"])
    return summary.round(1)


def new_and_returning(filters: Filters | None = None, engine: Engine | None = None) -> pd.DataFrame:
    """Buyers per month, split by whether it was their first ever purchase.

    "First" is judged on the full history, so the date filter is applied afterwards.
    Otherwise everyone would look new in the first month of any selected period.
    """
    filters = filters or Filters()
    frame = _run(
        _SALES
        + """,
        months AS (SELECT DISTINCT customer_id, order_month FROM sales),
        numbered AS (
            SELECT customer_id, order_month,
                   ROW_NUMBER() OVER (PARTITION BY customer_id ORDER BY order_month) AS nth_month
            FROM months
        )
        SELECT order_month AS month,
               SUM(CASE WHEN nth_month = 1 THEN 1 ELSE 0 END) AS new_customers,
               SUM(CASE WHEN nth_month > 1 THEN 1 ELSE 0 END) AS returning_customers
        FROM numbered GROUP BY order_month ORDER BY order_month""",
        filters.without_dates(),
        engine,
    )
    if filters.start_date:
        frame = frame[frame["month"] >= f"{filters.start_date:%Y-%m}"]
    if filters.end_date:
        frame = frame[frame["month"] <= f"{filters.end_date:%Y-%m}"]
    return frame.astype({"new_customers": int, "returning_customers": int}).reset_index(drop=True)
