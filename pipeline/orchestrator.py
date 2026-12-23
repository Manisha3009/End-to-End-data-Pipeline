"""Runs the whole pipeline: extract -> check -> transform -> check -> load.

    python scripts/run_pipeline.py          from the command line
    POST /api/v1/pipeline/runs              from the API
    "Run pipeline" button                   from the dashboard

All three call `run_pipeline()`, so they behave identically.
"""

import shutil
from collections.abc import Callable
from dataclasses import dataclass, field

import pandas as pd
from sqlalchemy import Engine

from config.settings import get_settings
from monitoring.logger import get_logger
from monitoring.pipeline_monitor import PipelineMonitor, RunCounters
from pipeline import extract, transform
from pipeline.contracts import CONTRACTS, SOURCE_COLUMN, missing_required_columns, standardise_columns
from pipeline.errors import PipelineError, QualityGateError
from pipeline.extract import SourceBatch
from pipeline.load import (
    LoadPlan,
    LoadStats,
    existing_keys,
    load,
    mark_files_failed,
    save_rejected,
    stored_list_prices,
)
from pipeline.transform import TransformResult, reject_orphans
from validation.quality_checks import CheckResult, check_clean, check_raw, check_references, save_results

logger = get_logger("orchestrator")

MIN_ROWS_FOR_REJECT_RATE = 20  # one bad row out of two is not a trend
KEEP_PROCESSED_RUNS = 10


@dataclass
class RunSummary:
    run_id: str
    status: str
    counters: RunCounters
    errors: list[str] = field(default_factory=list)


def run_pipeline(triggered_by: str = "manual", engine: Engine | None = None) -> RunSummary:
    """Start a run and carry it out. Raises PipelineBusyError if one is already going."""
    monitor = PipelineMonitor.start(triggered_by, engine)
    return execute(monitor)


def execute(monitor: PipelineMonitor) -> RunSummary:
    """Carry out a run that has already been registered. Never raises: the outcome is in the summary.

    The API needs this split. It registers the run first, so it can answer at
    once with a run_id (or 409 if busy), and executes it in the background.
    """
    errors: list[str] = []
    try:
        batches, errors = _extract_all(monitor)
        if any(batch.rows for batch in batches):
            errors += _process(monitor, batches)
        elif not errors:
            monitor.log("extract", "Nothing new to process")
        counters = monitor.counters
        if errors:
            status = "partial" if counters.records_transformed else "failed"
        else:
            status = "success"
    except PipelineError as error:
        status = "failed"
        errors.append(str(error))
    except Exception as error:
        logger.exception("Unexpected error in run %s", monitor.run_id)
        status = "failed"
        errors.append(f"Unexpected {type(error).__name__}. See the application log for details.")
    monitor.finish(status, "; ".join(errors) or None)
    return RunSummary(monitor.run_id, status, monitor.counters, errors)


# --------------------------------------------------------------------------- extract


def _extract_all(monitor: PipelineMonitor) -> tuple[list[SourceBatch], list[str]]:
    """Read every source. One broken source must not stop the others."""
    engine = monitor.engine
    batches: list[SourceBatch] = []
    errors: list[str] = []

    def attempt(name: str, read: Callable[[], SourceBatch | None], file_id: int | None = None) -> None:
        try:
            with monitor.stage("extract") as stage:
                batch = read()
                if batch is None:
                    stage.message = f"{name}: not configured, skipped"
                    return
                stage.records = batch.rows
                parts = ", ".join(f"{len(frame):,} {dataset}" for dataset, frame in batch.frames.items())
                stage.message = f"{name}: {parts or 'no new records'}"
                batches.append(batch)
        except PipelineError as error:
            errors.append(f"{name}: {error}")
            if file_id is not None:
                mark_files_failed([file_id], str(error), monitor.run_id, engine)

    for entry in extract.landed_files(engine):
        attempt(entry["original_name"], lambda entry=entry: extract.extract_file(entry), entry["file_id"])
    attempt(
        extract.REST_SOURCE,
        lambda: extract.extract_rest_api(since=extract.read_watermark(extract.REST_SOURCE, engine)),
    )
    attempt(
        extract.DATABASE_SOURCE,
        lambda: extract.extract_store_database(since=extract.read_watermark(extract.DATABASE_SOURCE, engine)),
    )
    return batches, errors


