"""Loading, constraints and the schema itself."""

from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import create_engine, func, inspect, select, text, update
from sqlalchemy.exc import IntegrityError, OperationalError

from config.settings import BASE_DIR
from database.models import Base, Customer, Order, OrderItem, Watermark
from pipeline.errors import LoadError
from pipeline.load import LoadPlan, load
from pipeline.transform import transform_customers, transform_order_items, transform_orders, transform_products
from tests.conftest import rows
from tests.test_transform import TODAY, item, order


def frames(**changes) -> dict[str, pd.DataFrame]:
    customer = {"customer_id": "CUST-1", "first_name": "Asha", "last_name": "Rao", "state": "TN", "city": "Chennai"}
    product = {
        "product_id": "PROD-1",
        "product_name": "Bottle",
        "category": "Home",
        "cost_price": 300,
        "list_price": 500,
    }
    return {
        "customers": transform_customers(rows({**customer, **changes.get("customer", {})})).clean,
        "products": transform_products(rows(product)).clean,
        "orders": transform_orders(rows(order(**changes.get("order", {}))), TODAY).clean,
        "order_items": transform_order_items(rows(item(**changes.get("item", {}))), pd.Series({"PROD-1": 500.0})).clean,
    }


def count(engine, model) -> int:
    with engine.connect() as connection:
        return connection.execute(select(func.count()).select_from(model)).scalar_one()


def test_first_load_inserts_and_fills_audit_columns(engine):
    stats = load(LoadPlan("run_1", frames()), engine)
    assert {name: s.inserted for name, s in stats.items()} == {
        "customers": 1,
        "products": 1,
        "orders": 1,
        "order_items": 1,
    }
    with engine.connect() as connection:
        row = connection.execute(select(Order.__table__)).mappings().one()
    assert row["last_run_id"] == "run_1" and row["created_at"] == row["updated_at"]
    assert (float(row["order_total"]), row["item_count"]) == (900.0, 1)


def test_loading_the_same_data_again_changes_nothing(engine):
    load(LoadPlan("run_1", frames()), engine)
    stats = load(LoadPlan("run_2", frames()), engine)
    assert all((s.inserted, s.updated, s.unchanged) == (0, 0, 1) for s in stats.values())
    assert count(engine, OrderItem) == 1


def test_changed_record_is_updated_in_place(engine):
    load(LoadPlan("run_1", frames(order={"status": "shipped"})), engine)
    stats = load(LoadPlan("run_2", frames(order={"status": "delivered"})), engine)
    assert (stats["orders"].updated, stats["customers"].unchanged) == (1, 1)
    with engine.connect() as connection:
        row = connection.execute(select(Order.__table__)).mappings().one()
    assert (row["status"], row["last_run_id"]) == ("delivered", "run_2") and row["updated_at"] > row["created_at"]


def test_order_total_follows_items_that_arrive_later(engine):
    first = frames()
    load(LoadPlan("run_1", first), engine)
    extra = transform_order_items(
        rows(item(line_number=2, quantity=1, discount_pct=0)), pd.Series({"PROD-1": 500.0})
    ).clean
    load(LoadPlan("run_2", {"order_items": extra}), engine)
    with engine.connect() as connection:
        total, items = connection.execute(select(Order.order_total, Order.item_count)).one()
    assert (float(total), items) == (1400.0, 2)


def test_failed_load_leaves_nothing_behind(engine):
    broken = frames(item={"product_id": "PROD-1"})
    broken["order_items"]["product_id"] = "GHOST"  # breaks a foreign key in the last table written
    with pytest.raises(LoadError, match="rolled back"):
        load(LoadPlan("run_1", broken, watermarks={"api": "2025-01-01"}), engine)
    assert [count(engine, model) for model in (Customer, Order, OrderItem, Watermark)] == [0, 0, 0, 0]


def test_lost_connection_is_retried(engine, monkeypatch):
    import pipeline.load as module

    real, calls = module._write, []

    def flaky(plan, target):
        calls.append(1)
        if len(calls) < 3:
            raise OperationalError("INSERT", {}, Exception("server closed the connection"))
        return real(plan, target)

    monkeypatch.setattr(module, "_write", flaky)
    monkeypatch.setattr(module.time, "sleep", lambda _s: None)
    assert load(LoadPlan("run_1", frames()), engine)["orders"].inserted == 1
    assert len(calls) == 3


def test_load_gives_up_with_a_clear_error(engine, monkeypatch):
    import pipeline.load as module

    def down(_plan, _engine):
        raise OperationalError("INSERT", {}, Exception("connection refused"))

    monkeypatch.setattr(module, "_write", down)
    monkeypatch.setattr(module.time, "sleep", lambda _s: None)
    with pytest.raises(LoadError, match="unavailable after 3 attempts: connection refused"):
        load(LoadPlan("run_1", frames()), engine)


@pytest.mark.parametrize(
    "values",
    [{"quantity": -1}, {"discount_pct": 1.5}, {"product_id": "GHOST"}],
    ids=["quantity", "discount", "foreign key"],
)
def test_database_refuses_bad_values_on_its_own(engine, values):
    load(LoadPlan("run_1", frames()), engine)
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(update(OrderItem).values(**values))


def test_schema_sql_matches_the_models(engine):
    """Build the schema from schema.sql in a separate PostgreSQL schema and compare it with the models."""
    if engine.dialect.name != "postgresql":
        pytest.skip("schema.sql is PostgreSQL only; set TEST_DATABASE_URL to run this")
    script = Path(BASE_DIR / "database" / "schema.sql").read_text(encoding="utf-8")
    other = create_engine(engine.url, connect_args={"options": "-csearch_path=from_sql"})
    with engine.begin() as connection:
        connection.execute(text("DROP SCHEMA IF EXISTS from_sql CASCADE"))
        connection.execute(text("CREATE SCHEMA from_sql"))
    raw = other.raw_connection()
    raw.cursor().execute(script)
    raw.commit()
    raw.close()

    def describe(target, schema) -> dict:
        view = inspect(target)
        return {
            name: {
                "columns": {c["name"]: (str(c["type"]), c["nullable"]) for c in view.get_columns(name, schema)},
                "primary_key": view.get_pk_constraint(name, schema)["constrained_columns"],
                "foreign_keys": sorted((f["constrained_columns"][0], f["referred_table"], f["options"].get("ondelete"))
                                       for f in view.get_foreign_keys(name, schema)),
                "indexes": sorted((i["name"], tuple(i["column_names"]), i["unique"]) for i in view.get_indexes(name, schema)),
                "checks": sorted(c["name"] for c in view.get_check_constraints(name, schema)),
                "unique": sorted(u["name"] for u in view.get_unique_constraints(name, schema)),
            }
            for name in Base.metadata.tables
        }  # fmt: skip

    from_sql, from_models = describe(other, "from_sql"), describe(engine, "public")
    with engine.begin() as connection:
        connection.execute(text("DROP SCHEMA from_sql CASCADE"))
    other.dispose()
    assert from_sql == from_models
