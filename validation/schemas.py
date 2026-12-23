"""Pandera schemas: the exact shape clean data must have before it may be loaded.

These are the last gate. If the transform step has a bug and lets a negative
quantity through, the schema stops the run before the warehouse is touched.
"""

import pandera.pandas as pa
from pandera.pandas import Check, Column, DataFrameSchema

from database.models import ORDER_STATUSES, SALES_CHANNELS

_DATE = "datetime64[ns]"
_not_blank = Check.str_length(min_value=1)

customers_schema = DataFrameSchema(
    {
        "customer_id": Column(str, _not_blank, unique=True),
        "first_name": Column(str, coerce=True),
        "last_name": Column(str, coerce=True),
        "full_name": Column(str, coerce=True),
        "email": Column(str, Check.str_contains("@"), nullable=True, coerce=True),
        "city": Column(str, coerce=True),
        "state": Column(str, coerce=True),
        "region": Column(str, Check.isin(["North", "South", "East", "West", "Central", "Unknown"]), coerce=True),
        "signup_date": Column(_DATE, nullable=True),
    }
)

products_schema = DataFrameSchema(
    {
        "product_id": Column(str, _not_blank, unique=True),
        "product_name": Column(str, _not_blank),
        "category": Column(str, coerce=True),
        "brand": Column(str, coerce=True),
        "cost_price": Column(float, Check.ge(0)),
        "list_price": Column(float, Check.gt(0)),
        "margin_pct": Column(float, Check.le(100)),
        "is_active": Column(bool),
        "launch_date": Column(_DATE, nullable=True),
    }
)

orders_schema = DataFrameSchema(
    {
        "order_id": Column(str, _not_blank, unique=True),
        "customer_id": Column(str, _not_blank),
        "order_date": Column(_DATE),
        "status": Column(str, Check.isin(ORDER_STATUSES), coerce=True),
        "sales_channel": Column(str, Check.isin(SALES_CHANNELS), coerce=True),
        "payment_method": Column(str, coerce=True),
        "order_month": Column(str, Check.str_matches(r"^\d{4}-(0[1-9]|1[0-2])$"), coerce=True),
        "day_of_week": Column("Int64", Check.in_range(0, 6)),
        "is_weekend": Column(bool),
        "delivery_days": Column("Int64", Check.ge(0), nullable=True),
    }
)

order_items_schema = DataFrameSchema(
    {
        "order_item_id": Column(str, unique=True),
        "order_id": Column(str, _not_blank),
        "line_number": Column("int64", Check.ge(1)),
        "product_id": Column(str, _not_blank),
        "quantity": Column("int64", Check.gt(0)),
        "unit_price": Column(float, Check.ge(0)),
        "discount_pct": Column(float, Check.in_range(0, 1, include_max=False)),
        "line_total": Column(float, Check.ge(0)),
    },
    # A rule across columns: the amounts must add up to the cent.
    checks=Check(
        lambda df: (df["gross_amount"] - df["discount_amount"] - df["line_total"]).abs() < 0.01,
        name="amounts_reconcile",
        error="line_total must equal gross_amount - discount_amount",
    ),
)

CLEAN_SCHEMAS: dict[str, pa.DataFrameSchema] = {
    "customers": customers_schema,
    "products": products_schema,
    "orders": orders_schema,
    "order_items": order_items_schema,
}