# --------------------------------------------------------------------------- transform + validate + load


def _process(monitor: PipelineMonitor, batches: list[SourceBatch]) -> list[str]:
    engine, counters = monitor.engine, monitor.counters
    errors: list[str] = []

    raw, bad_batches = _combine(batches)
    for batch, reason in bad_batches:
        errors.append(f"{batch.name}: {reason}")
        monitor.log("validate", f"{batch.name} skipped. {reason}", "ERROR")
        if batch.file_id is not None:
            mark_files_failed([batch.file_id], reason, monitor.run_id, engine)
    accepted = [batch for batch in batches if batch not in [bad for bad, _ in bad_batches]]
    counters.records_extracted = sum(len(frame) for frame in raw.values())

    try:
        with monitor.stage("validate_raw") as stage:
            checks = [result for dataset, frame in raw.items() for result in check_raw(frame, dataset)]
            save_results(monitor.run_id, checks, engine)
            stage.records = counters.records_extracted
            stage.message = _describe(checks)

        with monitor.stage("transform") as stage:
            results, reference_checks = transform_all(raw, engine)
            save_results(monitor.run_id, reference_checks, engine)
            counters.duplicates_removed = sum(r.duplicates_removed for r in results.values())
            counters.records_failed = sum(len(r.rejected) for r in results.values())
            counters.records_transformed = sum(len(r.clean) for r in results.values())
            save_rejected(monitor.run_id, {name: r.rejected for name, r in results.items()}, engine)
            stage.records = counters.records_transformed
            stage.message = (
                f"{counters.records_transformed:,} clean, {counters.duplicates_removed:,} duplicates removed, "
                f"{counters.records_failed:,} rejected"
            )
        for name, result in results.items():
            for note in result.notes:
                monitor.log("transform", f"{name}: {note}")

        with monitor.stage("validate_clean") as stage:
            _check_reject_rate(results)
            gate = [check_clean(result.clean, name) for name, result in results.items() if not result.clean.empty]
            save_results(monitor.run_id, gate, engine)
            for check in gate:
                if check.status == "failed":
                    raise QualityGateError(f"{check.dataset}: {check.message} {check.details}", check.dataset)
            stage.records = counters.records_transformed
            stage.message = f"Quality gate passed for {len(gate)} datasets"
    except QualityGateError as error:
        # Quarantine the files behind the bad dataset. The rest stay queued for the next run.
        guilty = [b.file_id for b in accepted if b.file_id is not None and error.dataset in b.frames]
        mark_files_failed(guilty, str(error), monitor.run_id, engine)
        counters.records_transformed = 0
        raise

    frames = {name: result.clean for name, result in results.items()}
    _save_processed_copy(monitor.run_id, frames)
    plan = LoadPlan(
        run_id=monitor.run_id,
        frames=frames,
        file_ids=[batch.file_id for batch in accepted if batch.file_id is not None],
        watermarks={batch.name: batch.watermark for batch in accepted if batch.watermark},
    )
    with monitor.stage("load") as stage:
        stats = load(plan, engine)
        _count_load(counters, stats)
        stage.records = counters.records_inserted + counters.records_updated
        stage.message = "; ".join(
            f"{name}: {s.inserted:,} new, {s.updated:,} updated, {s.unchanged:,} unchanged" for name, s in stats.items()
        )
    return errors


def _combine(batches: list[SourceBatch]) -> tuple[dict[str, pd.DataFrame], list[tuple[SourceBatch, str]]]:
    """Stack the rows for each dataset from all sources, remembering where each row came from."""
    pieces: dict[str, list[pd.DataFrame]] = {name: [] for name in CONTRACTS}
    refused = []
    for batch in batches:
        standardised = {name: standardise_columns(frame, name) for name, frame in batch.frames.items() if len(frame)}
        gaps = {name: missing_required_columns(frame, name) for name, frame in standardised.items()}
        if any(gaps.values()):
            refused.append((batch, "Missing columns: " + ", ".join(sorted({c for g in gaps.values() for c in g}))))
            continue
        for name, frame in standardised.items():
            columns = [c for c in CONTRACTS[name].columns if c in frame.columns]
            pieces[name].append(frame[columns].astype(object).assign(**{SOURCE_COLUMN: batch.name}))
    return {name: pd.concat(frames, ignore_index=True) for name, frames in pieces.items() if frames}, refused


