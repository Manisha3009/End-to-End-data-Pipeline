"""Land incoming files in data/raw/ and register them.

Landing is separate from processing. The raw file is stored untouched, so a run
can always be repeated from the original data, and the register remembers its
SHA-256 fingerprint so the same content cannot be ingested twice by accident.
"""

import hashlib
from pathlib import Path

import pandas as pd
from sqlalchemy import Engine, insert, select, update
from sqlalchemy.exc import IntegrityError

from config.settings import get_settings
from database.connection import get_engine
from database.models import IngestedFile, utc_now
from monitoring.logger import get_logger
from pipeline.errors import DuplicateFileError, IngestionError
from pipeline.file_validation import safe_filename, validate_file

logger = get_logger("ingest")


def ingest_bytes(dataset: str, filename: str, content: bytes, engine: Engine | None = None) -> dict:
    """Validate, store and register one file. Returns its register entry."""
    engine = engine or get_engine()
    try:
        file_format, frame = validate_file(filename, content, dataset)
    except IngestionError as error:
        logger.warning("Refused '%s' for %s: %s", safe_filename(filename), dataset, error)
        raise

    checksum = hashlib.sha256(content).hexdigest()
    previous = _find_by_checksum(engine, dataset, checksum)
    if previous and previous["status"] != "failed":
        logger.warning("Skipped '%s': same content as file %s", safe_filename(filename), previous["file_id"])
        raise DuplicateFileError(
            f"This content was already ingested as '{previous['original_name']}' "
            f"on {previous['ingested_at']:%d %b %Y %H:%M} UTC"
        )

    now = utc_now()
    name = safe_filename(filename)
    folder = get_settings().raw_dir / dataset
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{now:%Y%m%dT%H%M%S}_{checksum[:8]}_{name}"
    path.write_bytes(content)

    values = {
        "dataset": dataset, "original_name": name, "stored_path": str(path), "file_format": file_format,
        "size_bytes": len(content), "row_count": len(frame), "sha256": checksum, "status": "landed",
        "ingested_at": now, "processed_at": None, "run_id": None, "error_message": None,
    }  # fmt: skip
    try:
        with engine.begin() as connection:
            if previous:  # an earlier attempt failed, so this content may be tried again
                connection.execute(
                    update(IngestedFile).where(IngestedFile.file_id == previous["file_id"]).values(**values)
                )
                file_id = previous["file_id"]
            else:
                file_id = connection.execute(insert(IngestedFile).values(**values)).inserted_primary_key[0]
    except IntegrityError as error:  # someone else ingested the same content a moment ago
        path.unlink(missing_ok=True)
        raise DuplicateFileError("This content was already ingested") from error
    logger.info("Landed '%s' for %s: %d rows, sha256 %s", name, dataset, len(frame), checksum[:12])
    return {"file_id": file_id, **values}


def ingest_path(dataset: str, path: str | Path, engine: Engine | None = None) -> dict:
    """Ingest a file that is already on disk."""
    path = Path(path)
    if not path.is_file():
        raise IngestionError(f"File not found: {path}")
    return ingest_bytes(dataset, path.name, path.read_bytes(), engine)


def _find_by_checksum(engine: Engine, dataset: str, checksum: str) -> dict | None:
    with engine.connect() as connection:
        row = connection.execute(
            select(IngestedFile.__table__).where(IngestedFile.dataset == dataset, IngestedFile.sha256 == checksum)
        ).mappings().first()  # fmt: skip
    return dict(row) if row else None


def list_files(status: str | None = None, limit: int = 100, engine: Engine | None = None) -> pd.DataFrame:
    statement = select(IngestedFile.__table__).order_by(IngestedFile.file_id.desc()).limit(limit)
    if status:
        statement = statement.where(IngestedFile.status == status)
    with (engine or get_engine()).connect() as connection:
        rows = connection.execute(statement).mappings().all()
    return pd.DataFrame(rows, columns=[c.name for c in IngestedFile.__table__.columns])
