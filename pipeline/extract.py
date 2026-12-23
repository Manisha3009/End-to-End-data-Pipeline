"""EXTRACT: read new records from files, the partner REST API and the store database.

Each source returns a `SourceBatch`. Nothing is cleaned here. The only change made
is flattening the API's nested documents into rows, because a table needs rows.

API and database reads are incremental: a watermark remembers the newest
`updated_at` already loaded, and the next run asks for that moment onwards. The
boundary is inclusive (>=) on purpose: a few rows are read twice, but none are
missed, and the load step recognises repeats as unchanged.
"""

import json
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
from sqlalchemy import Engine, select

from config.settings import get_settings
from database.connection import get_engine, get_source_engine
from database.models import IngestedFile, Watermark, utc_now
from database.source_pos import pos_order_items, pos_orders, source_is_available
from monitoring.logger import get_logger
from pipeline.errors import ExtractionError, IngestionError
from pipeline.file_validation import read_table

logger = get_logger("extract")

REST_SOURCE = "marketplace_api"
DATABASE_SOURCE = "store_database"


@dataclass
class SourceBatch:
    """Raw rows from one source, grouped by dataset."""

    name: str
    kind: str  # 'file', 'rest_api' or 'database'
    frames: dict[str, pd.DataFrame] = field(default_factory=dict)
    file_id: int | None = None
    watermark: str | None = None

    @property
    def rows(self) -> int:
        return sum(len(frame) for frame in self.frames.values())


# --------------------------------------------------------------------------- files


def landed_files(engine: Engine | None = None) -> list[dict]:
    """Files waiting to be processed, oldest first."""
    with (engine or get_engine()).connect() as connection:
        rows = connection.execute(
            select(IngestedFile.__table__).where(IngestedFile.status == "landed").order_by(IngestedFile.file_id)
        ).mappings()  # fmt: skip
        return [dict(row) for row in rows]


def extract_file(entry: dict) -> SourceBatch:
    path = Path(entry["stored_path"])
    if not path.is_file():
        raise ExtractionError(f"Raw file is missing: {entry['original_name']}. Upload it again.")
    try:
        frame = read_table(path.read_bytes(), entry["file_format"])
    except IngestionError as error:
        raise ExtractionError(f"{entry['original_name']}: {error}") from error
    # The web shop's order export does not say which channel it is.
    if entry["dataset"] == "orders" and not {"sales_channel", "salesChannel", "channel"} & set(frame.columns):
        frame["sales_channel"] = "web"
    return SourceBatch(entry["original_name"], "file", {entry["dataset"]: frame}, file_id=entry["file_id"])


# --------------------------------------------------------------------------- REST API


def fetch_json(client: httpx.Client, url: str, params: dict[str, Any], max_retries: int) -> dict:
    """GET with exponential backoff. Retries only what can heal: network errors, 429 and 5xx."""
    for attempt in range(1, max_retries + 1):
        try:
            response = client.get(url, params=params)
            if response.status_code != 429 and response.status_code < 500:
                response.raise_for_status()
                return response.json()
            problem = f"HTTP {response.status_code}"
        except httpx.HTTPStatusError as error:  # 4xx: asking again will not help
            raise ExtractionError(f"API refused the request: HTTP {error.response.status_code}") from error
        except httpx.TransportError as error:
            problem = type(error).__name__
        except ValueError as error:
            raise ExtractionError("API did not return valid JSON") from error
        if attempt < max_retries:
            time.sleep(min(2 ** (attempt - 1), 30))
            logger.warning("API attempt %d/%d failed (%s), retrying", attempt, max_retries, problem)
    raise ExtractionError(f"API unavailable after {max_retries} attempts ({problem})")


