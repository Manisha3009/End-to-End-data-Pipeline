"""Page 1: the state of the business on one screen."""

import streamlit as st

from app.components import charts, data, ui
from app.components.filters import filter_row
from monitoring.pipeline_monitor import list_runs

ui.page_header(
    "Executive Overview", "Revenue counts order lines after discount, without cancelled and returned orders."
)
ui.require_data()
filters = filter_row()

kpis = data.metric("kpis", filters)
monthly = data.metric("monthly", filters)
if monthly.empty:
    st.info("No sales match these filters. Widen the period or remove a filter.")
    st.stop()
complete = monthly[monthly["is_complete"].astype(bool)]


def kpi(column, label: str, name: str, text: str, trend: str | None = None) -> None:
    change = kpis[name]["change_pct"]
    column.metric(
        label, text, None if change is None else f"{change:+.1f}%", border=True,
        chart_data=complete[trend].tolist() if trend and len(complete) > 1 else None,
        help="Change against the period of equal length just before" if change is not None else None,
    )  # fmt: skip


row = st.columns(4)
kpi(row[0], "Total revenue", "total_revenue", ui.money(kpis["total_revenue"]["value"]), "revenue")
kpi(row[1], "Total orders", "total_orders", f"{kpis['total_orders']['value']:,}", "orders")
kpi(row[2], "Customers who bought", "total_customers", f"{kpis['total_customers']['value']:,}", "customers")
kpi(
    row[3],
    "Average order value",
    "average_order_value",
    ui.money(kpis["average_order_value"]["value"]),
    "average_order_value",
)

left, right = st.columns([1.75, 1])
with left, ui.card("monthly", "Monthly revenue", "Pale bars are months the selected period only partly covers."):
    ui.chart(charts.monthly_bars(monthly, height=400), "overview_monthly", "Bar chart of revenue per month")
with right, ui.card("findings", "Key findings", "Written by fixed rules from the figures on this page."):
    for finding in data.metric("findings", filters):
        st.markdown(f"- {finding}")

left, middle, right = st.columns(3)
categories = data.metric("categories", filters)
with left, ui.card("category", "Revenue by category"):
    notes = [f"{s:.1f}% of revenue" for s in categories["revenue_share_pct"]]
    ui.chart(charts.ranked_bars(categories["category"], categories["revenue"], notes, height=250), "overview_category",
             "Bar chart of revenue by category")  # fmt: skip
regions = data.metric("regions", filters)
with middle, ui.card("region", "Revenue by region"):
    notes = [
        f"{s:.1f}% of revenue, {c:,} customers"
        for s, c in zip(regions["revenue_share_pct"], regions["customers"], strict=True)
    ]
    ui.chart(charts.ranked_bars(regions["region"], regions["revenue"], notes, height=250), "overview_region",
             "Bar chart of revenue by region")  # fmt: skip
with right, ui.card("pipeline", "Data freshness"):
    latest = list_runs(limit=1).iloc[0]
    ui.status_badge(latest["status"])
    st.markdown(
        f"Last run **{ui.local_time(latest[['started_at']]).iloc[0]:%d %b %Y, %H:%M}**, "
        f"{latest['duration_seconds'] or 0:.1f} seconds."
    )
    first, last = data.period(data.data_version())
    st.markdown(f"Orders from **{first:%d %b %Y}** to **{last:%d %b %Y}**.")
    st.markdown(
        f"Gross margin in this period: **{kpis['gross_margin_pct']['value']:.1f}%** on "
        f"**{kpis['units_sold']['value']:,}** units."
    )

with ui.card("reports", "Reports", "Both files use the filters above."):
    one, two, _ = st.columns([1, 1, 2])
    with one:
        st.download_button(
            "Full report (Excel)", lambda: data.metric("report", filters), "business_report.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            icon=":material/download:", type="primary", on_click="ignore",
        )  # fmt: skip
    with two:
        ui.download_csv(monthly, "monthly_revenue", "Monthly revenue (CSV)")
