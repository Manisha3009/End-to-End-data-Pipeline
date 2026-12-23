"""Shared test setup.

By default the tests use a temporary SQLite file, so `pytest` works on a fresh
clone with nothing else installed. Set TEST_DATABASE_URL to run the same tests on
PostgreSQL, as CI does:

    TEST_DATABASE_URL=postgresql://user:password@localhost:5432/ecommerce_test pytest
"""

import os
import tempfile
from pathlib import Path

import pytest

_workspace = Path(tempfile.mkdtemp(prefix="pipeline-tests-"))
TEST_URL = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{(_workspace / 'test.db').as_posix()}"
if not TEST_URL.startswith("sqlite") and "test" not in TEST_URL.rsplit("/", 1)[-1]:
    raise RuntimeError("Tests drop every table. TEST_DATABASE_URL must name a database with 'test' in its name.")

# Settings are read once, so the environment must be ready before any project import.
os.environ.update(
    APP_ENV="test",
    DATABASE_URL=TEST_URL,
    RAW_DIR=str(_workspace / "raw"),
    PROCESSED_DIR=str(_workspace / "processed"),
    LOG_DIR=str(_workspace / "logs"),
    API_KEY="test-api-key",
)
from config.settings import Settings  # noqa: E402

Settings.model_config["env_file"] = None  # a developer's own .env must not influence the tests

import pandas as pd  # noqa: E402

from config.settings import get_settings  # noqa: E402
from database.connection import get_engine  # noqa: E402
from database.init_db import reset_database  # noqa: E402
from database.source_pos import source_metadata  # noqa: E402
from pipeline.contracts import SOURCE_COLUMN  # noqa: E402


@pytest.fixture
def engine():
    """A clean, empty warehouse for each test."""
    engine = get_engine()
    source_metadata.drop_all(engine)
    reset_database(engine)
    return engine


@pytest.fixture
def settings(monkeypatch):
    """Change a setting for one test: `settings(rest_api_url="http://...")`."""
    current = get_settings()

    def change(**values):
        for name, value in values.items():
            monkeypatch.setattr(current, name, value)
        return current

    return change


def rows(*records: dict, source: str = "test") -> pd.DataFrame:
    """Raw rows as the transform step receives them: every value an object."""
    return pd.DataFrame(records, dtype=object).assign(**{SOURCE_COLUMN: source})


CUSTOMERS_CSV = b"""Customer ID,First Name,Last Name,E-mail,City,State,Signup Date
CUST-1,Asha,Rao,asha@example.com,Chennai,TN,2025-01-05
CUST-2,Ravi,Shah,ravi@example.com,Mumbai,Maharashtra,06/01/2025
"""
PRODUCTS_CSV = b"""product_id,product_name,category,brand,cost_price,list_price
PROD-1,Steel Bottle,Home,Hearthly,300,500
PROD-2,Yoga Mat,Sports,Strideon,600,1000
"""
ORDERS_JSON = b"""[
{"orderId": "WEB-1", "customerId": "CUST-1", "orderDate": "2025-02-01", "orderStatus": "Delivered", "deliveredDate": "2025-02-04"},
{"orderId": "WEB-2", "customerId": "CUST-2", "orderDate": "15/02/2025", "orderStatus": "canceled"},
{"orderId": "WEB-3", "customerId": "CUST-1", "orderDate": "2025-03-10", "orderStatus": "shipped"}
]"""
ITEMS_CSV = b"""order_id,line_no,sku,qty,unit_price,discount
WEB-1,1,PROD-1,2,500,0.10
WEB-1,2,PROD-2,1,1000,0
WEB-2,1,PROD-2,1,1000,0
WEB-3,1,PROD-2,3,,0
"""


@pytest.fixture
def small_dataset(engine):
    """Four small, valid files, landed and ready to process.

    WEB-1 = 2 x 500 - 10 % + 1000 = 1900, WEB-2 is cancelled, WEB-3 = 3 x 1000 (price filled in) = 3000.
    """
    from pipeline.ingest import ingest_bytes

    ingest_bytes("customers", "customers.csv", CUSTOMERS_CSV, engine)
    ingest_bytes("products", "products.csv", PRODUCTS_CSV, engine)
    ingest_bytes("orders", "orders.json", ORDERS_JSON, engine)
    ingest_bytes("order_items", "order_items.csv", ITEMS_CSV, engine)
    return engine


@pytest.fixture
def loaded(small_dataset):
    """The small dataset after one successful pipeline run."""
    from pipeline.orchestrator import run_pipeline

    summary = run_pipeline("test", small_dataset)
    assert summary.status == "success", summary.errors
    return small_dataset
