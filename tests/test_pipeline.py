"""Whole runs, from landed files to the warehouse."""

from datetime import timedelta

import httpx
import pytest
from sqlalchemy import func, insert, select

from config.settings import SAMPLE_DIR
from database.models import Order, OrderItem, PipelineRun, RejectedRecord, utc_now
from database.source_pos import seed_source_database
from monitoring.pipeline_monitor import PipelineMonitor, get_run, list_logs, list_runs, run_statistics
from pipeline import extract
from pipeline.errors import ExtractionError, PipelineBusyError
from pipeline.ingest import ingest_bytes, ingest_path, list_files
from pipeline.orchestrator import run_pipeline
from validation.quality_checks import list_reports


def reconcile(counters) -> None:
    """Every extracted record must have exactly one fate."""
    assert (
        counters.records_extracted
        == counters.duplicates_removed + counters.records_transformed + counters.records_failed
    )
    assert (
        counters.records_transformed
        == counters.records_inserted + counters.records_updated + counters.records_unchanged
    )


def scalar(engine, statement):
    with engine.connect() as connection:
        return connection.execute(statement).scalar_one()


def test_full_run_loads_everything_and_records_it(loaded):
    run = list_runs(engine=loaded).iloc[0]
    assert (run["status"], run["records_extracted"], run["records_loaded"], run["records_failed"]) == (
        "success",
        11,
        11,
        0,
    )
    assert run["success_rate"] == 100 and run["finished_at"] >= run["started_at"] and run["duration_seconds"] > 0
    assert float(scalar(loaded, select(func.sum(Order.order_total)))) == 1900 + 1000 + 3000
    assert set(list_files(engine=loaded)["status"]) == {"processed"}
    assert {"start", "extract", "validate_raw", "transform", "validate_clean", "load", "finish"} <= set(
        list_logs(engine=loaded)["stage"]
    )
    assert set(list_reports(engine=loaded)["stage"]) == {"raw", "clean"}


def test_running_again_finds_nothing_new(loaded):
    summary = run_pipeline("test", loaded)
    assert summary.status == "success" and summary.counters.records_extracted == 0
    assert "Nothing new to process" in list_logs(run_id=summary.run_id, engine=loaded)["message"].tolist()


def test_incremental_file_updates_and_inserts(loaded):
    newer = b"""[{"orderId": "WEB-3", "customerId": "CUST-1", "orderDate": "2025-03-10", "orderStatus": "delivered"},
                 {"orderId": "WEB-4", "customerId": "CUST-2", "orderDate": "2025-03-12", "orderStatus": "processing"}]"""
    ingest_bytes("orders", "more.json", newer, loaded)
    counters = run_pipeline("test", loaded).counters
    assert (counters.records_inserted, counters.records_updated) == (1, 1)
    reconcile(counters)


def test_items_of_a_rejected_order_are_quarantined_with_it(small_dataset):
    ingest_bytes(
        "orders",
        "bad.json",
        b'[{"orderId": "WEB-9", "customerId": "GHOST", "orderDate": "2025-01-01", "orderStatus": "shipped"}]',
        small_dataset,
    )
    ingest_bytes(
        "order_items", "bad.csv", b"order_id,line_no,sku,qty,unit_price\nWEB-9,1,PROD-1,1,500\n", small_dataset
    )
    summary = run_pipeline("test", small_dataset)
    assert summary.status == "success" and summary.counters.records_failed == 2
    with small_dataset.connect() as connection:
        reasons = (
            connection.execute(select(RejectedRecord.dataset, RejectedRecord.reason).order_by(RejectedRecord.dataset))
            .tuples()
            .all()
        )
    assert reasons == [
        ("order_items", "order_id does not exist in orders"),
        ("orders", "customer_id does not exist in customers"),
    ]


def test_one_broken_source_does_not_stop_the_others(small_dataset, settings, monkeypatch):
    settings(rest_api_url="http://partner.test/orders")

    def down(*_args, **_kwargs):
        raise ExtractionError("API unavailable after 3 attempts (ConnectError)")

    monkeypatch.setattr(extract, "extract_rest_api", down)
    summary = run_pipeline("test", small_dataset)
    assert summary.status == "partial" and summary.counters.records_inserted == 11
    assert "API unavailable" in get_run(summary.run_id, small_dataset)["error_message"]


