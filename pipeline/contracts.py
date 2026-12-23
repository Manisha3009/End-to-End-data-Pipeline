"""Dataset contracts: what each dataset must contain and which headers mean the same thing.

Source systems name columns differently ("Customer ID", "customerId", "cust_id").
The contract maps them all to one canonical name so the rest of the pipeline only
deals with a single vocabulary.
"""

import re
from dataclasses import dataclass, field

import pandas as pd


@dataclass(frozen=True)
class DatasetContract:
    name: str
    key: tuple[str, ...]  # columns that identify one record
    required: tuple[str, ...]  # the file is refused if one of these is absent
    optional: tuple[str, ...] = ()  # filled with null when absent
    aliases: dict[str, str] = field(default_factory=dict)
    critical: tuple[str, ...] = ()  # a null here makes the row unusable
    dates: tuple[str, ...] = ()
    numbers: tuple[str, ...] = ()

    @property
    def columns(self) -> tuple[str, ...]:
        return self.required + self.optional


CUSTOMERS = DatasetContract(
    name="customers",
    key=("customer_id",),
    required=("customer_id", "first_name", "last_name", "state"),
    optional=("email", "phone", "city", "signup_date"),
    critical=("customer_id",),
    dates=("signup_date",),
    aliases={
        "cust_id": "customer_id", "e_mail": "email", "email_address": "email", "phone_no": "phone",
        "phone_number": "phone", "mobile": "phone", "registered_on": "signup_date", "signup": "signup_date",
    },
)  # fmt: skip

PRODUCTS = DatasetContract(
    name="products",
    key=("product_id",),
    required=("product_id", "product_name", "category", "cost_price", "list_price"),
    optional=("brand", "is_active", "launch_date"),
    critical=("product_id", "product_name", "cost_price", "list_price"),
    dates=("launch_date",),
    numbers=("cost_price", "list_price"),
    aliases={
        "product_code": "product_id", "sku": "product_id", "mrp": "list_price", "price": "list_price",
        "cost": "cost_price", "active": "is_active", "name": "product_name",
    },
)  # fmt: skip

ORDERS = DatasetContract(
    name="orders",
    key=("order_id",),
    required=("order_id", "customer_id", "order_date", "status"),
    optional=("payment_method", "sales_channel", "shipped_date", "delivered_date"),
    critical=("order_id", "customer_id", "order_date", "status"),
    dates=("order_date", "shipped_date", "delivered_date"),
    aliases={
        "order_status": "status", "payment": "payment_method", "placed_on": "order_date",
        "channel": "sales_channel", "cust_id": "customer_id",
    },
)  # fmt: skip

ORDER_ITEMS = DatasetContract(
    name="order_items",
    key=("order_id", "line_number"),
    required=("order_id", "line_number", "product_id", "quantity", "unit_price"),
    optional=("discount_pct",),
    critical=("order_id", "line_number", "product_id", "quantity"),
    numbers=("line_number", "quantity", "unit_price", "discount_pct"),
    aliases={
        "line_no": "line_number", "line": "line_number", "sku": "product_id", "product_code": "product_id",
        "qty": "quantity", "price": "unit_price", "discount": "discount_pct",
    },
)  # fmt: skip

# Parents come before children, so foreign keys always have something to point at.
CONTRACTS: dict[str, DatasetContract] = {c.name: c for c in (CUSTOMERS, PRODUCTS, ORDERS, ORDER_ITEMS)}

SOURCE_COLUMN = "_source"  # remembers which file or system a row came from


def to_snake_case(name: object) -> str:
    """'Customer ID', 'customerId' and 'E-mail' become 'customer_id', 'customer_id' and 'e_mail'."""
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(name).strip())
    return re.sub(r"[^0-9a-zA-Z]+", "_", text).strip("_").lower()


def standardise_columns(frame: pd.DataFrame, dataset: str) -> pd.DataFrame:
    """Rename headers to canonical names. Unknown columns are left for the caller to drop."""
    contract = CONTRACTS[dataset]
    renamed: list[str] = []
    for column in frame.columns:
        name = to_snake_case(column) if column != SOURCE_COLUMN else SOURCE_COLUMN
        renamed.append(name if name in contract.columns else contract.aliases.get(name, name))
    result = frame.copy()
    result.columns = renamed
    # Two headers can map to the same name (e.g. "sku" and "product_code"). Keep the first.
    return result.loc[:, ~result.columns.duplicated()]


def missing_required_columns(frame: pd.DataFrame, dataset: str) -> list[str]:
    return [column for column in CONTRACTS[dataset].required if column not in frame.columns]
