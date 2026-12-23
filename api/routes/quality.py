from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status

from api.dependencies import Limit, to_rows
from api.schemas.quality import CheckStatus, QualityReportOut, RejectedRecordOut
from api.security import ApiKeyRequired
from pipeline.load import list_rejected
from validation.quality_checks import latest_run_with_reports, list_reports, quality_score

router = APIRouter(prefix="/api/v1/quality", tags=["Data quality"])


@router.get("/reports", summary="Data quality report for one run")
def read_report(
    run_id: Annotated[str | None, Query(max_length=40, description="Default: newest run with checks")] = None,
    dataset: Annotated[str | None, Query(max_length=40)] = None,
    check_status: Annotated[CheckStatus | None, Query(alias="status")] = None,
) -> QualityReportOut:
    chosen = run_id or latest_run_with_reports()
    if chosen is None:
        return QualityReportOut(run_id=None, overall_status=None, quality_score=None, checks=[])
    everything = list_reports(chosen)
    if everything.empty:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No quality report for run '{chosen}'")
    found = set(everything["status"])
    checks = everything
    if dataset:
        checks = checks[checks["dataset"] == dataset]
    if check_status:
        checks = checks[checks["status"] == check_status]
    return QualityReportOut(
        run_id=chosen,
        overall_status=next(s for s in ("failed", "warning", "passed") if s in found),
        quality_score=quality_score(everything),
        checks=to_rows(checks),
    )


@router.get("/rejected", dependencies=[ApiKeyRequired], summary="Quarantined records and the reason for each")
def read_rejected(
    run_id: Annotated[str | None, Query(max_length=40)] = None,
    dataset: Annotated[str | None, Query(max_length=40)] = None,
    limit: Limit = 100,
) -> list[RejectedRecordOut]:
    return to_rows(list_rejected(run_id, dataset, limit))
