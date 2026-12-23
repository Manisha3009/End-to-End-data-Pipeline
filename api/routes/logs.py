from typing import Annotated, Literal

from fastapi import APIRouter, Query

from api.dependencies import Limit, Offset, to_rows
from api.schemas.pipeline import LogEntry
from monitoring.pipeline_monitor import list_logs

router = APIRouter(prefix="/api/v1", tags=["Logs"])


@router.get("/logs", summary="Execution log, newest first")
def read_logs(
    run_id: Annotated[str | None, Query(max_length=40)] = None,
    level: Literal["INFO", "WARNING", "ERROR"] | None = None,
    stage: Annotated[str | None, Query(max_length=30)] = None,
    search: Annotated[str | None, Query(max_length=100)] = None,
    limit: Limit = 100,
    offset: Offset = 0,
) -> list[LogEntry]:
    return to_rows(list_logs(run_id, level, stage, search, limit, offset))
