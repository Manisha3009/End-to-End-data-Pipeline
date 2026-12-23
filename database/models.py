"""SQLAlchemy models: the warehouse tables and the pipeline's own bookkeeping.

`schema.sql` describes the same tables in plain PostgreSQL. A test
(`tests/test_database.py`) builds both and compares them, so they cannot drift.
"""

from datetime import UTC, date, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator


def utc_now() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator):
    """Always returns UTC. PostgreSQL answers in the server's own time zone and SQLite drops the zone altogether."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


# Money is NUMERIC in the database (exact) and float in Pandas (fast), rounded to 2 places before loading.
Money = Numeric(14, 2, asdecimal=False)
# SQLite only auto-increments a plain INTEGER primary key.
BigId = BigInteger().with_variant(Integer, "sqlite")
JsonDocument = JSON().with_variant(JSONB(), "postgresql")

ORDER_STATUSES = ("processing", "shipped", "delivered", "cancelled", "returned")
SALES_CHANNELS = ("web", "marketplace", "store")
RUN_STATUSES = ("running", "success", "partial", "failed")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class Base(DeclarativeBase):
    pass


class LoadAudit:
    """Columns every business table carries so each row can be traced to the run that wrote it."""

    record_hash: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now, server_default=text("CURRENT_TIMESTAMP"))
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now, server_default=text("CURRENT_TIMESTAMP"))
    last_run_id: Mapped[str | None] = mapped_column(String(40))


# ---------------------------------------------------------------------------
# Business tables
# ---------------------------------------------------------------------------


class Customer(LoadAudit, Base):
    __tablename__ = "customers"

    customer_id: Mapped[str] = mapped_column(String(20), primary_key=True)
    first_name: Mapped[str] = mapped_column(String(80))
    last_name: Mapped[str] = mapped_column(String(80))
    full_name: Mapped[str] = mapped_column(String(161))
    email: Mapped[str | None] = mapped_column(String(254))
    phone: Mapped[str | None] = mapped_column(String(30))
    city: Mapped[str] = mapped_column(String(80))
    state: Mapped[str] = mapped_column(String(80))
    region: Mapped[str] = mapped_column(String(20))
    signup_date: Mapped[date | None] = mapped_column(Date)

    orders: Mapped[list["Order"]] = relationship(back_populates="customer")

    __table_args__ = (Index("ix_customers_region_state", "region", "state"),)


class Product(LoadAudit, Base):
    __tablename__ = "products"

    product_id: Mapped[str] = mapped_column(String(20), primary_key=True)
    product_name: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(60))
    brand: Mapped[str] = mapped_column(String(80))
    cost_price: Mapped[float] = mapped_column(Money)
    list_price: Mapped[float] = mapped_column(Money)
    margin_pct: Mapped[float] = mapped_column(Numeric(6, 2, asdecimal=False))
    is_active: Mapped[bool] = mapped_column(Boolean)
    launch_date: Mapped[date | None] = mapped_column(Date)

    __table_args__ = (
        CheckConstraint("cost_price >= 0", name="ck_products_cost_price"),
        CheckConstraint("list_price > 0", name="ck_products_list_price"),
        Index("ix_products_category", "category"),
    )


class Order(LoadAudit, Base):
    __tablename__ = "orders"

    order_id: Mapped[str] = mapped_column(String(30), primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.customer_id"))
    order_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20))
    payment_method: Mapped[str] = mapped_column(String(30))
    sales_channel: Mapped[str] = mapped_column(String(20))
    shipped_date: Mapped[date | None] = mapped_column(Date)
    delivered_date: Mapped[date | None] = mapped_column(Date)
    # Calculated by the transform step
    order_month: Mapped[str] = mapped_column(String(7))  # 'YYYY-MM'
    order_quarter: Mapped[str] = mapped_column(String(7))  # 'YYYY-Qn'
    day_of_week: Mapped[int] = mapped_column(Integer)  # 0 = Monday
    is_weekend: Mapped[bool] = mapped_column(Boolean)
    delivery_days: Mapped[int | None] = mapped_column(Integer)
    # Calculated in SQL after the order's items are loaded
    item_count: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    order_total: Mapped[float] = mapped_column(Money, default=0, server_default=text("0"))

    customer: Mapped[Customer] = relationship(back_populates="orders")
    items: Mapped[list["OrderItem"]] = relationship(back_populates="order")

    __table_args__ = (
        CheckConstraint(_in_list("status", ORDER_STATUSES), name="ck_orders_status"),
        CheckConstraint(_in_list("sales_channel", SALES_CHANNELS), name="ck_orders_sales_channel"),
        Index("ix_orders_customer_id", "customer_id"),
        Index("ix_orders_order_date", "order_date"),
        Index("ix_orders_order_month", "order_month"),
        Index("ix_orders_last_run_id", "last_run_id"),
    )


class OrderItem(LoadAudit, Base):
    __tablename__ = "order_items"

    order_item_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.order_id"))
    line_number: Mapped[int] = mapped_column(Integer)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.product_id"))
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[float] = mapped_column(Money)
    discount_pct: Mapped[float] = mapped_column(Numeric(5, 4, asdecimal=False))
    gross_amount: Mapped[float] = mapped_column(Money)
    discount_amount: Mapped[float] = mapped_column(Money)
    line_total: Mapped[float] = mapped_column(Money)
    price_imputed: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    is_outlier: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))

    order: Mapped[Order] = relationship(back_populates="items")

    __table_args__ = (
        UniqueConstraint("order_id", "line_number", name="uq_order_items_order_line"),
        CheckConstraint("quantity > 0", name="ck_order_items_quantity"),
        CheckConstraint("unit_price >= 0", name="ck_order_items_unit_price"),
        CheckConstraint("discount_pct >= 0 AND discount_pct < 1", name="ck_order_items_discount"),
        Index("ix_order_items_product_id", "product_id"),
        Index("ix_order_items_last_run_id", "last_run_id"),
    )


# ---------------------------------------------------------------------------
# Pipeline bookkeeping
# ---------------------------------------------------------------------------


class PipelineRun(Base):
    """One row per execution: the summary shown on the monitor page."""

    __tablename__ = "pipeline_runs"

    run_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    status: Mapped[str] = mapped_column(String(20))
    triggered_by: Mapped[str] = mapped_column(String(30))
    started_at: Mapped[datetime] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    duration_seconds: Mapped[float | None] = mapped_column(Numeric(10, 2, asdecimal=False))
    records_extracted: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    duplicates_removed: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    records_transformed: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    records_failed: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    records_inserted: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    records_updated: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    records_unchanged: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    error_message: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint(_in_list("status", RUN_STATUSES), name="ck_pipeline_runs_status"),
        Index("ix_pipeline_runs_started_at", "started_at"),
        # The database itself refuses a second 'running' row, so two triggers cannot overlap.
        Index(
            "uq_pipeline_runs_one_running",
            "status",
            unique=True,
            postgresql_where=text("status = 'running'"),
            sqlite_where=text("status = 'running'"),
        ),
    )


class PipelineLog(Base):
    """Step-by-step events inside a run."""

    __tablename__ = "pipeline_logs"

    log_id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("pipeline_runs.run_id", ondelete="CASCADE"))
    logged_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now)
    level: Mapped[str] = mapped_column(String(10))
    stage: Mapped[str] = mapped_column(String(30))
    message: Mapped[str] = mapped_column(Text)
    records: Mapped[int | None] = mapped_column(Integer)
    duration_seconds: Mapped[float | None] = mapped_column(Numeric(10, 2, asdecimal=False))

    __table_args__ = (
        Index("ix_pipeline_logs_run_id", "run_id"),
        Index("ix_pipeline_logs_logged_at", "logged_at"),
    )


class DataQualityReport(Base):
    """One row per check, per dataset, per run."""

    __tablename__ = "data_quality_reports"

    report_id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("pipeline_runs.run_id", ondelete="CASCADE"))
    dataset: Mapped[str] = mapped_column(String(40))
    stage: Mapped[str] = mapped_column(String(10))  # 'raw' (as received) or 'clean' (gate before loading)
    check_name: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(10))
    records_checked: Mapped[int] = mapped_column(Integer)
    records_failed: Mapped[int] = mapped_column(Integer)
    failure_rate: Mapped[float] = mapped_column(Numeric(7, 4, asdecimal=False))
    message: Mapped[str] = mapped_column(Text)
    details: Mapped[dict | None] = mapped_column(JsonDocument)
    checked_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now)

    __table_args__ = (
        CheckConstraint("status IN ('passed', 'warning', 'failed')", name="ck_dq_status"),
        CheckConstraint("stage IN ('raw', 'clean')", name="ck_dq_stage"),
        Index("ix_dq_run_dataset", "run_id", "dataset"),
    )


class RejectedRecord(Base):
    """Quarantine: rows that failed a rule, kept with the reason instead of being dropped silently."""

    __tablename__ = "rejected_records"

    rejected_id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("pipeline_runs.run_id", ondelete="CASCADE"))
    dataset: Mapped[str] = mapped_column(String(40))
    source: Mapped[str | None] = mapped_column(String(120))
    record_key: Mapped[str | None] = mapped_column(String(80))
    reason: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict | None] = mapped_column(JsonDocument)
    rejected_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now)

    __table_args__ = (Index("ix_rejected_run_dataset", "run_id", "dataset"),)


class IngestedFile(Base):
    """Register of every file received. The unique checksum blocks accidental re-ingestion."""

    __tablename__ = "ingestion_files"

    file_id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    dataset: Mapped[str] = mapped_column(String(40))
    original_name: Mapped[str] = mapped_column(String(255))
    stored_path: Mapped[str] = mapped_column(String(500))
    file_format: Mapped[str] = mapped_column(String(10))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    row_count: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20))
    ingested_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now)
    processed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("pipeline_runs.run_id", ondelete="SET NULL"))
    error_message: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        UniqueConstraint("dataset", "sha256", name="uq_ingestion_files_checksum"),
        CheckConstraint("status IN ('landed', 'processed', 'failed')", name="ck_ingestion_files_status"),
        Index("ix_ingestion_files_status", "status"),
    )


class Watermark(Base):
    """How far each incremental source has been read, so the next run asks only for newer rows."""

    __tablename__ = "pipeline_watermarks"

    source_name: Mapped[str] = mapped_column(String(60), primary_key=True)
    watermark: Mapped[str] = mapped_column(String(40))
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now)
    run_id: Mapped[str | None] = mapped_column(String(40))
