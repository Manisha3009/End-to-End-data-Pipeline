"""Application settings.

Every value that changes between machines (database URL, keys, limits) is read
from environment variables or a local `.env` file. Nothing secret is written in
the code, and secrets are held as `SecretStr` so printing the settings object
shows `**********` instead of the real value.
"""

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
SAMPLE_DIR = DATA_DIR / "sample"


def normalise_database_url(url: str) -> str:
    """Make hosting-provider URLs usable by SQLAlchemy + psycopg 3.

    Render and Heroku hand out `postgres://` or `postgresql://` URLs. SQLAlchemy
    needs the driver named explicitly, otherwise it looks for psycopg2.
    """
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,  # `API_KEY=` in .env means "not set", not "empty key"
        extra="ignore",
    )

    # --- Application -----------------------------------------------------
    app_env: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    currency_symbol: str = "₹"
    display_timezone: str = "Asia/Kolkata"  # storage is always UTC; this only affects the dashboard

    # --- Database --------------------------------------------------------
    # PostgreSQL is the target database. SQLite is only a zero-install fallback
    # for a first local look; production refuses to start on it.
    database_url: SecretStr = SecretStr(f"sqlite:///{(DATA_DIR / 'local.db').as_posix()}")
    # Operational store (point-of-sale) database that the pipeline extracts from.
    # Defaults to the warehouse database so the demo needs only one server.
    source_database_url: SecretStr | None = None

    # --- REST API source -------------------------------------------------
    rest_api_url: str | None = None
    rest_api_token: SecretStr | None = None
    rest_api_page_size: int = Field(default=200, ge=1, le=1000)
    rest_api_timeout_seconds: float = Field(default=20, gt=0)
    rest_api_max_retries: int = Field(default=3, ge=1, le=10)

    # --- Security --------------------------------------------------------
    api_key: SecretStr | None = None
    dashboard_admin_password: SecretStr | None = None
    cors_origins: str = "http://localhost:3000,http://localhost:8501"
    enable_partner_demo: bool = True

    # --- Pipeline behaviour ---------------------------------------------
    max_upload_mb: int = Field(default=20, ge=1, le=200)
    batch_size: int = Field(default=5000, ge=100)
    max_reject_rate: float = Field(default=0.30, gt=0, le=1)
    dq_fail_threshold: float = Field(default=0.10, ge=0, le=1)
    stale_run_minutes: int = Field(default=30, ge=1)

    # --- Storage ---------------------------------------------------------
    raw_dir: Path = DATA_DIR / "raw"
    processed_dir: Path = DATA_DIR / "processed"
    log_dir: Path = BASE_DIR / "logs"

    @field_validator("database_url", "source_database_url", mode="after")
    @classmethod
    def _normalise_url(cls, value: SecretStr | None) -> SecretStr | None:
        return SecretStr(normalise_database_url(value.get_secret_value())) if value else value

    @model_validator(mode="after")
    def _vercel_writes_to_tmp(self) -> "Settings":
        """A Vercel function may only write under /tmp. Explicit settings still win."""
        if self.on_vercel:
            for field, folder in (("raw_dir", "raw"), ("processed_dir", "processed"), ("log_dir", "logs")):
                if field not in self.model_fields_set:
                    setattr(self, field, Path("/tmp/pipeline") / folder)
        return self

    @property
    def on_vercel(self) -> bool:
        return bool(os.environ.get("VERCEL"))

    @model_validator(mode="after")
    def _production_needs_postgres(self) -> "Settings":
        if self.app_env == "production" and self.is_sqlite:
            raise ValueError("APP_ENV=production requires DATABASE_URL to point at PostgreSQL")
        return self

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.get_secret_value().startswith("sqlite")

    @property
    def effective_source_url(self) -> str:
        return (self.source_database_url or self.database_url).get_secret_value()

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip().rstrip("/") for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    """Read the environment once per process."""
    return Settings()
