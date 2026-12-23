from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

RunStatus = Literal["running", "success", "partial", "failed"]


class RunAccepted(BaseModel):
    run_id: str = Field(examples=["run_20261222_160109_49bc0d"])
    status: RunStatus = "running"
    status_url: str = Field(description="Poll this address to follow the run")


class PipelineRunOut(BaseModel):
    run_id: str
    status: RunStatus
    triggered_by: str
    started_at: datetime
    finished_at: datetime | None
    duration_seconds: float | None
    records_extracted: int
    duplicates_removed: int
    records_transformed: int
    records_failed: int
    records_loaded: int = Field(description="Inserted plus updated")
    records_inserted: int
    records_updated: int
    records_unchanged: int
    success_rate: float | None = Field(description="Clean records as % of extracted records, duplicates left out")
    error_message: str | None


class RunStatistics(BaseModel):
    total_runs: int
    successful: int
    partial: int
    failed: int
    average_duration_seconds: float | None
    run_success_rate: float | None


class PipelineStatus(BaseModel):
    is_running: bool
    latest_run: PipelineRunOut | None
    statistics: RunStatistics


class IngestedFileOut(BaseModel):
    file_id: int
    dataset: str
    original_name: str
    file_format: str
    size_bytes: int
    row_count: int
    sha256: str
    status: Literal["landed", "processed", "failed"]
    ingested_at: datetime
    processed_at: datetime | None
    run_id: str | None
    error_message: str | None


class LogEntry(BaseModel):
    log_id: int
    run_id: str | None
    logged_at: datetime
    level: str
    stage: str
    message: str
    records: int | None
    duration_seconds: float | None
