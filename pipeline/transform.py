"""TRANSFORM: turn raw rows into clean, typed, enriched rows.

Three rules shape this module:
  1. No row disappears silently. A row is kept, counted as a duplicate, or moved
     to `rejected` with the reason.
  2. Functions are pure: DataFrame in, result out, no database and no files.
     That makes them easy to test.
  3. A missing value is only filled when the business meaning is safe
     (no discount recorded = 0 %). A missing order date is never guessed.
"""

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from database.models import ORDER_STATUSES, SALES_CHANNELS
from monitoring.redaction import mask_personal_data
from pipeline.contracts import CONTRACTS, SOURCE_COLUMN

NULL_WORDS = {"", "n/a", "na", "null", "none", "nan", "nat", "-", "--", "not available"}
# Slash dates are day-first: every source system here is Indian. State such an assumption, never leave it implicit.
DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%b-%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S")
EMAIL_PATTERN = r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$"

MAX_QUANTITY = 500  # more than this in one line is a data-entry error, not a sale
BULK_QUANTITY = 10  # never call a line an outlier below this, however small the batch
PRICE_OUTLIER_RATIO = 3  # sold at over 3x list price

STATE_CODES = {
    "TN": "Tamil Nadu", "KA": "Karnataka", "MH": "Maharashtra", "DL": "Delhi", "WB": "West Bengal", "TS": "Telangana",
    "KL": "Kerala", "AP": "Andhra Pradesh", "GJ": "Gujarat", "RJ": "Rajasthan", "UP": "Uttar Pradesh", "PB": "Punjab",
    "OD": "Odisha", "BR": "Bihar", "MP": "Madhya Pradesh", "CG": "Chhattisgarh",
}  # fmt: skip
REGIONS = {
    "South": ["Tamil Nadu", "Karnataka", "Telangana", "Kerala", "Andhra Pradesh", "Puducherry"],
    "West": ["Maharashtra", "Gujarat", "Goa"],
    "North": ["Delhi", "Rajasthan", "Uttar Pradesh", "Punjab", "Haryana", "Himachal Pradesh", "Uttarakhand"],
    "East": ["West Bengal", "Odisha", "Bihar", "Jharkhand", "Assam"],
    "Central": ["Madhya Pradesh", "Chhattisgarh"],
}
STATE_TO_REGION = {state: region for region, states in REGIONS.items() for state in states}
STATUS_SYNONYMS = {"canceled": "cancelled", "complete": "delivered", "completed": "delivered", "pending": "processing"}


@dataclass
class TransformResult:
    dataset: str
    clean: pd.DataFrame
    rejected: pd.DataFrame  # source, record_key, reason, payload
    raw_rows: int
    duplicates_removed: int
    notes: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- generic cleaning


def clean_text(frame: pd.DataFrame) -> pd.DataFrame:
    """Trim whitespace and turn 'N/A', '-', '' and similar into real nulls."""
    result = frame.copy()
    for column in result.columns:
        if column == SOURCE_COLUMN or not pd.api.types.is_object_dtype(result[column]):
            continue
        text = result[column].where(result[column].isna(), result[column].astype(str).str.strip())
        result[column] = text.mask(text.astype(str).str.lower().isin(NULL_WORDS), None)
    return result


def parse_dates(values: pd.Series) -> pd.Series:
    """Try each known format in turn. Anything left over (e.g. 31/02/2026) becomes NaT."""
    if pd.api.types.is_datetime64_any_dtype(values):
        return values.dt.normalize()
    text = values.astype("string").str.strip()
    result = pd.Series(pd.NaT, index=values.index, dtype="datetime64[ns]")
    for date_format in DATE_FORMATS:
        todo = result.isna() & text.notna()
        if not todo.any():
            break
        result[todo] = pd.to_datetime(text[todo], format=date_format, errors="coerce").astype("datetime64[ns]")
    return result.dt.normalize()


def parse_numbers(values: pd.Series) -> pd.Series:
    """'₹1,299.00' -> 1299.0, 'two' -> NaN."""
    if pd.api.types.is_numeric_dtype(values):
        return values.astype(float)
    text = values.astype("string").str.replace(r"[₹$,\s]", "", regex=True)
    return pd.to_numeric(text, errors="coerce").astype(float).replace([np.inf, -np.inf], np.nan)


