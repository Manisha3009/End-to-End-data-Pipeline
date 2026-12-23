"""Cleaning rules. Pure functions, so no database is needed."""

import pandas as pd
import pytest

from pipeline.contracts import standardise_columns, to_snake_case
from pipeline.transform import (
    flag_outliers,
    parse_dates,
    parse_numbers,
    reject_orphans,
    transform_customers,
    transform_order_items,
    transform_orders,
    transform_products,
)
from tests.conftest import rows

TODAY = pd.Timestamp("2025-06-30")
PRICES = pd.Series({"PROD-1": 500.0, "PROD-2": 1000.0})


def order(**changes) -> dict:
    return {"order_id": "WEB-1", "customer_id": "CUST-1", "order_date": "2025-02-01", "status": "delivered", **changes}


def item(**changes) -> dict:
    base = {
        "order_id": "WEB-1",
        "line_number": 1,
        "product_id": "PROD-1",
        "quantity": 2,
        "unit_price": 500,
        "discount_pct": 0.1,
    }
    return {**base, **changes}


# --------------------------------------------------------------------------- columns, types, dates


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("Customer ID", "customer_id"),
        ("customerId", "customer_id"),
        ("E-mail", "e_mail"),
        (" Unit  Price ", "unit_price"),
    ],
)
def test_column_names_become_snake_case(raw, clean):
    assert to_snake_case(raw) == clean


def test_aliases_map_to_the_canonical_name():
    frame = standardise_columns(
        pd.DataFrame(columns=["orderId", "line_no", "SKU", "Qty", "price", "discount"]), "order_items"
    )
    assert list(frame.columns) == ["order_id", "line_number", "product_id", "quantity", "unit_price", "discount_pct"]


def test_dates_in_every_known_format_and_impossible_dates():
    values = pd.Series(
        ["2025-02-01", "01/02/2025", "01-Feb-2025", "2025-02-01T09:30:00", "31/02/2025", "2025-13-45", "soon", None]
    )
    parsed = parse_dates(values)
    assert (parsed[:4] == pd.Timestamp("2025-02-01")).all()  # slash dates are day-first
    assert parsed[4:].isna().all()


def test_numbers_with_currency_signs_and_text():
    parsed = parse_numbers(pd.Series(["₹1,299.50", " 42 ", "two", None], dtype=object))
    assert parsed.tolist()[:2] == [1299.5, 42.0] and parsed[2:].isna().all()


# --------------------------------------------------------------------------- duplicates


def test_exact_and_key_duplicates_are_removed_keeping_the_latest():
    result = transform_orders(rows(order(status="shipped"), order(status="shipped"), order(status="delivered")), TODAY)
    assert result.duplicates_removed == 2
    assert result.clean["status"].tolist() == ["delivered"]


def test_rows_without_a_key_are_rejected_not_merged():
    result = transform_customers(
        rows(
            {"customer_id": None, "first_name": "A", "last_name": "X", "state": "TN"},
            {"customer_id": None, "first_name": "B", "last_name": "Y", "state": "TN"},
        )
    )
    assert result.duplicates_removed == 0 and len(result.rejected) == 2


# --------------------------------------------------------------------------- missing values


def test_missing_values_are_filled_only_where_that_is_safe():
    result = transform_customers(
        rows({"customer_id": "C1", "first_name": "asha", "last_name": "RAO", "state": "KA", "city": "N/A"})
    )
    row = result.clean.iloc[0]
    assert (row["city"], row["full_name"], row["state"], row["region"]) == ("Unknown", "Asha Rao", "Karnataka", "South")
    assert pd.isna(row["email"]) and pd.isna(row["signup_date"])


def test_missing_price_is_filled_from_the_catalogue_and_marked():
    result = transform_order_items(rows(item(unit_price=None), item(line_number=2, discount_pct=None)), PRICES)
    assert result.clean["unit_price"].tolist() == [500, 500]
    assert result.clean["price_imputed"].tolist() == [True, False]
    assert result.clean["discount_pct"].tolist() == [0.1, 0]


@pytest.mark.parametrize("column", ["order_id", "customer_id", "order_date", "status"])
def test_missing_critical_value_rejects_the_order(column):
    result = transform_orders(rows(order(**{column: "N/A"})), TODAY)
    assert result.clean.empty and f"{column} is missing" in result.rejected["reason"][0]


