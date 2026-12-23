"""Check an incoming file before trusting it, then read it into a DataFrame.

The extension is only a claim. The size, the leading bytes and the actual
structure are checked too, because uploads come from outside.
"""

import io
import json
import re
import zipfile
from pathlib import PurePosixPath, PureWindowsPath

import pandas as pd

from config.settings import get_settings
from pipeline.contracts import CONTRACTS, missing_required_columns, standardise_columns
from pipeline.errors import IngestionError

FORMATS = {".csv": "csv", ".xlsx": "excel", ".json": "json"}
MAX_UNZIPPED_MB = 200  # an .xlsx is a zip archive; a tiny one can expand to gigabytes


def safe_filename(name: str) -> str:
    """Drop any folder part and unusual characters, so a name like '../../x.csv' cannot escape raw/."""
    base = PurePosixPath(PureWindowsPath(name).name).name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", base).lstrip(".")
    return cleaned[-120:] or "upload"


def detect_format(filename: str) -> str:
    extension = PurePosixPath(safe_filename(filename)).suffix.lower()
    if extension not in FORMATS:
        raise IngestionError(f"Unsupported file type '{extension or 'none'}'. Allowed: {', '.join(FORMATS)}")
    return FORMATS[extension]


def read_table(content: bytes, file_format: str) -> pd.DataFrame:
    """Read a file with every value as received. Type conversion belongs to the transform step."""
    if not content.strip():
        raise IngestionError("The file is empty")
    try:
        frame = {"csv": _read_csv, "excel": _read_excel, "json": _read_json}[file_format](content)
    except IngestionError:
        raise
    except Exception as error:  # parsers raise many different types for malformed input
        raise IngestionError(f"The file is not valid {file_format}: {error}") from error
    if frame.empty:
        raise IngestionError("The file has no data rows")
    return frame


def _read_csv(content: bytes) -> pd.DataFrame:
    if b"\x00" in content[:4096]:
        raise IngestionError("The file has a .csv name but contains binary data")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("cp1252")  # what Excel on Windows writes by default
    return pd.read_csv(io.StringIO(text), dtype=str, keep_default_na=False, skipinitialspace=True)


def _read_excel(content: bytes) -> pd.DataFrame:
    if not content.startswith(b"PK"):
        raise IngestionError("The file has an .xlsx name but is not an Excel workbook")
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        if sum(entry.file_size for entry in archive.infolist()) > MAX_UNZIPPED_MB * 1024 * 1024:
            raise IngestionError("The workbook expands to more data than is allowed")
    return pd.read_excel(io.BytesIO(content), dtype=object, engine="openpyxl")


def _read_json(content: bytes) -> pd.DataFrame:
    document = json.loads(content.decode("utf-8-sig"))
    if isinstance(document, dict):  # {"orders": [...]} or {"data": [...]}
        lists = [value for value in document.values() if isinstance(value, list)]
        if len(lists) != 1:
            raise IngestionError("Expected a JSON array of records, or an object holding one array")
        document = lists[0]
    if not isinstance(document, list) or not all(isinstance(row, dict) for row in document):
        raise IngestionError("Expected a JSON array of records")
    return pd.json_normalize(document, sep="_")


def validate_file(filename: str, content: bytes, dataset: str) -> tuple[str, pd.DataFrame]:
    """Run every check. Returns (format, data) or raises IngestionError with a readable reason."""
    if dataset not in CONTRACTS:
        raise IngestionError(f"Unknown dataset '{dataset}'. Allowed: {', '.join(CONTRACTS)}")
    limit = get_settings().max_upload_mb
    if len(content) > limit * 1024 * 1024:
        raise IngestionError(f"The file is larger than the {limit} MB limit")
    file_format = detect_format(filename)
    frame = read_table(content, file_format)
    missing = missing_required_columns(standardise_columns(frame, dataset), dataset)
    if missing:
        raise IngestionError(f"Not a valid '{dataset}' file. Missing columns: {', '.join(missing)}")
    return file_format, frame
