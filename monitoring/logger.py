"""Application logging: console plus a rotating file, with secrets removed."""

import logging
from functools import lru_cache
from logging.handlers import RotatingFileHandler

from config.settings import get_settings
from monitoring.redaction import redact_secrets

ROOT_NAME = "data_pipeline"


class RedactingFormatter(logging.Formatter):
    """Clean the final text, so messages, arguments and tracebacks are all covered."""

    def format(self, record: logging.LogRecord) -> str:
        return redact_secrets(super().format(record))


@lru_cache
def _configure() -> logging.Logger:
    settings = get_settings()
    logger = logging.getLogger(ROOT_NAME)
    logger.setLevel(settings.log_level)
    logger.propagate = False
    formatter = RedactingFormatter("%(asctime)s | %(levelname)-7s | %(name)s | %(message)s")

    console = logging.StreamHandler()
    console.setFormatter(formatter)
    logger.addHandler(console)
    try:
        settings.log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            settings.log_dir / "pipeline.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"
        )
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    except OSError as error:  # read-only filesystem: the console is enough
        logger.warning("File logging is off: %s", error)
    return logger


def get_logger(name: str) -> logging.Logger:
    _configure()
    return logging.getLogger(f"{ROOT_NAME}.{name}")
