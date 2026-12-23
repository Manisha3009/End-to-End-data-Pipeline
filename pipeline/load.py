"""LOAD: write clean rows to PostgreSQL, once each, all or nothing.

Everything a run writes (four tables, order totals, file statuses, watermarks) is
one transaction. If any part fails, the database rolls back to exactly what it
was, so readers never see orders without their items.

Loading is idempotent. Each row carries a fingerprint of its content
(`record_hash`), and incoming rows are compared with what is stored:
    key not found        -> insert
    key found, new hash  -> update
    key found, same hash -> leave alone
"""

import hashlib
import time
from dataclasses import dataclass, field

import pandas as pd
from sqlalchemy import Connection, Engine, Table, func, or_, select, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import InterfaceError, OperationalError, SQLAlchemyError

from database.connection import get_engine
from database.models import Base, Customer, IngestedFile, Order, OrderItem, Product, RejectedRecord, Watermark, utc_now
from monitoring.logger import get_logger
from monitoring.redaction import redact_secrets
from pipeline.errors import LoadError

logger = get_logger("load")

MODELS: dict[str, type[Base]] = {"customers": Customer, "products": Product, "orders": Order, "order_items": OrderItem}
AUDIT_COLUMNS = {"record_hash", "created_at", "updated_at", "last_run_id"}
CALCULATED_IN_SQL = {"item_count", "order_total"}
KEY_BATCH = 1000  # keys per IN (...) list
MAX_ATTEMPTS = 3


@dataclass
class LoadStats:
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0

    @property
    def written(self) -> int:
        return self.inserted + self.updated


@dataclass
class LoadPlan:
    """Everything one run wants to write."""

    run_id: str
    frames: dict[str, pd.DataFrame]
    file_ids: list[int] = field(default_factory=list)
    watermarks: dict[str, str] = field(default_factory=dict)


def business_columns(table: Table) -> list[str]:
    return [c.name for c in table.columns if c.name not in AUDIT_COLUMNS | CALCULATED_IN_SQL]


def to_records(frame: pd.DataFrame, columns: list[str]) -> list[dict]:
    """Convert to plain Python values the database driver understands (None, date, int, float, bool)."""
    result = frame[columns].copy()
    for column in columns:
        if pd.api.types.is_datetime64_any_dtype(result[column]):
            result[column] = pd.Series(
                [None if pd.isna(v) else v.date() for v in result[column]], index=result.index, dtype=object
            )
    return result.astype(object).where(result.notna(), None).to_dict("records")


def record_hash(record: dict) -> str:
    """Fingerprint of a row's content. Used to detect change, not for security."""
    joined = "\x1f".join("" if value is None else str(value) for value in record.values())
    return hashlib.md5(joined.encode("utf-8"), usedforsecurity=False).hexdigest()


def _chunks(values: list, size: int = KEY_BATCH):
    for start in range(0, len(values), size):
        yield values[start : start + size]


def existing_hashes(connection: Connection, table: Table, keys: list[str]) -> dict[str, str]:
    key = next(iter(table.primary_key.columns))
    found: dict[str, str] = {}
    for chunk in _chunks(keys):
        found.update(connection.execute(select(key, table.c.record_hash).where(key.in_(chunk))).tuples().all())
    return found


def existing_keys(engine: Engine, dataset: str, keys: set[str]) -> set[str]:
    """Which of these keys are already in the warehouse? Used by the referential integrity check."""
    if not keys:
        return set()
    with engine.connect() as connection:
        return set(existing_hashes(connection, MODELS[dataset].__table__, sorted(keys)))


def stored_list_prices(engine: Engine) -> pd.Series:
    table = Product.__table__
    with engine.connect() as connection:
        rows = connection.execute(select(table.c.product_id, table.c.list_price)).tuples().all()
    return pd.Series(dict(rows), dtype=float)


def upsert(connection: Connection, dataset: str, frame: pd.DataFrame, run_id: str) -> LoadStats:
    """Insert new rows, update changed rows, skip identical ones."""
    table = MODELS[dataset].__table__
    key = next(iter(table.primary_key.columns)).name
    records = to_records(frame, business_columns(table))
    stored = existing_hashes(connection, table, [record[key] for record in records])

    stats, changed, now = LoadStats(), [], utc_now()
    for record in records:
        fingerprint = record_hash(record)
        previous = stored.get(record[key])
        if previous == fingerprint:
            stats.unchanged += 1
            continue
        if previous is None:
            stats.inserted += 1
        else:
            stats.updated += 1
        changed.append(
            {**record, "record_hash": fingerprint, "created_at": now, "updated_at": now, "last_run_id": run_id}
        )
    if not changed:
        return stats

    # ON CONFLICT is standard in both databases. It is the safety net if another
    # writer added the same key after the comparison above.
    dialect = postgresql if connection.dialect.name == "postgresql" else sqlite
    statement = dialect.insert(table)
    statement = statement.on_conflict_do_update(
        index_elements=[key],
        set_={name: statement.excluded[name] for name in changed[0] if name not in (key, "created_at")},
    )
    connection.execute(statement, changed)
    return stats


