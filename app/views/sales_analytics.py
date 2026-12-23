"""Page 6: when, where and what sells."""

import streamlit as st

from app.components import charts, data, ui
from app.components.filters import filter_row
from app.components.theme import CHANNEL_COLORS

ui.page_header("Sales Analytics", "Growth, trend and forecast, then products, channels and regions.")
ui.require_data()
filters = filter_row()

monthly = data.metric("monthly", filters)
if monthly.empty:
    st.info("No sales match these filters. Widen the period or remove a filter.")
    st.stop()

trend_tab, product_tab, place_tab = st.tabs(["Trend and forecast", "Products", "Channels and regions"])

with trend_tab:
    # A forecast needs the full history, so it ignores the date filter but respects the others.
    forecast = data.metric("forecast", filters.without_dates())
    with ui.card("forecast", "Monthly revenue and three-month forecast"):
        if forecast.available:
            better = forecast.error_pct < forecast.baseline_error_pct
            st.caption(
                f"Method: straight-line trend plus a yearly wave. Tested on three months it had not seen, it was off by "
                f"{forecast.error_pct:.0f}% on average. Simply repeating the last month was off by "
                f"{forecast.baseline_error_pct:.0f}%, so the method is {'more' if better else 'NOT more'} accurate here."
            )
        else:
            st.caption(f"No forecast: {forecast.reason}")
        points = (
            forecast.points if forecast.available and filters.end_date == data.period(data.data_version())[1] else None
        )
        ui.chart(charts.monthly_bars(monthly, points), "sales_forecast", "Monthly revenue with a three-month forecast")

    left, right = st.columns([1.6, 1])
    with left, ui.card("growth", "Month-on-month growth"):
        if monthly["growth_pct"].notna().any():
            ui.chart(charts.growth_bars(monthly), "sales_growth", "Bar chart of month-on-month revenue growth")
        else:
            st.caption("Needs two complete months.")
    weekday = data.metric("weekday", filters)
    with right, ui.card("weekday", "Average revenue by weekday"):
        best = {int(weekday["average_revenue"].to_numpy().argmax())}
        hover = [
            f"<b>{r.weekday}</b><br>{ui.money(r.average_revenue)} from {r.average_orders:.1f} orders"
            for r in weekday.itertuples()
        ]
        ui.chart(charts.columns(weekday["weekday"], weekday["average_revenue"], hover, height=220, highlight=best),
                 "sales_weekday", "Bar chart of average revenue by weekday")  # fmt: skip

    unusual = data.metric("unusual", filters)
    with ui.card("daily", "Daily revenue", "Dots mark days far above or below the four weeks around them."):
        ui.chart(
            charts.daily_trend(data.metric("daily", filters), unusual),
            "sales_daily",
            "Daily revenue with its 28-day average",
        )
        if not unusual.empty:
            with st.expander(f"{len(unusual)} unusual days"):
                ui.table(
                    unusual,
                    {
                        "order_date": st.column_config.DateColumn("Date", format="DD MMM YYYY"),
                        "direction": "Direction",
                        "revenue": ui.rupee_column("Revenue"),
                        "expected": ui.rupee_column("Usual level"),
                        "score": st.column_config.NumberColumn(
                            "Distance", format="%.1f", help="In robust standard deviations"
                        ),
                    },
                )

with product_tab:
    products = data.metric("products", filters)
    left, right = st.columns([1.3, 1])
    with left, ui.card("top_products", "Top 10 products by revenue"):
        top = products.head(10)
        notes = [f"{r.category}, {r.units_sold:,} units, margin {r.margin_pct:.0f}%" for r in top.itertuples()]
        ui.chart(
            charts.ranked_bars(top["product_name"], top["revenue"], notes, height=380),
            "sales_products",
            "Top products by revenue",
        )
    categories = data.metric("categories", filters)
    with right, ui.card("categories", "Categories"):
        ui.chart(
            charts.ranked_bars(categories["category"], categories["revenue"], height=380),
            "sales_categories",
            "Revenue by category",
        )
    with ui.card("product_table", "Product performance", "Top 20 for the current filters."):
        ui.table(
            products,
            {
                "revenue_rank": "Rank", "product_name": "Product", "category": "Category", "category_rank": "Rank in category",
                "units_sold": st.column_config.NumberColumn("Units", format="%,d"),
                "revenue": ui.rupee_column("Revenue"),
                "revenue_share_pct": st.column_config.NumberColumn("Share", format="%.1f%%"),
                "margin_pct": st.column_config.NumberColumn("Margin", format="%.1f%%"),
            },
        )  # fmt: skip
        ui.download_csv(products, "product_performance")

with place_tab:
    channels = data.metric("channels", filters)
    left, right = st.columns([1.6, 1])
    with left, ui.card("channel_months", "Monthly revenue by channel"):
        ui.chart(charts.lines(data.metric("channel_months", filters), "month", "revenue", "sales_channel", CHANNEL_COLORS),
                 "sales_channel_months", "Line chart of monthly revenue per sales channel")  # fmt: skip
    with right, ui.card("channels", "Channels"):
        colors = [CHANNEL_COLORS.get(c) for c in channels["sales_channel"]]
        notes = [f"{r.orders:,} orders, average {ui.money(r.average_order_value)}" for r in channels.itertuples()]
        ui.chart(charts.ranked_bars(channels["sales_channel"].str.title(), channels["revenue"], notes, color=colors, height=200),
                 "sales_channels", "Revenue by channel")  # fmt: skip
        status = data.metric("status", filters)
        lost = status[status["status"].isin(["cancelled", "returned"])]["share_pct"].sum()
        st.caption(
            f"{lost:.1f}% of all orders in this selection were cancelled or returned. They are not in the revenue."
        )
    regions = data.metric("regions", filters)
    left, right = st.columns([1, 1.6])
    with left, ui.card("regions", "Revenue by region"):
        ui.chart(
            charts.ranked_bars(regions["region"], regions["revenue"], height=240), "sales_regions", "Revenue by region"
        )
    with right, ui.card("states", "States"):
        states = data.metric("states", filters)
        ui.table(
            states,
            {
                "state": "State", "region": "Region", "revenue": ui.rupee_column("Revenue"),
                "orders": st.column_config.NumberColumn("Orders", format="%,d"),
                "customers": st.column_config.NumberColumn("Customers", format="%,d"),
            },
            height=240,
        )  # fmt: skip
        ui.download_csv(states, "state_performance")
