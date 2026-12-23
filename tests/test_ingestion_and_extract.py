"""Reading files, the REST API and the store database."""

import io
import json
from datetime import date, datetime

import httpx
import pandas as pd
import pytest
from sqlalchemy import insert

from database.source_pos import pos_order_items, pos_orders, seed_source_database, source_metadata
from pipeline.errors import DuplicateFileError, ExtractionError, IngestionError
from pipeline.extract import extract_file, extract_rest_api, extract_store_database, flatten_api_orders, landed_files
from pipeline.file_validation import read_table, safe_filename, validate_file
from pipeline.ingest import ingest_bytes, ingest_path, list_files
from tests.conftest import CUSTOMERS_CSV


def excel_bytes(frame: pd.DataFrame) -> bytes:
    buffer = io.BytesIO()
    frame.to_excel(buffer, index=False)
    return buffer.getvalue()


# --------------------------------------------------------------------------- file formats


def test_reads_csv_json_and_excel_into_the_same_table():
    expected = pd.DataFrame({"id": ["1", "2"], "name": ["a", "b"]})
    csv = read_table(b"id,name\n1,a\n2,b\n", "csv")
    from_json = read_table(json.dumps(expected.to_dict("records")).encode(), "json")
    excel = read_table(excel_bytes(expected), "excel")
    for frame in (csv, from_json, excel):
        assert frame.astype(str).to_dict("records") == expected.to_dict("records")


def test_csv_written_by_excel_on_windows_is_readable():
    assert read_table("name\nJosé\n".encode("cp1252"), "csv")["name"][0] == "José"


def test_json_may_wrap_the_records_in_an_object():
    assert len(read_table(b'{"orders": [{"id": 1}, {"id": 2}]}', "json")) == 2


@pytest.mark.parametrize(
    ("name", "content", "message"),
    [
        ("customers.pdf", b"%PDF", "Unsupported file type"),
        ("customers", b"a,b", "Unsupported file type"),
        ("customers.csv", b"   ", "empty"),
        ("customers.csv", b"Customer ID,First Name,Last Name,State\n", "no data rows"),
        ("customers.csv", b"a\x00b", "binary data"),
        ("customers.xlsx", b"just text", "not an Excel workbook"),
        ("customers.json", b"{not json", "not valid json"),
        ("customers.json", b'["a", "b"]', "array of records"),
        ("customers.csv", b"colour,size\nred,5\n", "Missing columns: customer_id"),
    ],
)
def test_bad_files_are_refused_with_a_reason(name, content, message):
    with pytest.raises(IngestionError, match=message):
        validate_file(name, content, "customers")


def test_file_above_the_size_limit_is_refused(settings):
    settings(max_upload_mb=1)
    with pytest.raises(IngestionError, match="larger than the 1 MB limit"):
        validate_file("customers.csv", b"x" * (1024 * 1024 + 1), "customers")


@pytest.mark.parametrize("name", ["../../etc/passwd.csv", "..\\..\\windows\\x.csv", "/abs/x.csv", ".hidden.csv"])
def test_filename_cannot_escape_the_raw_folder(name):
    cleaned = safe_filename(name)
    assert "/" not in cleaned and "\\" not in cleaned and not cleaned.startswith(".")


# --------------------------------------------------------------------------- landing


def test_ingestion_stores_the_raw_file_untouched_and_registers_it(engine):
    entry = ingest_bytes("customers", "my customers.csv", CUSTOMERS_CSV, engine)
    assert open(entry["stored_path"], "rb").read() == CUSTOMERS_CSV
    register = list_files(engine=engine).iloc[0]
    assert (register["status"], register["row_count"], register["original_name"]) == ("landed", 2, "my_customers.csv")
    assert register["ingested_at"] is not None and len(register["sha256"]) == 64


def test_same_content_is_not_ingested_twice_even_under_another_name(engine):
    ingest_bytes("customers", "a.csv", CUSTOMERS_CSV, engine)
    with pytest.raises(DuplicateFileError, match="already ingested as 'a.csv'"):
        ingest_bytes("customers", "b.csv", CUSTOMERS_CSV, engine)
    assert len(list_files(engine=engine)) == 1


def test_missing_file_gives_a_clear_error(engine, tmp_path):
    with pytest.raises(IngestionError, match="File not found"):
        ingest_path("customers", tmp_path / "nope.csv", engine)


def test_extract_reports_a_raw_file_that_was_deleted(engine, tmp_path):
    ingest_bytes("customers", "a.csv", CUSTOMERS_CSV, engine)
    entry = landed_files(engine)[0]
    with pytest.raises(ExtractionError, match="Raw file is missing"):
        extract_file({**entry, "stored_path": str(tmp_path / "gone.csv")})


