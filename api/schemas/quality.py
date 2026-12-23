from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

CheckStatus = Literal["passed", "warning", "failed"]


class QualityCheckOut(BaseModel):
    report_id: int
    run_id: str
    dataset: str
    stage: Literal["raw", "clean"]
    check_name: str
    status: CheckStatus
    records_checked: int
    records_failed: int
    failure_rate: float
    message: str
    details: dict[str, Any] | None
    checked_at: datetime


class QualityReportOut(BaseModel):
    run_id: str | None
    overall_status: CheckStatus | None = Field(description="The worst status among the checks")
    quality_score: float | None = Field(description="Average share of raw records that pass a check, 0 to 100")
    checks: list[QualityCheckOut]


class RejectedRecordOut(BaseModel):
    rejected_id: int
    run_id: str
    dataset: str
    source: str | None
    record_key: str | None
    reason: str
    payload: dict[str, Any] | None = Field(description="The row as received, with contact details masked")
    rejected_at: datetime
