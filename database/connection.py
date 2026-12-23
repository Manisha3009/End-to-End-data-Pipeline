"""Database engine and connection helpers."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import Connection, Engine, create_engine, event, text
from sqlalchemy.exc import SQLAlchemyError

from config.settings import get_settings


def build_engine(url: str) -> Engine:
    """Create an engine with settings suited to the database behind `url`."""
    if url.startswith("sqlite"):
        engine = create_engine(url, connect_args={"timeout": 30, "check_same_thread": False})
        event.listen(engine, "connect", _configure_sqlite)
        return engine
    return create_engine(
        url,
        pool_size=5,
        max_overflow=5,
        pool_pre_ping=True,  # replaces connections the server has silently closed
        pool_recycle=1800,
        hide_parameters=True,  # keeps customer data out of error messages and logs
        connect_args={"connect_timeout": 10},
    )


def _configure_sqlite(connection: sqlite3.Connection, _record: object) -> None:
    """SQLite ignores foreign keys unless asked; WAL lets readers work during a write."""
    cursor = connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.close()


@lru_cache
def get_engine() -> Engine:
    """Engine for the analytics warehouse (one connection pool per process)."""
    return build_engine(get_settings().database_url.get_secret_value())


@lru_cache
def get_source_engine() -> Engine:
    """Engine for the operational point-of-sale database the pipeline reads from."""
    return build_engine(get_settings().effective_source_url)


@contextmanager
def transaction(engine: Engine | None = None) -> Iterator[Connection]:
    """All-or-nothing block: commits on success, rolls back on any exception."""
    with (engine or get_engine()).begin() as connection:
        yield connection


def database_is_reachable(engine: Engine | None = None) -> bool:
    try:
        with (engine or get_engine()).connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except Exception:  # noqa: BLE001 - health check: any failure means "not reachable"
        return False


def require_database(engine: Engine | None = None) -> None:
    """For command-line scripts: stop with advice instead of a long traceback."""
    engine = engine or get_engine()
    try:
        with engine.connect():
            pass
    except SQLAlchemyError as error:
        reason = str(getattr(error, "orig", None) or error).strip().splitlines()[0]
        raise SystemExit(
            f"Cannot connect to {engine.url.render_as_string(hide_password=True)}\n{reason}\n"
            "Check that PostgreSQL is running and that DATABASE_URL in .env is correct. "
            "Leave DATABASE_URL empty to use a local SQLite file instead."
        ) from None