# --------------------------------------------------------------------------- REST API

API_ORDER = {
    "order_id": "MKT-1",
    "buyer": {"customer_id": "CUST-1"},
    "placed_on": "2025-02-01",
    "state": "DELIVERED",
    "payment": "upi",
    "fulfilment": {"shipped_on": "2025-02-02", "delivered_on": None},
    "updated_at": "2025-02-02T10:00:00",
    "lines": [
        {"line": 1, "sku": "PROD-1", "qty": 2, "price": 500, "discount": 0},
        {"line": 2, "sku": "PROD-2", "qty": 1, "price": 90},
    ],
}


def test_nested_api_orders_become_order_rows_and_item_rows():
    orders, items = flatten_api_orders([API_ORDER, {"order_id": "MKT-2", "buyer": None, "lines": None}])
    assert orders["order_id"].tolist() == ["MKT-1", "MKT-2"]
    assert orders.loc[0, ["customer_id", "sales_channel", "shipped_date"]].tolist() == [
        "CUST-1",
        "marketplace",
        "2025-02-02",
    ]
    assert items["order_id"].tolist() == ["MKT-1", "MKT-1"]


def test_api_reads_every_page_and_sends_the_watermark(settings):
    settings(rest_api_url="http://partner.test/orders")
    seen = []

    def server(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["page"])
        seen.append((page, request.url.params["updated_since"]))
        record = {**API_ORDER, "order_id": f"MKT-{page}", "updated_at": f"2025-02-0{page}T00:00:00"}
        return httpx.Response(200, json={"data": [record], "total_pages": 3})

    batch = extract_rest_api(since="2025-01-01T00:00:00", transport=httpx.MockTransport(server))
    assert seen == [(1, "2025-01-01T00:00:00"), (2, "2025-01-01T00:00:00"), (3, "2025-01-01T00:00:00")]
    assert len(batch.frames["orders"]) == 3 and len(batch.frames["order_items"]) == 6
    assert batch.watermark == "2025-02-03T00:00:00"


def test_api_retries_a_server_error_then_succeeds(settings, monkeypatch):
    settings(rest_api_url="http://partner.test/orders")
    monkeypatch.setattr("pipeline.extract.time.sleep", lambda _s: None)
    answers = iter([httpx.Response(503), httpx.Response(429), httpx.Response(200, json={"data": [API_ORDER]})])
    batch = extract_rest_api(transport=httpx.MockTransport(lambda _r: next(answers)))
    assert len(batch.frames["orders"]) == 1


def test_api_does_not_retry_a_refused_request(settings):
    settings(rest_api_url="http://partner.test/orders")
    calls = []

    def server(_request):
        calls.append(1)
        return httpx.Response(403)

    with pytest.raises(ExtractionError, match="HTTP 403"):
        extract_rest_api(transport=httpx.MockTransport(server))
    assert len(calls) == 1


def test_api_is_skipped_when_not_configured():
    assert extract_rest_api() is None


# --------------------------------------------------------------------------- store database


def test_store_database_is_read_incrementally_and_in_batches(engine, settings):
    settings(batch_size=2)
    source_metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(
            insert(pos_orders),
            [
                {"order_id": f"POS-{day}", "customer_id": "CUST-1", "order_date": date(2025, 2, day), "status": "delivered",
                 "payment_method": "upi", "updated_at": datetime(2025, 2, day, 20)}
                for day in range(1, 6)
            ],
        )  # fmt: skip
        connection.execute(
            insert(pos_order_items),
            [{"order_id": f"POS-{d}", "line_number": 1, "product_id": "PROD-1", "quantity": 1, "unit_price": 10, "discount_pct": 0}
             for d in range(1, 6)],
        )  # fmt: skip
    everything = extract_store_database(engine=engine)
    assert everything.rows == 10 and everything.watermark == "2025-02-05T20:00:00"
    assert set(everything.frames["orders"]["sales_channel"]) == {"store"}

    newer = extract_store_database(since="2025-02-04T20:00:00", engine=engine)
    assert newer.frames["orders"]["order_id"].tolist() == [
        "POS-4",
        "POS-5",
    ]  # the boundary row is read again on purpose


def test_store_database_is_skipped_until_it_exists(engine):
    assert extract_store_database(engine=engine) is None


def test_seeding_the_store_database_twice_adds_nothing(engine):
    assert seed_source_database(engine) > 1000
    assert seed_source_database(engine) == 0