def test_api_orders_are_loaded_and_the_watermark_moves(loaded, settings, monkeypatch):
    settings(rest_api_url="http://partner.test/orders")
    record = {
        "order_id": "MKT-1", "buyer": {"customer_id": "CUST-1"}, "placed_on": "2025-04-01", "state": "DELIVERED", "payment": "upi",
        "updated_at": "2025-04-03T10:00:00", "lines": [{"line": 1, "sku": "PROD-1", "qty": 1, "price": 500, "discount": 0}],
    }  # fmt: skip
    real = extract.extract_rest_api
    transport = httpx.MockTransport(lambda _r: httpx.Response(200, json={"data": [record], "total_pages": 1}))
    monkeypatch.setattr(extract, "extract_rest_api", lambda since=None: real(since=since, transport=transport))

    assert run_pipeline("test", loaded).counters.records_inserted == 2
    assert extract.read_watermark(extract.REST_SOURCE, loaded) == "2025-04-03T10:00:00"
    again = run_pipeline("test", loaded).counters
    assert (again.records_inserted, again.records_updated, again.records_unchanged) == (0, 0, 2)


def test_mostly_bad_file_trips_the_circuit_breaker(loaded):
    lines = "".join(f"WEB-1,{n},PROD-1,{-1 if n % 2 else 1},500\n" for n in range(10, 40))
    ingest_bytes("order_items", "bad.csv", b"order_id,line_no,sku,qty,unit_price\n" + lines.encode(), loaded)
    before = scalar(loaded, select(func.count()).select_from(OrderItem))
    summary = run_pipeline("test", loaded)
    assert summary.status == "failed" and "above the 30% limit" in summary.errors[0]
    assert scalar(loaded, select(func.count()).select_from(OrderItem)) == before
    bad = list_files(engine=loaded).iloc[0]
    assert (bad["original_name"], bad["status"]) == ("bad.csv", "failed")
    assert run_pipeline("test", loaded).status == "success"  # the bad file no longer blocks later runs
    ingest_bytes(
        "order_items", "bad.csv", b"order_id,line_no,sku,qty,unit_price\n" + lines.encode(), loaded
    )  # retry allowed


def test_unexpected_error_marks_the_run_failed_without_leaking_details(small_dataset, monkeypatch):
    def explode(*_args):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr("pipeline.orchestrator.transform_all", explode)
    summary = run_pipeline("test", small_dataset)
    assert summary.status == "failed" and summary.errors == [
        "Unexpected RuntimeError. See the application log for details."
    ]
    assert set(list_files(engine=small_dataset)["status"]) == {"landed"}  # still queued for the next run


def test_only_one_run_at_a_time(engine):
    first = PipelineMonitor.start("test", engine)
    with pytest.raises(PipelineBusyError):
        PipelineMonitor.start("test", engine)
    first.finish("success")
    PipelineMonitor.start("test", engine).finish("success")
    assert run_statistics(engine)["run_success_rate"] == 100


def test_a_run_whose_process_died_does_not_block_forever(engine):
    with engine.begin() as connection:
        connection.execute(
            insert(PipelineRun).values(
                run_id="dead", status="running", triggered_by="test", started_at=utc_now() - timedelta(hours=2)
            )
        )
    assert run_pipeline("test", engine).status == "success"
    assert get_run("dead", engine)["status"] == "failed"


def test_sample_data_end_to_end(engine):
    """The shipped sample files, with their planted faults, produce exactly these results."""
    seed_source_database(engine)
    for dataset, name in (("customers", "customers.csv"), ("products", "products.xlsx"), ("orders", "orders.json"), ("order_items", "order_items.csv")):  # fmt: skip
        ingest_path(dataset, SAMPLE_DIR / name, engine)
    first = run_pipeline("test", engine)
    assert first.status == "success"
    reconcile(first.counters)
    assert first.counters.duplicates_removed == 160 and 0 < first.counters.records_failed < 300

    for dataset, name in (("orders", "orders_2026_12.json"), ("order_items", "order_items_2026_12.csv")):
        ingest_path(dataset, SAMPLE_DIR / "incremental" / name, engine)
    second = run_pipeline("test", engine)
    reconcile(second.counters)
    assert second.counters.records_updated == 51 and second.counters.records_failed == 0
    items, orders = (
        scalar(engine, select(func.sum(OrderItem.line_total))),
        scalar(engine, select(func.sum(Order.order_total))),
    )
    assert float(items) == pytest.approx(float(orders))
