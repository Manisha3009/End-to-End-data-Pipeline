from fastapi import APIRouter, HTTPException, status

from database.connection import database_is_reachable

router = APIRouter(tags=["Health"])


@router.get("/health", summary="Is the process alive?")
def health() -> dict[str, str]:
    """Does not touch the database, so a database outage does not make the host restart the API."""
    return {"status": "ok"}


@router.get("/health/ready", summary="Can it serve requests?")
def ready() -> dict[str, str]:
    if not database_is_reachable():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Database is not reachable")
    return {"status": "ready", "database": "ok"}