def parse_booleans(values: pd.Series, default: bool = True) -> pd.Series:
    """'Yes', 'y', 'true', '1' -> True. Empty or unknown words get the default."""
    words = values.astype("string").str.strip().str.lower().fillna("")
    true, false = words.isin(["yes", "y", "true", "1"]), words.isin(["no", "n", "false", "0"])
    return (true | (~true & ~false & default)).astype(bool)


def drop_duplicates(frame: pd.DataFrame, key: tuple[str, ...]) -> tuple[pd.DataFrame, int]:
    """Keep the last version of each record, since later rows are newer.

    Rows with no key are not duplicates of each other; they go on to be rejected
    for the missing key, unless the whole row is an exact copy.
    """
    values = [column for column in frame.columns if column != SOURCE_COLUMN]
    exact = frame.duplicated(subset=values, keep="last")
    same_key = frame.duplicated(subset=list(key), keep="last") & frame[list(key)].notna().all(axis=1)
    duplicate = exact | same_key
    return frame[~duplicate], int(duplicate.sum())


class _Rejections:
    """Collects reasons per row while rules run, then splits the frame in two."""

    def __init__(self, raw: pd.DataFrame) -> None:
        self.raw = raw
        self.reasons = pd.Series("", index=raw.index, dtype=object)

    @property
    def accepted(self) -> pd.Series:
        """True for rows with no reason against them so far."""
        return self.reasons == ""

    def add(self, mask: pd.Series, reason: str) -> None:
        mask = mask.fillna(False).astype(bool)
        already = self.reasons[mask]
        self.reasons[mask] = already.where(already == "", already + "; ") + reason

    def split(self, frame: pd.DataFrame, key: tuple[str, ...]) -> tuple[pd.DataFrame, pd.DataFrame]:
        bad = ~self.accepted
        return frame[~bad].copy(), rejected_rows(self.raw[bad], self.reasons[bad], key)


def rejected_rows(rows: pd.DataFrame, reasons: pd.Series | str, key: tuple[str, ...]) -> pd.DataFrame:
    """Shape rejected rows for the quarantine table, with contact details masked."""
    if rows.empty:
        return pd.DataFrame(columns=["source", "record_key", "reason", "payload"])
    values = rows.drop(columns=SOURCE_COLUMN, errors="ignore")
    payload = [
        mask_personal_data({k: (None if pd.isna(v) else str(v)) for k, v in record.items()})
        for record in values.to_dict("records")
    ]
    keys = rows[list(key)].astype("string").fillna("(missing)").agg("-".join, axis=1)
    return pd.DataFrame(
        {
            "source": rows[SOURCE_COLUMN].to_numpy() if SOURCE_COLUMN in rows else None,
            "record_key": keys.str.slice(0, 80).to_numpy(),
            "reason": reasons if isinstance(reasons, str) else reasons.to_numpy(),
            "payload": payload,
        }
    )


def _prepare(raw: pd.DataFrame, dataset: str) -> tuple[pd.DataFrame, int, _Rejections]:
    """Steps shared by every dataset: columns, text, duplicates, types, critical nulls."""
    contract = CONTRACTS[dataset]
    columns = [*contract.columns, SOURCE_COLUMN]
    frame = clean_text(raw.reindex(columns=columns).reset_index(drop=True))
    frame, duplicates = drop_duplicates(frame, contract.key)
    rejections = _Rejections(frame)
    typed = frame.copy()
    for column in contract.critical:
        rejections.add(frame[column].isna(), f"{column} is missing")
    for column in contract.dates:
        typed[column] = parse_dates(frame[column])
    for column in contract.numbers:
        typed[column] = parse_numbers(frame[column])
    for column in contract.critical:
        if column in contract.dates + contract.numbers:
            rejections.add(frame[column].notna() & typed[column].isna(), f"{column} is not a valid value")
    return typed, duplicates, rejections


def _result(dataset: str, raw: pd.DataFrame, typed, duplicates, rejections, notes) -> TransformResult:
    clean, rejected = rejections.split(typed, CONTRACTS[dataset].key)
    return TransformResult(
        dataset, clean.reset_index(drop=True), rejected, len(raw), duplicates, [n for n in notes if n]
    )


