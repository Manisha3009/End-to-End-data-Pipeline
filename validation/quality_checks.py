"""Data quality checks, run at two points.

raw    describes the data as it arrived. Problems here are expected; the report
       shows how good each source is, so its owner can be told what to fix.
clean  the gate before loading. Nothing may fail here. If something does, the
       run stops and the warehouse stays as it was.
"""

from dataclasses import asdict, dataclass, field

import pandas as pd
from pandera.errors import SchemaErrors
from sqlalchemy import Engine, insert, select

from config.settings import get_settings
from database.connection import get_engine
from database.models import DataQualityReport
from pipeline.contracts import CONTRACTS, SOURCE_COLUMN, missing_required_columns
from pipeline.transform import clean_text, flag_outliers, parse_dates, parse_numbers
from validation.schemas import CLEAN_SCHEMAS

SAMPLE_SIZE = 5

# Amounts that can never be negative in a sale.
NEGATIVE_RULES = {"order_items": ("quantity", "unit_price"), "products": ("cost_price", "list_price")}
FOREIGN_KEYS = {
    "orders": (("customer_id", "customers"),),
    "order_items": (("order_id", "orders"), ("product_id", "products")),
}


@dataclass
class CheckResult:
    dataset: str
    stage: str
    check_name: str
    status: str  # 'passed', 'warning' or 'failed'
    records_checked: int
    records_failed: int
    failure_rate: float
    message: str
    details: dict = field(default_factory=dict)


def _grade(records_failed: int, records_checked: int) -> tuple[str, float]:
    """Some bad rows are a warning; more than the threshold (10 % by default) is a failure."""
    rate = records_failed / records_checked if records_checked else 0.0
    if records_failed == 0:
        return "passed", 0.0
    return ("failed" if rate > get_settings().dq_fail_threshold else "warning"), round(rate, 4)


def _result(
    dataset: str, check: str, bad: pd.Series, keys: pd.Series, found: str, clear: str, details=None
) -> CheckResult:
    count = int(bad.sum())
    status, rate = _grade(count, len(bad))
    details = dict(details or {})
    if count:  # record IDs only, never names or contact details
        details["sample_keys"] = keys[bad].head(SAMPLE_SIZE).tolist()
    message = f"{count:,} of {len(bad):,} records {found}" if count else clear
    return CheckResult(dataset, "raw", check, status, len(bad), count, rate, message, details)


def check_raw(frame: pd.DataFrame, dataset: str) -> list[CheckResult]:
    """Profile one dataset as received. Expects standardised column names."""
    contract = CONTRACTS[dataset]
    missing = missing_required_columns(frame, dataset)
    schema = CheckResult(
        dataset, "raw", "schema_validation", "failed" if missing else "passed", len(frame), len(frame) if missing else 0,
        1.0 if missing else 0.0,
        f"Missing required columns: {', '.join(missing)}" if missing else f"All {len(contract.required)} required columns are present",
        {"missing_columns": missing} if missing else {},
    )  # fmt: skip
    if missing:
        return [schema]  # the other checks would only repeat the same problem

    data = clean_text(frame.reindex(columns=[*contract.columns, SOURCE_COLUMN]).reset_index(drop=True))
    keys = data[list(contract.key)].astype("string").fillna("(missing)").agg("-".join, axis=1)

    nulls = data[list(contract.required)].isna()
    null_counts = {column: int(n) for column, n in nulls.sum().items() if n}
    values = [column for column in data.columns if column != SOURCE_COLUMN]
    has_key = data[list(contract.key)].notna().all(axis=1)
    duplicated = (data.duplicated(subset=list(contract.key)) & has_key) | data.duplicated(subset=values)
    results = [
        schema,
        _result(dataset, "null_values", nulls.any(axis=1), keys, "have an empty required field", "No empty required fields",
                {"nulls_by_column": null_counts} if null_counts else None),
        _result(dataset, "duplicate_records", duplicated, keys, "repeat an earlier record", "No duplicates"),
    ]  # fmt: skip

    if contract.numbers:
        numbers = {column: parse_numbers(data[column]) for column in contract.numbers}
        wrong = pd.DataFrame({column: data[column].notna() & numbers[column].isna() for column in contract.numbers})
        results.append(
            _result(dataset, "data_types", wrong.any(axis=1), keys, "have text where a number is expected", "All numbers are readable",
                    _by_column(wrong))
        )  # fmt: skip
        negative = pd.DataFrame({column: numbers[column] < 0 for column in NEGATIVE_RULES.get(dataset, ())})
        if not negative.empty:
            results.append(
                _result(dataset, "negative_amounts", negative.any(axis=1), keys, "have a negative amount", "No negative amounts",
                        _by_column(negative))
            )  # fmt: skip
    if dataset == "order_items":
        results.append(_outlier_check(numbers["quantity"], keys))
    if contract.dates:
        wrong = pd.DataFrame(
            {column: data[column].notna() & parse_dates(data[column]).isna() for column in contract.dates}
        )
        results.append(
            _result(dataset, "invalid_dates", wrong.any(axis=1), keys, "have an impossible or unreadable date", "All dates are valid",
                    _by_column(wrong))
        )  # fmt: skip
    return results


