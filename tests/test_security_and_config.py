"""Settings, redaction and the database explorer's guard rails."""

import logging

import pytest
from pydantic import ValidationError

from config.settings import Settings
from database.connection import build_engine, require_database
from database.explorer import browse, table_overview
from monitoring.logger import RedactingFormatter
from monitoring.redaction import redact_secrets


@pytest.mark.parametrize("url", ["postgres://u:p@host/db", "postgresql://u:p@host/db"])
def test_hosting_urls_get_the_right_driver(url):
    assert Settings(database_url=url).database_url.get_secret_value() == "postgresql+psycopg://u:p@host/db"


def test_production_refuses_sqlite():
    with pytest.raises(ValidationError, match="requires DATABASE_URL"):
        Settings(app_env="production", database_url="sqlite:///x.db")


@pytest.mark.parametrize(
    "text",
    [
        "postgresql+psycopg://admin:hunter2@db.example.com/shop",
        "Authorization: Bearer hunter2",
        "X-API-Key: hunter2",
        "password=hunter2 host=db",
        '"api_key": "hunter2"',
    ],
)
def test_secrets_are_removed_from_text(text):
    assert "hunter2" not in redact_secrets(text)


def test_log_lines_and_tracebacks_are_redacted():
    try:
        raise ValueError("cannot connect to postgresql://admin:hunter2@db/shop")
    except ValueError as error:
        record = logging.LogRecord(
            "x", logging.ERROR, "", 0, "url %s", ("postgres://a:hunter2@b",), (type(error), error, error.__traceback__)
        )
    line = RedactingFormatter("%(message)s").format(record)
    assert "hunter2" not in line and "ValueError" in line


def test_explorer_masks_personal_data_by_default(loaded):
    masked, total = browse("customers", engine=loaded)
    assert total == 2 and masked["email"].tolist() == ["a***@example.com", "r***@example.com"]
    assert browse("customers", show_personal_data=True, engine=loaded)[0]["email"][0] == "asha@example.com"


def test_explorer_searches_sorts_and_pages(loaded):
    frame, total = browse("orders", "order_id", "web", order_by="order_date", descending=True, limit=2, engine=loaded)
    assert total == 3 and frame["order_id"].tolist() == ["WEB-3", "WEB-2"]
    assert browse("orders", "order_id", "%", engine=loaded)[1] == 0  # wildcards are treated as plain text
    assert table_overview(loaded).set_index("table").loc["orders", "rows"] == 3


@pytest.mark.parametrize(
    "arguments",
    [
        {"name": "pg_shadow"},
        {"name": "orders; DROP TABLE orders"},
        {"name": "orders", "order_by": "1; DROP TABLE orders"},
    ],
)
def test_explorer_refuses_unknown_names(engine, arguments):
    with pytest.raises(ValueError, match="Unknown"):
        browse(**arguments, engine=engine)


def test_scripts_explain_a_missing_database_without_showing_the_password():
    engine = build_engine("postgresql+psycopg://admin:hunter2@127.0.0.1:1/shop")
    with pytest.raises(SystemExit, match="Check that PostgreSQL is running") as stopped:
        require_database(engine)
    assert "hunter2" not in str(stopped.value)