def _note(changed: pd.Series, rejections: _Rejections, text: str) -> str:
    """Describe a repair, counting only rows that were kept."""
    count = int((changed & rejections.accepted).sum())
    return f"{count:,} {text}" if count else ""


# --------------------------------------------------------------------------- datasets


def transform_customers(raw: pd.DataFrame) -> TransformResult:
    df, duplicates, rejections = _prepare(raw, "customers")
    notes = []

    for column in ("first_name", "last_name", "city"):
        notes.append(_note(df[column].isna(), rejections, f"missing {column} set to 'Unknown'"))
        df[column] = df[column].astype("string").str.title().fillna("Unknown")
    df["full_name"] = df["first_name"] + " " + df["last_name"]

    state = df["state"].astype("string")
    df["state"] = state.str.upper().map(STATE_CODES).fillna(state.str.title()).fillna("Unknown")
    df["region"] = df["state"].map(STATE_TO_REGION).fillna("Unknown")

    email = df["email"].astype("string").str.lower()
    valid = email.str.match(EMAIL_PATTERN).fillna(False).astype(bool)
    notes.append(_note(email.notna() & ~valid, rejections, "invalid email addresses cleared"))
    df["email"] = email.where(valid)
    df["phone"] = df["phone"].astype("string").str.replace(r"[^\d+]", "", regex=True)
    return _result("customers", raw, df, duplicates, rejections, notes)


def transform_products(raw: pd.DataFrame) -> TransformResult:
    df, duplicates, rejections = _prepare(raw, "products")
    rejections.add(df["list_price"] <= 0, "list_price must be above zero")
    rejections.add(df["cost_price"] < 0, "cost_price is negative")

    notes = [_note(df["brand"].isna(), rejections, "missing brands set to 'Unbranded'")]
    df["brand"] = df["brand"].fillna("Unbranded")
    df["category"] = df["category"].astype("string").str.title().fillna("Uncategorised")
    df["is_active"] = parse_booleans(df["is_active"])
    df[["cost_price", "list_price"]] = df[["cost_price", "list_price"]].round(2)
    with np.errstate(divide="ignore", invalid="ignore"):
        margin = np.where(df["list_price"] > 0, (df["list_price"] - df["cost_price"]) / df["list_price"] * 100, np.nan)
    df["margin_pct"] = np.round(margin, 2)
    return _result("products", raw, df, duplicates, rejections, notes)


def transform_orders(raw: pd.DataFrame, today: pd.Timestamp | None = None) -> TransformResult:
    today = (today or pd.Timestamp.now(tz="UTC").tz_localize(None)).normalize()
    df, duplicates, rejections = _prepare(raw, "orders")

    # One day of tolerance: it is already tomorrow in India while the server is still on UTC.
    rejections.add(df["order_date"] > today + pd.Timedelta(days=1), "order_date is in the future")

    status = df["status"].astype("string").str.lower()
    df["status"] = status.replace(STATUS_SYNONYMS)
    rejections.add(df["status"].notna() & ~df["status"].isin(ORDER_STATUSES), "status is not recognised")
    df["sales_channel"] = df["sales_channel"].astype("string").str.lower().fillna("web")
    rejections.add(~df["sales_channel"].isin(SALES_CHANNELS), "sales_channel is not recognised")

    notes = [_note(df["payment_method"].isna(), rejections, "missing payment methods set to 'unknown'")]
    df["payment_method"] = (
        df["payment_method"].astype("string").str.lower().str.replace(r"[\s-]+", "_", regex=True).fillna("unknown")
    )

    # Goods cannot leave before the order exists. The order itself is still good, so only the bad date goes.
    for column in ("shipped_date", "delivered_date"):
        impossible = df[column] < df["order_date"]
        notes.append(_note(impossible, rejections, f"{column} values earlier than order_date cleared"))
        df[column] = df[column].mask(impossible)

    dates = df["order_date"].dt
    df["order_month"] = dates.strftime("%Y-%m")
    df["order_quarter"] = (
        dates.year.astype("Int64").astype("string") + "-Q" + dates.quarter.astype("Int64").astype("string")
    )
    df["day_of_week"] = dates.dayofweek.astype("Int64")
    df["is_weekend"] = dates.dayofweek >= 5
    df["delivery_days"] = (df["delivered_date"] - df["order_date"]).dt.days.astype("Int64")
    return _result("orders", raw, df, duplicates, rejections, notes)