def flatten_api_orders(records: list[dict]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """One nested document becomes one order row and one row per line."""
    orders, items = [], []
    for record in records:
        fulfilment = record.get("fulfilment") or {}
        orders.append(
            {
                "order_id": record.get("order_id"),
                "customer_id": (record.get("buyer") or {}).get("customer_id"),
                "order_date": record.get("placed_on"),
                "status": record.get("state"),
                "payment_method": record.get("payment"),
                "sales_channel": "marketplace",
                "shipped_date": fulfilment.get("shipped_on"),
                "delivered_date": fulfilment.get("delivered_on"),
            }
        )
        for line in record.get("lines") or []:
            items.append({"order_id": record.get("order_id"), **line})
    return pd.DataFrame(orders), pd.DataFrame(items)


def extract_rest_api(since: str | None = None, transport: httpx.BaseTransport | None = None) -> SourceBatch | None:
    """Read every page from the partner API. Returns None when no API is configured."""
    settings = get_settings()
    if not settings.rest_api_url:
        return None
    headers = {}
    if settings.rest_api_token:
        headers["Authorization"] = f"Bearer {settings.rest_api_token.get_secret_value()}"

    records: list[dict] = []
    page, total_pages = 1, 1
    with httpx.Client(timeout=settings.rest_api_timeout_seconds, headers=headers, transport=transport) as client:
        while page <= total_pages:
            params: dict[str, Any] = {"page": page, "page_size": settings.rest_api_page_size}
            if since:
                params["updated_since"] = since
            body = fetch_json(client, settings.rest_api_url, params, settings.rest_api_max_retries)
            if not isinstance(body, dict) or not isinstance(body.get("data"), list):
                raise ExtractionError("API response has no 'data' list")
            records.extend(body["data"])
            total_pages = int(body.get("total_pages", 1))
            page += 1

    batch = SourceBatch(REST_SOURCE, "rest_api")
    if records:
        _snapshot("rest_api", "marketplace_orders.json", json.dumps(records, ensure_ascii=False))
        orders, items = flatten_api_orders(records)
        batch.frames = {"orders": orders, "order_items": items}
        batch.watermark = max((r["updated_at"] for r in records if r.get("updated_at")), default=None)
    return batch


# --------------------------------------------------------------------------- database


def extract_store_database(since: str | None = None, engine: Engine | None = None) -> SourceBatch | None:
    """Read store orders from PostgreSQL in batches. Returns None when the source has not been set up."""
    settings = get_settings()
    engine = engine or get_source_engine()
    if not source_is_available(engine):
        if settings.source_database_url:
            raise ExtractionError("SOURCE_DATABASE_URL is set, but it has no 'pos_orders' table")
        return None

    order_query = select(pos_orders).order_by(pos_orders.c.updated_at, pos_orders.c.order_id)
    item_query = select(pos_order_items).join(pos_orders, pos_orders.c.order_id == pos_order_items.c.order_id)
    if since:
        moment = datetime.fromisoformat(since)
        order_query = order_query.where(pos_orders.c.updated_at >= moment)
        item_query = item_query.where(pos_orders.c.updated_at >= moment)

    batch = SourceBatch(DATABASE_SOURCE, "database")
    # stream_results keeps rows on the server until needed, so memory stays flat for large tables.
    with engine.connect().execution_options(stream_results=True) as connection:
        orders = _read_in_batches(connection, order_query, settings.batch_size)
        items = _read_in_batches(connection, item_query, settings.batch_size)
    if orders.empty:
        return batch
    _snapshot("database", "pos_orders.csv", orders.to_csv(index=False))
    batch.watermark = pd.to_datetime(orders["updated_at"]).max().isoformat()
    batch.frames = {"orders": orders.drop(columns="updated_at").assign(sales_channel="store"), "order_items": items}
    return batch


def _read_in_batches(connection, query, batch_size: int) -> pd.DataFrame:
    chunks = list(pd.read_sql(query, connection, chunksize=batch_size))
    return pd.concat(chunks, ignore_index=True) if chunks else pd.DataFrame()


# --------------------------------------------------------------------------- shared


def _snapshot(folder: str, name: str, text: str) -> None:
    """Keep the raw API or database response next to the raw files."""
    target = get_settings().raw_dir / folder
    target.mkdir(parents=True, exist_ok=True)
    (target / f"{utc_now():%Y%m%dT%H%M%S}_{name}").write_text(text, encoding="utf-8")


def read_watermark(source: str, engine: Engine | None = None) -> str | None:
    with (engine or get_engine()).connect() as connection:
        return connection.execute(select(Watermark.watermark).where(Watermark.source_name == source)).scalar()
