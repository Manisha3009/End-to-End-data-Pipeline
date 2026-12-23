"""Page 7: look inside the warehouse. Read-only, and without free-form SQL by design."""

import streamlit as st

from app.components import data, ui
from app.components.auth import actions_unlocked
from database import explorer
from database.connection import get_engine

PAGE_SIZE = 50

ui.page_header("Database Explorer", "Browse the warehouse tables. Read-only.")
overview = data.table_overview(data.data_version())
engine_name = {"postgresql": "PostgreSQL", "sqlite": "SQLite (local fallback)"}[get_engine().dialect.name]

row = st.columns(4)
row[0].metric("Database", engine_name, border=True)
row[1].metric("Tables", len(overview), border=True)
row[2].metric("Rows", f"{overview['rows'].sum():,}", border=True)
row[3].metric("Order lines", f"{overview.set_index('table').loc['order_items', 'rows']:,}", border=True)

rows = overview.set_index("table")["rows"]
name = st.selectbox("Table", explorer.TABLES, index=2, format_func=lambda t: f"{t}  ({rows[t]:,} rows)")
browse_tab, structure_tab, relations_tab = st.tabs(["Rows", "Structure", "Relationships"])

with browse_tab, ui.card("rows"):
    columns = explorer.describe_table(name)["column"].tolist()
    one, two, three, four = st.columns([1, 1.4, 1, 0.8], vertical_alignment="bottom")
    search_column = one.selectbox("Search in", columns, key=f"col_{name}")
    search = two.text_input("Contains", key=f"search_{name}", max_chars=100)
    order_by = three.selectbox("Sort by", columns, key=f"sort_{name}")
    descending = four.toggle("Descending", key=f"desc_{name}")
    _, total = explorer.browse(name, search_column, search, limit=1)
    pages = max(1, -(-total // PAGE_SIZE))
    page = st.number_input(f"Page (of {pages:,})", 1, pages, 1, key=f"page_{name}_{search_column}_{search}", width=160)
    frame, _ = explorer.browse(
        name, search_column, search, order_by, descending, PAGE_SIZE, (page - 1) * PAGE_SIZE,
        show_personal_data=actions_unlocked(),
    )  # fmt: skip
    st.caption(f"{total:,} matching rows")
    for column in frame.columns:  # nested JSON is shown as text
        if frame[column].map(lambda v: isinstance(v, dict)).any():
            frame[column] = frame[column].map(str)
    st.dataframe(frame, hide_index=True, height=420)
    ui.download_csv(frame, f"{name}_page_{page}", "Download this page (CSV)")

with structure_tab, ui.card("structure"):
    ui.table(
        explorer.describe_table(name),
        {"column": "Column", "type": "Type", "nullable": st.column_config.CheckboxColumn("Can be empty"), "key": "Key"},
    )

with relations_tab, ui.card("relations", "How the business tables connect"):
    st.graphviz_chart(
        """
        digraph {
            rankdir=LR; bgcolor="transparent"; nodesep=0.5; ranksep=1.1;
            node [shape=box, style="filled,rounded", fillcolor="#f3ecdf", color="#cfc6b4", fontname="IBM Plex Sans", fontcolor="#2f3331", margin="0.25,0.14"];
            edge [color="#66675f", fontname="IBM Plex Sans", fontsize=11, fontcolor="#66675f", arrowsize=0.7];
            customers -> orders [label="1 to many"];
            orders -> order_items [label="1 to many"];
            products -> order_items [label="1 to many"];
        }
        """
    )
    st.caption(
        "order_items links orders to products, so one order can hold many products and one product can be in many orders."
    )