def _by_column(flags: pd.DataFrame) -> dict:
    counts = {column: int(n) for column, n in flags.sum().items() if n}
    return {"by_column": counts} if counts else {}


def _outlier_check(quantity: pd.Series, keys: pd.Series) -> CheckResult:
    result = _result(
        "order_items",
        "outliers",
        flag_outliers(quantity),
        keys,
        "have an unusually large quantity",
        "No unusual quantities",
    )
    if result.status == "failed":  # an unusual value may be real, so it never counts as a failure
        result.status = "warning"
    return result


def check_references(frame: pd.DataFrame, dataset: str, known_keys: dict[str, set[str]]) -> list[CheckResult]:
    """Every foreign key must exist in its parent, either in this batch or already in the warehouse."""
    results = []
    keys = frame[list(CONTRACTS[dataset].key)].astype("string").agg("-".join, axis=1)
    for column, parent in FOREIGN_KEYS.get(dataset, ()):
        orphan = ~frame[column].isin(known_keys[parent])
        results.append(
            _result(dataset, f"referential_integrity_{column}", orphan, keys, f"point at a missing row in {parent}",
                    f"Every {column} exists in {parent}")
        )  # fmt: skip
    return results


def check_clean(frame: pd.DataFrame, dataset: str) -> CheckResult:
    """Validate against the Pandera schema, collecting every violation instead of stopping at the first."""
    try:
        CLEAN_SCHEMAS[dataset].validate(frame, lazy=True)
    except SchemaErrors as error:
        cases = error.failure_cases
        # A rule across columns is reported once per column by Pandera. Count it once.
        whole_row = cases["schema_context"] == "DataFrameSchema"
        rule = cases["check"].where(whole_row, cases["column"].astype(str) + ": " + cases["check"].astype(str))
        violations = {str(name): int(count) for name, count in cases["index"].groupby(rule).nunique().items()}
        failed = int(cases["index"].nunique()) or len(frame)
        return CheckResult(
            dataset, "clean", "schema_gate", "failed", len(frame), failed, round(failed / max(len(frame), 1), 4),
            f"{len(violations)} schema rules violated", {"violations": violations},
        )  # fmt: skip
    return CheckResult(
        dataset, "clean", "schema_gate", "passed", len(frame), 0, 0.0, "All records match the target schema"
    )


# --------------------------------------------------------------------------- report storage


def save_results(run_id: str, results: list[CheckResult], engine: Engine | None = None) -> None:
    if results:
        with (engine or get_engine()).begin() as connection:
            connection.execute(insert(DataQualityReport), [{"run_id": run_id, **asdict(result)} for result in results])


def list_reports(
    run_id: str | None = None,
    dataset: str | None = None,
    status: str | None = None,
    limit: int = 500,
    engine: Engine | None = None,
) -> pd.DataFrame:
    table = DataQualityReport.__table__
    statement = select(table).order_by(table.c.report_id.desc()).limit(limit)
    filters: dict[str, str | None] = {"run_id": run_id, "dataset": dataset, "status": status}
    for column, value in filters.items():
        if value:
            statement = statement.where(table.c[column] == value)
    with (engine or get_engine()).connect() as connection:
        rows = connection.execute(statement).mappings().all()
    return pd.DataFrame(rows, columns=[c.name for c in table.columns])


def latest_run_with_reports(engine: Engine | None = None) -> str | None:
    """Runs that found nothing new produce no reports, so the newest run is not always the right one."""
    table = DataQualityReport.__table__
    with (engine or get_engine()).connect() as connection:
        return connection.execute(select(table.c.run_id).order_by(table.c.report_id.desc()).limit(1)).scalar()


def quality_score(reports: pd.DataFrame) -> float | None:
    """Share of raw records that passed, averaged over the checks. 100 means nothing was wrong."""
    raw = reports[(reports["stage"] == "raw") & (reports["records_checked"] > 0)]
    if raw.empty:
        return None
    return round(100 * (1 - raw["failure_rate"].astype(float).mean()), 1)
