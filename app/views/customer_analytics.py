"""Page 5: who buys, how often, and who is slipping away."""

import streamlit as st

from app.components import charts, data, ui
from app.components.filters import filter_row
from app.components.theme import GREEN, MUTED

ADVICE = {
    "Champions": "Bought recently, often and a lot. Reward them and ask for reviews.",
    "Loyal": "Buy regularly. Offer related products.",
    "New": "Made a first purchase recently. Make the second one easy.",
    "Promising": "Recent but still small. Build the habit.",
    "At risk": "Used to buy well, now quiet. Win them back first.",
    "Lapsed": "Small and long gone. Spend little here.",
}

ui.page_header(
    "Customer Analytics",
    "Each buyer is scored 1 to 5 on recency, frequency and money spent (RFM), then placed in a segment.",
)
ui.require_data()
filters = filter_row()

rfm = data.metric("rfm", filters)
if rfm.empty:
    st.info("No customers match these filters. Widen the period or remove a filter.")
    st.stop()
segments = data.metric("segments", filters)

row = st.columns(4)
row[0].metric("Customers who bought", f"{len(rfm):,}", border=True)
row[1].metric(
    "Repeat purchase rate",
    f"{100 * (rfm['frequency'] > 1).mean():.1f}%",
    border=True,
    help="Buyers with two or more orders",
)
row[2].metric("Revenue per customer", ui.money(rfm["monetary"].mean()), border=True)
top_fifth = rfm["monetary"].head(max(1, len(rfm) // 5)).sum() / rfm["monetary"].sum()
row[3].metric(
    "Revenue from top 20%",
    f"{100 * top_fifth:.0f}%",
    border=True,
    help="Share of revenue from the biggest fifth of buyers",
)

left, right = st.columns(2)
with left, ui.card("segment_size", "Customers per segment"):
    notes = [f"{s:.1f}% of customers" for s in segments["customer_share_pct"]]
    ui.chart(charts.ranked_bars(segments["segment"], segments["customers"], notes, money=False, height=250), "cust_size",
             "Number of customers in each segment")  # fmt: skip
with right, ui.card("segment_value", "Revenue per segment"):
    notes = [f"{s:.1f}% of revenue" for s in segments["revenue_share_pct"]]
    ui.chart(
        charts.ranked_bars(segments["segment"], segments["revenue"], notes, height=250),
        "cust_value",
        "Revenue from each segment",
    )

with ui.card("segment_table", "What each segment means"):
    ui.table(
        segments.assign(advice=segments["segment"].map(ADVICE)),
        {
            "segment": "Segment",
            "customers": st.column_config.NumberColumn("Customers", format="%,d"),
            "revenue": ui.rupee_column("Revenue"),
            "average_orders": st.column_config.NumberColumn("Orders each", format="%.1f"),
            "average_recency_days": st.column_config.NumberColumn("Days since last order", format="%.0f"),
            "advice": st.column_config.TextColumn("Meaning and action", width="large"),
        },
    )

movement = data.metric("new_returning", filters)
with ui.card(
    "new_returning",
    "New and returning customers",
    "New means the first purchase in the whole history, not just in this period.",
):
    ui.chart(
        charts.stacked_months(movement, {"returning_customers": ("Returning", GREEN), "new_customers": ("New", MUTED)}),
        "cust_new", "Stacked columns of new and returning customers per month",
    )  # fmt: skip

with ui.card("customer_table", "Customers"):
    chosen = st.segmented_control(
        "Segment", segments["segment"].tolist(), key="cust_segment", label_visibility="collapsed"
    )
    shown = rfm[rfm["segment"] == chosen] if chosen else rfm
    st.caption(f"{len(shown):,} customers, largest first")
    ui.table(
        shown,
        {
            "customer_id": "ID", "full_name": "Name", "state": "State", "segment": "Segment",
            "monetary": ui.rupee_column("Revenue"),
            "frequency": st.column_config.NumberColumn("Orders", format="%d"),
            "last_order": st.column_config.DateColumn("Last order", format="DD MMM YYYY"),
            "r_score": "R", "f_score": "F", "m_score": "M",
        },
        height=360,
    )  # fmt: skip
    ui.download_csv(shown, "customer_segments")
