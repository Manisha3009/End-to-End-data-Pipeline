"""Record what each pipeline run does, in the database, while it happens.

Every write here uses its own short transaction. That matters: when a load fails
and is rolled back, the log lines explaining the failure must survive.
"""

import logging
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta

import pandas as pd
from sqlalchemy import Engine, case, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from config.settings import get_settings
from database.connection import get_engine
from database.models import PipelineLog, PipelineRun, utc_now
from monitoring.logger import get_logger
from monitoring.redaction import redact_secrets
from pipeline.errors import PipelineBusyError

logger = get_logger("monitor")


@dataclass
class RunCounters:
    """extracted = duplicates + transformed + failed, and transformed = inserted + updated + unchanged."""

    records_extracted: int = 0
    duplicates_removed: int = 0
    records_transformed: int = 0
    records_failed: int = 0
    records_inserted: int = 0
    records_updated: int = 0
    records_unchanged: int = 0


class PipelineMonitor:
    """Tracks one run. Create it with `PipelineMonitor.start(...)`."""

    def __init__(self, run_id: str, engine: Engine) -> None:
        self.run_id = run_id
        self.engine = engine
        self.counters = RunCounters()
        self._clock = time.perf_counter()

    @classmethod
    def start(cls, triggered_by: str, engine: Engine | None = None) -> "PipelineMonitor":
        """Claim the single 'running' slot, or raise PipelineBusyError if it is taken."""
        engine = engine or get_engine()
        now = utc_now()
        run_id = f"run_{now:%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}"
        _close_abandoned_runs(engine)
        try:
            with engine.begin() as connection:
                connection.execute(
                    insert(PipelineRun).values(
                        run_id=run_id, status="running", triggered_by=triggered_by, started_at=now
                    )
                )
        except IntegrityError as error:
            raise PipelineBusyError("Another pipeline run is already in progress") from error
        monitor = cls(run_id, engine)
        monitor.log("start", f"Run started ({triggered_by})")
        return monitor

    def log(
        self,
        stage: str,
        message: str,
        level: str = "INFO",
        records: int | None = None,
        duration: float | None = None,
    ) -> None:
        message = redact_secrets(message)
        logger.log(logging.getLevelName(level), "[%s] %s: %s", self.run_id, stage, message)
        with self.engine.begin() as connection:
            connection.execute(
                insert(PipelineLog).values(
                    run_id=self.run_id,
                    level=level,
                    stage=stage,
                    message=message,
                    records=records,
                    duration_seconds=None if duration is None else round(duration, 2),
                )
            )

    @contextmanager
    def stage(self, name: str) -> Iterator["StageResult"]:
        """Time a stage and write one line for it, whether it succeeds or fails."""
        result = StageResult()
        started = time.perf_counter()
        try:
            yield result
        except Exception as error:
            self.log(name, f"Failed: {error}", "ERROR", duration=time.perf_counter() - started)
            raise
        self.log(name, result.message or "Done", records=result.records, duration=time.perf_counter() - started)

    def finish(self, status: str, error: str | None = None) -> None:
        duration = time.perf_counter() - self._clock
        with self.engine.begin() as connection:
            connection.execute(
                update(PipelineRun)
                .where(PipelineRun.run_id == self.run_id)
                .values(
                    status=status,
                    finished_at=utc_now(),
                    duration_seconds=round(duration, 2),
                    error_message=redact_secrets(error)[:2000] if error else None,
                    **vars(self.counters),
                )
            )
        level = {"success": "INFO", "partial": "WARNING"}.get(status, "ERROR")
        self.log("finish", f"Run finished with status '{status}'", level, duration=duration)


@dataclass
class StageResult:
    records: int | None = None
    message: str = ""


def _close_abandoned_runs(engine: Engine) -> None:
    """A run whose process was killed stays 'running' forever and would block every later run."""
    minutes = get_settings().stale_run_minutes
    with engine.begin() as connection:
        connection.execute(
            update(PipelineRun)
            .where(PipelineRun.status == "running", PipelineRun.started_at < utc_now() - timedelta(minutes=minutes))
            .values(
                status="failed",
                finished_at=utc_now(),
                error_message=f"Abandoned: still 'running' after {minutes} minutes, so the process probably died",
            )
        )


# --------------------------------------------------------------------------- read side


def _frame(engine: Engine, statement) -> pd.DataFrame:
    with engine.connect() as connection:
        return pd.DataFrame(connection.execute(statement).mappings().all(), columns=statement.selected_columns.keys())


def list_runs(
    limit: int = 50,
    offset: int = 0,
    status: str | None = None,
    run_id: str | None = None,
    engine: Engine | None = None,
) -> pd.DataFrame:
    """Newest first, with the success rate worked out from the counters."""
    loaded = (PipelineRun.records_inserted + PipelineRun.records_updated).label("records_loaded")
    statement = select(PipelineRun.__table__, loaded).order_by(PipelineRun.started_at.desc())
    if status:
        statement = statement.where(PipelineRun.status == status)
    if run_id:
        statement = statement.where(PipelineRun.run_id == run_id)
    frame = _frame(engine or get_engine(), statement.limit(limit).offset(offset))
    usable = (frame["records_extracted"] - frame["duplicates_removed"]).astype(float)
    frame["success_rate"] = (100 * frame["records_transformed"].astype(float) / usable.where(usable > 0)).round(2)
    return frame


def get_run(run_id: str, engine: Engine | None = None) -> dict | None:
    match = list_runs(limit=1, run_id=run_id, engine=engine)
    return None if match.empty else match.astype(object).where(match.notna(), None).iloc[0].to_dict()


def run_statistics(engine: Engine | None = None) -> dict:
    """Headline numbers across the whole execution history."""
    engine = engine or get_engine()
    with engine.connect() as connection:
        row = (
            connection.execute(
                select(
                    func.count().label("total_runs"),
                    func.coalesce(func.sum(case((PipelineRun.status == "success", 1), else_=0)), 0).label("successful"),
                    func.coalesce(func.sum(case((PipelineRun.status == "partial", 1), else_=0)), 0).label("partial"),
                    func.coalesce(func.sum(case((PipelineRun.status == "failed", 1), else_=0)), 0).label("failed"),
                    func.avg(PipelineRun.duration_seconds).label("average_duration_seconds"),
                )
            )
            .mappings()
            .one()
        )
    stats = {
        key: (float(value) if key.startswith("average") and value is not None else value) for key, value in row.items()
    }
    finished = stats["successful"] + stats["partial"] + stats["failed"]
    stats["run_success_rate"] = round(100 * stats["successful"] / finished, 1) if finished else None
    return stats


def list_logs(
    run_id: str | None = None,
    level: str | None = None,
    stage: str | None = None,
    search: str | None = None,
    limit: int = 200,
    offset: int = 0,
    engine: Engine | None = None,
) -> pd.DataFrame:
    statement = select(PipelineLog.__table__).order_by(PipelineLog.log_id.desc())
    if run_id:
        statement = statement.where(PipelineLog.run_id == run_id)
    if level:
        statement = statement.where(PipelineLog.level == level)
    if stage:
        statement = statement.where(PipelineLog.stage == stage)
    if search:
        statement = statement.where(PipelineLog.message.icontains(search, autoescape=True))
    return _frame(engine or get_engine(), statement.limit(limit).offset(offset))
