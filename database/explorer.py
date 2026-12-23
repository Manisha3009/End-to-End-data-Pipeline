"""Read-only table browser behind the Database Explorer page.

There is no free-form SQL box on purpose. Table and column names are checked
against the known schema and values are bound parameters, so nothing a visitor
types can become SQL.
"""

import pandas as pd
from sqlalchemy import Engine, String, cast, func, select

from database.connection import get_engine
from database.models import Base
from monitoring.redaction import mask_email, mask_phone

TABLES = (
    "customers", "products", "orders", "order_items", "pipeline_runs", "pipeline_logs",
    "data_quality_reports", "ingestion_files", "pipeline_watermarks",
)  # fmt: skip


def _table(name: str):
    if name not in TABLES:
        raise ValueError(f"Unknown table '{name}'")
    return Base.metadata.tables[name]


def table_overview(engine: Engine | None = None) -> pd.DataFrame:
    """Every table with its row count, column count and key."""
    rows = []
    with (engine or get_engine()).connect() as connection:
        for name in TABLES:
            table = _table(name)
            rows.append(
                {
                    "table": name,
                    "rows": connection.execute(select(func.count()).select_from(table)).scalar_one(),
                    "columns": len(table.columns),
                    "primary_key": ", ".join(c.name for c in table.primary_key.columns),
                }
            )
    return pd.DataFrame(rows)


def describe_table(name: str) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "column": c.name,
                "type": str(c.type),
                "nullable": bool(c.nullable),
                "key": "primary" if c.primary_key else ", ".join(f"→ {fk.target_fullname}" for fk in c.foreign_keys),
            }
            for c in _table(name).columns
        ]
    )


def browse(
    name: str,
    search_column: str | None = None,
    search: str | None = None,
    order_by: str | None = None,
    descending: bool = False,
    limit: int = 50,
    offset: int = 0,
    show_personal_data: bool = False,
    engine: Engine | None = None,
) -> tuple[pd.DataFrame, int]:
    """One page of rows, plus the number of rows that match."""
    table = _table(name)
    for column in (search_column, order_by):
        if column and column not in table.columns:
            raise ValueError(f"Unknown column '{column}'")
    query = select(table)
    if search_column and search:
        query = query.where(cast(table.c[search_column], String).icontains(search, autoescape=True))
    key = next(iter(table.primary_key.columns))
    order = table.c[order_by] if order_by else key
    page = query.order_by(order.desc() if descending else order.asc(), key).limit(min(limit, 500)).offset(offset)
    with (engine or get_engine()).connect() as connection:
        total = connection.execute(select(func.count()).select_from(query.subquery())).scalar_one()
        rows = connection.execute(page).mappings().all()
    frame = pd.DataFrame(rows, columns=[c.name for c in table.columns])
    if name == "customers" and not show_personal_data:
        frame["email"] = frame["email"].map(lambda v: mask_email(v) if v else v)
        frame["phone"] = frame["phone"].map(lambda v: mask_phone(v) if v else v)
    return frame, total
