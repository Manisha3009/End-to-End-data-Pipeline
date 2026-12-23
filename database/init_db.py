"""Create the warehouse tables."""

from sqlalchemy import Engine, inspect

from database.connection import get_engine
from database.models import Base


def init_database(engine: Engine | None = None) -> list[str]:
    """Create any missing tables and return the names of all tables present. Never drops data."""
    engine = engine or get_engine()
    Base.metadata.create_all(engine)
    return sorted(set(inspect(engine).get_table_names()) & set(Base.metadata.tables))


def reset_database(engine: Engine | None = None) -> list[str]:
    """Drop and recreate every warehouse table. Destroys data: only for local use and tests."""
    engine = engine or get_engine()
    Base.metadata.drop_all(engine)
    return init_database(engine)