def transform_order_items(raw: pd.DataFrame, list_prices: pd.Series) -> TransformResult:
    """`list_prices` maps product_id to list price. It is used to fill gaps and to spot odd prices."""
    df, duplicates, rejections = _prepare(raw, "order_items")

    whole = df["quantity"].isna() | (df["quantity"] % 1 == 0)
    rejections.add(~whole, "quantity is not a whole number")
    rejections.add(df["quantity"] <= 0, "quantity must be above zero")
    rejections.add(df["quantity"] > MAX_QUANTITY, f"quantity is above the {MAX_QUANTITY} limit")
    rejections.add(df["unit_price"] < 0, "unit_price is negative")
    rejections.add(
        (df["line_number"] < 1) | (df["line_number"] % 1 != 0) & df["line_number"].notna(), "line_number is invalid"
    )
    rejections.add((df["discount_pct"] < 0) | (df["discount_pct"] >= 1), "discount_pct must be between 0 and 1")

    list_price = df["product_id"].map(list_prices).astype(float)
    df["price_imputed"] = df["unit_price"].isna() & list_price.notna()
    df["unit_price"] = df["unit_price"].fillna(list_price).round(2)
    # An unknown product also has no list price; the referential check gives the clearer reason for those.
    rejections.add(df["unit_price"].isna() & df["product_id"].isin(list_prices.index), "unit_price is missing")
    notes = [
        _note(df["price_imputed"], rejections, "missing prices filled from the product's list price"),
        _note(df["discount_pct"].isna(), rejections, "missing discounts set to 0"),
    ]
    df["discount_pct"] = df["discount_pct"].fillna(0).round(4)

    df["is_outlier"] = flag_outliers(df["quantity"].where(rejections.accepted)) | (
        df["unit_price"] > PRICE_OUTLIER_RATIO * list_price
    )
    notes.append(_note(df["is_outlier"], rejections, "unusually large lines flagged for review"))

    df["gross_amount"] = (df["quantity"] * df["unit_price"]).round(2)
    df["discount_amount"] = (df["gross_amount"] * df["discount_pct"]).round(2)
    df["line_total"] = (df["gross_amount"] - df["discount_amount"]).round(2)

    result = _result("order_items", raw, df, duplicates, rejections, notes)
    clean = result.clean
    clean["quantity"] = clean["quantity"].astype("int64")
    clean["line_number"] = clean["line_number"].astype("int64")
    clean.insert(0, "order_item_id", clean["order_id"].astype(str) + "-" + clean["line_number"].astype(str))
    return result


def flag_outliers(quantity: pd.Series) -> pd.Series:
    """Tukey's rule with a wide fence: above Q3 + 3 x IQR, and never below BULK_QUANTITY.

    The floor matters because most lines have quantity 1. In a small batch the IQR
    can be 0, and without a floor every quantity of 2 would be called an outlier.
    """
    if quantity.dropna().empty:
        return pd.Series(False, index=quantity.index)
    q1, q3 = quantity.quantile([0.25, 0.75])
    return (quantity > max(q3 + 3 * (q3 - q1), BULK_QUANTITY)).fillna(False)


# --------------------------------------------------------------------------- relationships


def reject_orphans(result: TransformResult, column: str, known: set[str], parent: str) -> int:
    """Move rows whose parent does not exist out of `clean`. The database would refuse them anyway."""
    orphan = ~result.clean[column].isin(known)
    if orphan.any():
        extra = rejected_rows(
            result.clean.loc[orphan, [*CONTRACTS[result.dataset].columns, SOURCE_COLUMN]],
            f"{column} does not exist in {parent}",
            CONTRACTS[result.dataset].key,
        )
        frames = [frame for frame in (result.rejected, extra) if not frame.empty]
        result.rejected = pd.concat(frames, ignore_index=True)
        result.clean = result.clean[~orphan].reset_index(drop=True)
    return int(orphan.sum())
