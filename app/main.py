"""Streamlit dashboard.

streamlit run app/main.py
"""

import sys
from pathlib import Path

# Streamlit puts app/ on the import path; the project packages live one level up.
ROOT = str(Path(__file__).resolve().parent.parent)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import streamlit as st
from sqlalchemy.exc import SQLAlchemyError

from app.components.auth import admin_panel
from app.components.data import prepare_database
from app.components.theme import apply_style
from monitoring.logger import get_logger

st.set_page_config(page_title="Data Pipeline & Analytics", page_icon=":material/monitoring:", layout="wide")
apply_style()

# The page files are in views/, not pages/. Streamlit treats a folder called "pages" specially: when the first
# visit after a restart is a link to a sub-page, it runs that file directly and skips this one.
pages = {
    "Business": [
        st.Page(
            "views/executive_overview.py", title="Executive Overview", icon=":material/space_dashboard:", default=True
        ),
        st.Page("views/sales_analytics.py", title="Sales Analytics", icon=":material/trending_up:"),
        st.Page("views/customer_analytics.py", title="Customer Analytics", icon=":material/group:"),
    ],
    "Pipeline": [
        st.Page("views/data_ingestion.py", title="Data Ingestion", icon=":material/upload_file:"),
        st.Page("views/etl_monitor.py", title="ETL Pipeline Monitor", icon=":material/account_tree:"),
        st.Page("views/data_quality.py", title="Data Quality", icon=":material/fact_check:"),
        st.Page("views/pipeline_logs.py", title="Pipeline Logs", icon=":material/receipt_long:"),
    ],
    "Warehouse": [st.Page("views/database_explorer.py", title="Database Explorer", icon=":material/database:")],
}
st.logo(ROOT + "/app/static/logo.svg", size="large")
page = st.navigation(pages, expanded=True)
with st.sidebar:
    admin_panel()

try:
    prepare_database()
    page.run()
except SQLAlchemyError as error:
    get_logger("dashboard").error("Database error on page '%s': %s", page.title, error)
    st.error("The database is not reachable right now. Check DATABASE_URL and that PostgreSQL is running, then reload.")
