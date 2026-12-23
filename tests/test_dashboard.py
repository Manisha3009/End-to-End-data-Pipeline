"""Every dashboard page must render without an exception, with data and without."""

import pytest
import streamlit as st
from pydantic import SecretStr
from streamlit.testing.v1 import AppTest

from config.settings import BASE_DIR

PAGES = sorted(path.name for path in (BASE_DIR / "app" / "views").glob("[a-z]*.py"))


def open_page(name: str) -> AppTest:
    st.cache_data.clear()
    page = AppTest.from_file(str(BASE_DIR / "app" / "views" / name), default_timeout=60).run()
    assert not page.exception, page.exception
    return page


def test_all_eight_pages_are_covered():
    assert len(PAGES) == 8


def test_page_files_are_not_in_a_folder_called_pages():
    """Streamlit would run such a file directly on a deep link, without app/main.py, and it would crash."""
    assert not (BASE_DIR / "app" / "pages").exists()


def test_entry_point_renders(loaded):
    app = AppTest.from_file(str(BASE_DIR / "app" / "main.py"), default_timeout=60).run()
    assert not app.exception and app.title[0].value == "Executive Overview"


@pytest.mark.parametrize("name", PAGES)
def test_page_renders_with_data(loaded, name):
    assert open_page(name).title


@pytest.mark.parametrize("name", PAGES)
def test_page_renders_on_an_empty_warehouse(engine, name):
    assert open_page(name).title


def test_overview_shows_the_right_revenue_and_reacts_to_filters(loaded):
    page = open_page("executive_overview.py")
    assert page.metric[0].value == "₹4,900"
    page.multiselect(key="f_category").select("Sports").run()
    assert not page.exception and page.metric[0].value == "₹4,000"


def test_run_button_runs_the_pipeline(small_dataset):
    page = open_page("etl_monitor.py")
    page.button(key="run_from_monitor").click().run()
    assert not page.exception and "11 new" in page.success[0].value


def test_actions_are_locked_until_the_password_is_entered(loaded, settings):
    settings(dashboard_admin_password=SecretStr("let-me-in"))
    page = open_page("etl_monitor.py")
    assert page.button(key="run_from_monitor").disabled
    page.session_state["is_admin"] = True
    assert not page.run().button(key="run_from_monitor").disabled


def test_production_without_a_password_is_read_only(loaded, settings):
    settings(app_env="production")
    assert open_page("etl_monitor.py").button(key="run_from_monitor").disabled
