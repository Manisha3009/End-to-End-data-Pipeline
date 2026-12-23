"""Data quality checks."""

import pandas as pd
import pytest

from pipeline.transform import transform_order_items, transform_orders
from tests.conftest import rows
from tests.test_transform import PRICES, TODAY, item, order
from validation.quality_checks import check_clean, check_raw, check_references, quality_score


def by_name(results) -> dict:
    return {result.check_name: result for result in results}


def many_items(count: int, **bad) -> pd.DataFrame:
    """`count` good lines plus one faulty line."""
    good = [item(line_number=i) for i in range(1, count + 1)]
    return rows(*good, item(line_number=count + 1, **bad))


def test_clean_data_passes_every_check():
    checks = check_raw(rows(item(), item(line_number=2)), "order_items")
    assert {c.status for c in checks} == {"passed"} and len(checks) == 6


@pytest.mark.parametrize(
    ("changes", "check"),
    [
        ({"product_id": None}, "null_values"),
        ({"quantity": "two"}, "data_types"),
        ({"quantity": -3}, "negative_amounts"),
        ({"unit_price": -3}, "negative_amounts"),
        ({"quantity": 60}, "outliers"),
    ],
)
def test_each_fault_is_caught_by_its_check(changes, check):
    result = by_name(check_raw(many_items(20, **changes), "order_items"))[check]
    assert (result.status, result.records_failed) == ("warning", 1)
    assert result.details["sample_keys"] == ["WEB-1-21"]


def test_duplicates_and_invalid_dates_are_counted():
    checks = by_name(check_raw(rows(order(), order(), order(order_id="WEB-2", order_date="2025-13-45")), "orders"))
    assert checks["duplicate_records"].records_failed == 1
    assert checks["invalid_dates"].details["by_column"] == {"order_date": 1}


def test_missing_column_fails_the_schema_check():
    results = check_raw(rows({"order_id": "WEB-1", "status": "shipped"}), "orders")
    assert len(results) == 1 and results[0].status == "failed"
    assert results[0].details["missing_columns"] == ["customer_id", "order_date"]


def test_status_depends_on_how_many_rows_are_bad():
    few = by_name(check_raw(many_items(20, quantity=-1), "order_items"))["negative_amounts"]
    many = by_name(check_raw(rows(item(quantity=-1), item(line_number=2)), "order_items"))["negative_amounts"]
    assert (few.status, many.status) == ("warning", "failed")


def test_referential_integrity():
    clean = transform_orders(rows(order(), order(order_id="WEB-2", customer_id="GHOST")), TODAY).clean
    result = check_references(clean, "orders", {"customers": {"CUST-1"}})[0]
    assert (result.check_name, result.records_failed) == ("referential_integrity_customer_id", 1)


def test_gate_passes_transformed_data():
    assert check_clean(transform_order_items(rows(item()), PRICES).clean, "order_items").status == "passed"
    assert check_clean(transform_orders(rows(order()), TODAY).clean, "orders").status == "passed"


def test_gate_stops_data_that_a_transform_bug_let_through():
    clean = transform_order_items(rows(item(), item(line_number=2)), PRICES).clean
    clean.loc[0, "quantity"] = -5
    clean.loc[1, "line_total"] = 1.0
    result = check_clean(clean, "order_items")
    assert result.status == "failed" and len(result.details["violations"]) == 2


def test_quality_score_averages_the_raw_checks():
    reports = pd.DataFrame(
        {"stage": ["raw", "raw", "clean"], "records_checked": [100, 100, 100], "failure_rate": [0.0, 0.1, 1.0]}
    )
    assert quality_score(reports) == 95.0