# --------------------------------------------------------------------------- invalid records


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"order_date": "31/02/2025"}, "order_date is not a valid value"),
        ({"order_date": "2031-01-01"}, "order_date is in the future"),
        ({"status": "lost"}, "status is not recognised"),
        ({"sales_channel": "fax"}, "sales_channel is not recognised"),
    ],
)
def test_invalid_orders_are_rejected_with_the_reason(changes, reason):
    result = transform_orders(rows(order(**changes)), TODAY)
    assert result.clean.empty and result.rejected["reason"].tolist() == [reason]


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"quantity": -1}, "quantity must be above zero"),
        ({"quantity": 0}, "quantity must be above zero"),
        ({"quantity": 1.5}, "quantity is not a whole number"),
        ({"quantity": "two"}, "quantity is not a valid value"),
        ({"quantity": 999}, "quantity is above the 500 limit"),
        ({"unit_price": -5}, "unit_price is negative"),
        ({"discount_pct": 1.8}, "discount_pct must be between 0 and 1"),
    ],
)
def test_invalid_items_are_rejected_with_the_reason(changes, reason):
    result = transform_order_items(rows(item(**changes)), PRICES)
    assert result.clean.empty and result.rejected["reason"].tolist() == [reason]


def test_a_row_with_several_faults_lists_them_all():
    result = transform_order_items(rows(item(quantity=-1, unit_price=-5)), PRICES)
    assert result.rejected["reason"][0] == "quantity must be above zero; unit_price is negative"


def test_products_need_a_real_price():
    base = {"product_id": "P1", "product_name": "Mat", "category": "SPORTS", "cost_price": "60", "list_price": "₹100"}
    result = transform_products(
        rows(base, {**base, "product_id": "P2", "list_price": 0}, {**base, "product_id": "P3", "cost_price": -1})
    )
    assert result.clean[["product_id", "category", "brand", "margin_pct"]].values.tolist() == [
        ["P1", "Sports", "Unbranded", 40.0]
    ]
    assert len(result.rejected) == 2


def test_every_row_is_accounted_for():
    raw = rows(order(), order(), order(order_id="WEB-2", status="lost"), order(order_id="WEB-3"), order(order_id=None))
    result = transform_orders(raw, TODAY)
    assert len(raw) == len(result.clean) + len(result.rejected) + result.duplicates_removed


def test_contact_details_are_masked_in_rejected_rows():
    raw = rows(
        {
            "customer_id": None,
            "first_name": "Asha",
            "last_name": "Rao",
            "state": "TN",
            "email": "asha@example.com",
            "phone": "98765",
        }
    )
    payload = transform_customers(raw).rejected["payload"][0]
    assert payload["email"] == "a***@example.com" and payload["phone"] == "***765" and payload["last_name"] == "R."


# --------------------------------------------------------------------------- calculated columns and business rules


def test_order_date_columns():
    row = transform_orders(rows(order(delivered_date="2025-02-05")), TODAY).clean.iloc[0]
    assert (row["order_month"], row["order_quarter"], row["day_of_week"], row["is_weekend"]) == (
        "2025-02",
        "2025-Q1",
        5,
        True,
    )
    assert row["delivery_days"] == 4


def test_status_spellings_are_unified():
    raw = rows(
        order(status=" Canceled "),
        order(order_id="WEB-2", status="DELIVERED"),
        order(order_id="WEB-3", status="pending"),
    )
    assert transform_orders(raw, TODAY).clean["status"].tolist() == ["cancelled", "delivered", "processing"]


def test_delivery_before_the_order_is_cleared_but_the_order_is_kept():
    result = transform_orders(rows(order(delivered_date="2025-01-01")), TODAY)
    assert len(result.clean) == 1 and pd.isna(result.clean["delivered_date"][0])


def test_line_amounts():
    row = transform_order_items(rows(item()), PRICES).clean.iloc[0]
    assert (row["order_item_id"], row["gross_amount"], row["discount_amount"], row["line_total"]) == (
        "WEB-1-1",
        1000,
        100,
        900,
    )


def test_outliers_are_flagged_not_removed():
    raw = rows(*[item(line_number=i, quantity=q) for i, q in enumerate([1, 1, 2, 1, 2, 3, 40], start=1)])
    result = transform_order_items(raw, PRICES)
    assert len(result.clean) == 7
    assert result.clean.loc[result.clean["is_outlier"], "quantity"].tolist() == [40]


def test_ordinary_quantities_in_a_small_batch_are_not_outliers():
    assert not flag_outliers(pd.Series([1.0, 1, 1, 2])).any()


def test_orphans_move_to_rejected():
    result = transform_order_items(rows(item(), item(order_id="WEB-9")), PRICES)
    assert reject_orphans(result, "order_id", {"WEB-1"}, "orders") == 1
    assert result.clean["order_id"].tolist() == ["WEB-1"]
    assert result.rejected["reason"].tolist() == ["order_id does not exist in orders"]
