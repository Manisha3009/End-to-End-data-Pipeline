"""FastAPI application.

    uvicorn api.main:app --reload

Interactive documentation: http://localhost:8000/docs
"""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy.exc import SQLAlchemyError

from api.routes import analytics, health, logs, partner_demo, pipeline, quality
from config.settings import get_settings
from database.init_db import init_database
from monitoring.logger import get_logger

logger = get_logger("api")


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Create missing tables on start. If the database is down, start anyway and report it on /health/ready."""
    try:
        init_database()
    except SQLAlchemyError as error:
        logger.error("Database is not ready at startup: %s", type(error).__name__)
    if get_settings().app_env == "production" and get_settings().api_key is None:
        logger.warning("API_KEY is not set. Protected endpoints will answer 503.")
    yield


app = FastAPI(
    title="End-to-End Data Pipeline API",
    version="1.0.0",
    description="Trigger the pipeline and read its status, analytics, data quality reports and logs. "
    "Endpoints with a lock need the `X-API-Key` header.",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origin_list,
    allow_methods=["GET", "POST"],
    allow_headers=["X-API-Key", "Content-Type"],
)


@app.middleware("http")
async def add_request_id(request: Request, call_next):
    """Give each request an ID that appears in both the response and the log."""
    request.state.request_id = uuid.uuid4().hex[:12]
    response = await call_next(request)
    response.headers["X-Request-ID"] = request.state.request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.exception_handler(SQLAlchemyError)
async def database_error(request: Request, error: SQLAlchemyError) -> JSONResponse:
    """Log the detail, tell the caller only what they can act on. Database messages can reveal structure."""
    request_id = getattr(request.state, "request_id", "-")
    logger.error("Database error on %s [%s]: %s", request.url.path, request_id, error)
    return JSONResponse(
        {"detail": "Database unavailable, try again shortly", "request_id": request_id}, status_code=503
    )


@app.exception_handler(Exception)
async def unexpected_error(request: Request, error: Exception) -> JSONResponse:
    request_id = getattr(request.state, "request_id", "-")
    logger.error("Unexpected error on %s [%s]", request.url.path, request_id, exc_info=error)
    return JSONResponse({"detail": "Internal server error", "request_id": request_id}, status_code=500)


@app.get("/", include_in_schema=False)
def root() -> RedirectResponse:
    return RedirectResponse("/docs")


for module in (health, pipeline, analytics, quality, logs):
    app.include_router(module.router)
if get_settings().enable_partner_demo:
    app.include_router(partner_demo.router)
