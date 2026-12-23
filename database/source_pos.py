"""The stores' point-of-sale tables: an operational database the pipeline extracts from.

These are NOT warehouse tables. They stand in for a system owned by another team,
which is why they have their own metadata and can live on a different server
(`SOURCE_DATABASE_URL`).
"""

import pandas as pd
from sqlalchemy import (
    Column,
    Date,
    DateTime,
    Engine,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Table,
    insert,
    inspect,
)

from config.settings import SAMPLE_DIR

source_metadata = MetaData()

pos_orders = Table(
    "pos_orders",
    source_metadata,
    Column("order_id", String(30), primary_key=True),
    Column("customer_id", String(20)),
    Column("order_date", Date),
    Column("status", String(20)),
    Column("payment_method", String(30)),
    Column("updated_at", DateTime, nullable=False),
    Index("ix_pos_orders_updated_at", "updated_at"),
)

pos_order_items = Table(
    "pos_order_items",
    source_metadata,
    Column("order_id", String(30), primary_key=True),
    Column("line_number", Integer, primary_key=True),
    Column("product_id", String(20)),
    Column("quantity", Integer),
    Column("unit_price", Numeric(14, 2, asdecimal=False)),
    Column("discount_pct", Numeric(5, 4, asdecimal=False)),
)


def source_is_available(engine: Engine) -> bool:
    return inspect(engine).has_table("pos_orders")


def seed_source_database(engine: Engine) -> int:
    """Fill the point-of-sale tables from the sample CSV files. Does nothing if they hold data."""
    source_metadata.create_all(engine)
    with engine.begin() as connection:
        if connection.execute(pos_orders.select().limit(1)).first():
            return 0
        orders = pd.read_csv(SAMPLE_DIR / "pos_orders.csv")
        orders["order_date"] = pd.to_datetime(orders["order_date"]).dt.date
        orders["updated_at"] = [value.to_pydatetime() for value in pd.to_datetime(orders["updated_at"])]
        connection.execute(insert(pos_orders), orders.to_dict("records"))
        items = pd.read_csv(SAMPLE_DIR / "pos_order_items.csv")
        connection.execute(insert(pos_order_items), items.to_dict("records"))
    return len(orders)
