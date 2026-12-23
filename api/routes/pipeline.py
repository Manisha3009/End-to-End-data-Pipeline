from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, File, Form, HTTPException, Path, Query, Request, UploadFile, status

from api.dependencies import Limit, Offset, to_rows
from api.schemas.pipeline import IngestedFileOut, PipelineRunOut, PipelineStatus, RunAccepted, RunStatus
from api.security import ApiKeyRequired
from config.settings import get_settings
from monitoring.pipeline_monitor import PipelineMonitor, get_run, list_runs, run_statistics
from pipeline.contracts import CONTRACTS
from pipeline.errors import DuplicateFileError, IngestionError, PipelineBusyError
from pipeline.ingest import ingest_bytes, list_files
from pipeline.orchestrator import execute

router = APIRouter(prefix="/api/v1", tags=["Pipeline"])


@router.post(
    "/pipeline/runs",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[ApiKeyRequired],
    summary="Start a pipeline run",
    responses={401: {"description": "Bad API key"}, 409: {"description": "A run is already in progress"}},
)
def trigger_run(request: Request, background: BackgroundTasks) -> RunAccepted:
    """Answers with a run_id. Poll `status_url` for the outcome.

    The work continues in the background, except on Vercel, where it finishes before the answer is sent.
    """
    try:
        monitor = PipelineMonitor.start("api")
    except PipelineBusyError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    if get_settings().on_vercel:
        execute(monitor)  # a serverless function is only sure to keep running while a request is open
    else:
        background.add_task(execute, monitor)
    return RunAccepted(run_id=monitor.run_id, status_url=str(request.url_for("read_run", run_id=monitor.run_id).path))


@router.get("/pipeline/runs", summary="Execution history")
def read_runs(
    limit: Limit = 20,
    offset: Offset = 0,
    run_status: Annotated[RunStatus | None, Query(alias="status")] = None,
) -> list[PipelineRunOut]:
    return to_rows(list_runs(limit, offset, run_status))


@router.get("/pipeline/runs/{run_id}", summary="One run")
def read_run(run_id: Annotated[str, Path(max_length=40, pattern=r"^[A-Za-z0-9_]+$")]) -> PipelineRunOut:
    run = get_run(run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No run with id '{run_id}'")
    return run


@router.get("/pipeline/status", summary="Latest run and overall success rate")
def read_status() -> PipelineStatus:
    latest = to_rows(list_runs(limit=1))
    return PipelineStatus(
        is_running=bool(latest) and latest[0]["status"] == "running",
        latest_run=latest[0] if latest else None,
        statistics=run_statistics(),
    )


@router.post(
    "/ingestion/files",
    status_code=status.HTTP_201_CREATED,
    dependencies=[ApiKeyRequired],
    tags=["Ingestion"],
    summary="Upload a CSV, Excel or JSON file",
    responses={409: {"description": "Same content already ingested"}, 413: {"description": "File too large"}},
)
def upload_file(
    dataset: Annotated[str, Form(description=f"One of: {', '.join(CONTRACTS)}")],
    file: Annotated[UploadFile, File(description=".csv, .xlsx or .json")],
) -> IngestedFileOut:
    """Validates and stores the file. It is processed by the next pipeline run."""
    limit = get_settings().max_upload_mb * 1024 * 1024
    content = file.file.read(limit + 1)  # never read more than needed to know it is too big
    if len(content) > limit:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, f"Limit is {get_settings().max_upload_mb} MB")
    try:
        return ingest_bytes(dataset, file.filename or "upload", content)
    except DuplicateFileError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    except IngestionError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error


@router.get("/ingestion/files", tags=["Ingestion"], summary="Files received")
def read_files(limit: Limit = 50) -> list[IngestedFileOut]:
    return to_rows(list_files(limit=limit).drop(columns="stored_path"))