def transform_all(raw: dict[str, pd.DataFrame], engine: Engine) -> tuple[dict[str, TransformResult], list[CheckResult]]:
    """Transform parents before children, so children can be checked against them."""
    results: dict[str, TransformResult] = {}
    checks: list[CheckResult] = []

    def known(parent: str, wanted: pd.Series) -> set[str]:
        in_batch = set(results[parent].clean[CONTRACTS[parent].key[0]]) if parent in results else set()
        return in_batch | existing_keys(engine, parent, set(wanted.dropna()) - in_batch)

    if "customers" in raw:
        results["customers"] = transform.transform_customers(raw["customers"])
    if "products" in raw:
        results["products"] = transform.transform_products(raw["products"])
    if "orders" in raw:
        orders = transform.transform_orders(raw["orders"])
        parents = {"customers": known("customers", orders.clean["customer_id"])}
        checks += check_references(orders.clean, "orders", parents)
        reject_orphans(orders, "customer_id", parents["customers"], "customers")
        results["orders"] = orders
    if "order_items" in raw:
        prices = stored_list_prices(engine)
        if "products" in results:
            fresh = results["products"].clean.set_index("product_id")["list_price"]
            prices = fresh.combine_first(prices)
        items = transform.transform_order_items(raw["order_items"], prices)
        parents = {
            "orders": known("orders", items.clean["order_id"]),
            "products": known("products", items.clean["product_id"]),
        }
        checks += check_references(items.clean, "order_items", parents)
        reject_orphans(items, "order_id", parents["orders"], "orders")
        reject_orphans(items, "product_id", parents["products"], "products")
        results["order_items"] = items
    return results, checks


def _check_reject_rate(results: dict[str, TransformResult]) -> None:
    """Circuit breaker: if a third of a file is bad, the file is wrong, not the rows."""
    limit = get_settings().max_reject_rate
    for name, result in results.items():
        usable = result.raw_rows - result.duplicates_removed
        if usable >= MIN_ROWS_FOR_REJECT_RATE and len(result.rejected) / usable > limit:
            raise QualityGateError(
                f"{name}: {len(result.rejected):,} of {usable:,} records rejected, above the {limit:.0%} limit. "
                "Nothing was loaded.",
                name,
            )


def _count_load(counters: RunCounters, stats: dict[str, LoadStats]) -> None:
    counters.records_inserted = sum(s.inserted for s in stats.values())
    counters.records_updated = sum(s.updated for s in stats.values())
    counters.records_unchanged = sum(s.unchanged for s in stats.values())


def _describe(checks: list[CheckResult]) -> str:
    tally = pd.Series([check.status for check in checks]).value_counts()
    return f"{len(checks)} checks: " + ", ".join(
        f"{tally.get(status, 0)} {status}" for status in ("passed", "warning", "failed")
    )


def _save_processed_copy(run_id: str, frames: dict[str, pd.DataFrame]) -> None:
    """Keep the clean data as CSV for inspection. Only recent runs are kept."""
    root = get_settings().processed_dir
    try:
        folder = root / run_id
        folder.mkdir(parents=True, exist_ok=True)
        for name, frame in frames.items():
            frame.drop(columns=SOURCE_COLUMN, errors="ignore").to_csv(folder / f"{name}.csv", index=False)
        for old in sorted(p for p in root.iterdir() if p.is_dir() and p.name.startswith("run_"))[:-KEEP_PROCESSED_RUNS]:
            shutil.rmtree(old, ignore_errors=True)
    except OSError as error:  # a full or read-only disk must not stop the load
        logger.warning("Could not save the processed copy: %s", error)