def refresh_order_totals(connection: Connection, run_id: str) -> None:
    """Recalculate totals for orders this run touched.

    Done in SQL after loading because an order and its items can arrive in different runs.
    """
    items = OrderItem.__table__
    of_this_order = items.c.order_id == Order.order_id
    touched_items = select(items.c.order_id).where(items.c.last_run_id == run_id)
    connection.execute(
        update(Order)
        .where(or_(Order.last_run_id == run_id, Order.order_id.in_(touched_items)))
        .values(
            order_total=select(func.coalesce(func.sum(items.c.line_total), 0)).where(of_this_order).scalar_subquery(),
            item_count=select(func.count()).select_from(items).where(of_this_order).scalar_subquery(),
        )
    )


def _save_watermark(connection: Connection, source: str, value: str, run_id: str) -> None:
    changed = connection.execute(
        update(Watermark)
        .where(Watermark.source_name == source)
        .values(watermark=value, run_id=run_id, updated_at=utc_now())
    )
    if changed.rowcount == 0:
        connection.execute(Watermark.__table__.insert().values(source_name=source, watermark=value, run_id=run_id))


def _write(plan: LoadPlan, engine: Engine) -> dict[str, LoadStats]:
    with engine.begin() as connection:
        stats = {
            dataset: upsert(connection, dataset, plan.frames[dataset], plan.run_id)
            for dataset in MODELS  # parents first
            if dataset in plan.frames and not plan.frames[dataset].empty
        }
        refresh_order_totals(connection, plan.run_id)
        for source, value in plan.watermarks.items():
            _save_watermark(connection, source, value, plan.run_id)
        if plan.file_ids:
            connection.execute(
                update(IngestedFile)
                .where(IngestedFile.file_id.in_(plan.file_ids))
                .values(status="processed", processed_at=utc_now(), run_id=plan.run_id)
            )
    return stats


def load(plan: LoadPlan, engine: Engine | None = None) -> dict[str, LoadStats]:
    """Run the load transaction. Retries lost connections; other errors fail at once, already rolled back."""
    engine = engine or get_engine()
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            return _write(plan, engine)
        except (OperationalError, InterfaceError) as error:  # server restart, dropped connection, lock timeout
            if attempt == MAX_ATTEMPTS:
                raise LoadError(f"Database unavailable after {MAX_ATTEMPTS} attempts: {_short(error)}") from error
            logger.warning("Load attempt %d/%d failed (%s), retrying", attempt, MAX_ATTEMPTS, _short(error))
            time.sleep(2 ** (attempt - 1))
        except SQLAlchemyError as error:  # broken constraint or wrong type: retrying cannot help
            raise LoadError(f"Load rolled back: {_short(error)}") from error
    raise AssertionError("unreachable")


def _short(error: SQLAlchemyError) -> str:
    """First line of the driver's message. The full text would include row values."""
    text = str(getattr(error, "orig", None) or error).strip()
    return redact_secrets(text.splitlines()[0]) if text else type(error).__name__


def save_rejected(run_id: str, rejected: dict[str, pd.DataFrame], engine: Engine | None = None) -> int:
    """Write quarantined rows in their own transaction, so they are kept even if the load fails."""
    rows = [
        {"run_id": run_id, "dataset": dataset, **record}
        for dataset, frame in rejected.items()
        for record in frame.to_dict("records")
    ]
    if rows:
        with (engine or get_engine()).begin() as connection:
            connection.execute(RejectedRecord.__table__.insert(), rows)
    return len(rows)


def list_rejected(
    run_id: str | None = None, dataset: str | None = None, limit: int = 500, engine: Engine | None = None
) -> pd.DataFrame:
    table = RejectedRecord.__table__
    statement = select(table).order_by(table.c.rejected_id.desc()).limit(limit)
    if run_id:
        statement = statement.where(table.c.run_id == run_id)
    if dataset:
        statement = statement.where(table.c.dataset == dataset)
    with (engine or get_engine()).connect() as connection:
        rows = connection.execute(statement).mappings().all()
    return pd.DataFrame(rows, columns=[c.name for c in table.columns])


def mark_files_failed(file_ids: list[int], reason: str, run_id: str, engine: Engine | None = None) -> None:
    """Take bad files out of the queue, so one of them cannot block every later run."""
    if file_ids:
        with (engine or get_engine()).begin() as connection:
            connection.execute(
                update(IngestedFile)
                .where(IngestedFile.file_id.in_(file_ids))
                .values(
                    status="failed", error_message=redact_secrets(reason)[:1000], run_id=run_id, processed_at=utc_now()
                )
            )
