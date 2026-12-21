"""Application settings, read from environment variables.

Nothing secret has a usable default in production: ``TDB_SECRET_KEY`` is required
when ``TDB_ENV=production``. In development/test an ephemeral key is generated
(tokens stop working on restart), and a warning is logged.
"""

from __future__ import annotations

import logging
import os
import secrets
from dataclasses import dataclass, field, replace
from pathlib import Path

log = logging.getLogger("tdb.config")


def _int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


@dataclass(frozen=True)
class Settings:
    env: str = "development"  # development | test | production
    database_url: str = ""
    readonly_database_url: str | None = None
    data_dir: Path = Path("./data")
    secret_key: str = ""
    token_ttl_minutes: int = 60
    max_upload_bytes: int = 25 * 1024 * 1024
    max_unzipped_bytes: int = 200 * 1024 * 1024  # xlsx zip-bomb guard
    max_rows: int = 500_000
    max_columns: int = 200
    jobs_mode: str = "thread"  # inline | thread | celery
    celery_broker_url: str | None = None
    query_row_limit: int = 1000
    query_timeout_seconds: float = 5.0
    outlier_iqr_k: float = 3.0
    outlier_min_values: int = 20
    default_dayfirst: bool = False
    max_missing_fill_ratio: float = 0.3
    cors_origins: tuple[str, ...] = ("http://localhost:5173",)
    log_level: str = "INFO"
    allow_registration: bool = True
    auth_rate_limit: int = 20  # login/register attempts per minute per client
    extra: dict = field(default_factory=dict)

    # -- derived ---------------------------------------------------------
    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def analysis_schema(self) -> str | None:
        """Postgres schema that holds the tables the analyst may read."""
        return None if self.is_sqlite else "analysis"

    @property
    def analysis_sqlite_path(self) -> Path:
        return self.data_dir / "analysis.db"

    @classmethod
    def from_env(cls) -> Settings:
        env = os.environ.get("TDB_ENV", "development")
        data_dir = Path(os.environ.get("TDB_DATA_DIR", "./data"))
        secret = os.environ.get("TDB_SECRET_KEY", "")
        if not secret:
            if env == "production":
                raise RuntimeError("TDB_SECRET_KEY must be set when TDB_ENV=production")
            secret = secrets.token_urlsafe(48)
            log.warning("TDB_SECRET_KEY not set; using an ephemeral key (tokens reset on restart)")
        db_url = os.environ.get("TDB_DATABASE_URL") or f"sqlite:///{data_dir / 'app.db'}"
        origins = tuple(
            o.strip() for o in os.environ.get("TDB_CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()
        )
        return cls(
            env=env,
            database_url=db_url,
            readonly_database_url=os.environ.get("TDB_READONLY_DATABASE_URL") or None,
            data_dir=data_dir,
            secret_key=secret,
            token_ttl_minutes=_int("TDB_TOKEN_TTL_MINUTES", 60),
            max_upload_bytes=_int("TDB_MAX_UPLOAD_MB", 25) * 1024 * 1024,
            max_rows=_int("TDB_MAX_ROWS", 500_000),
            max_columns=_int("TDB_MAX_COLUMNS", 200),
            jobs_mode=os.environ.get("TDB_JOBS_MODE", "thread"),
            celery_broker_url=os.environ.get("TDB_CELERY_BROKER_URL") or None,
            cors_origins=origins,
            log_level=os.environ.get("TDB_LOG_LEVEL", "INFO"),
            allow_registration=os.environ.get("TDB_ALLOW_REGISTRATION", "true").lower() in {"1", "true", "yes"},
            auth_rate_limit=_int("TDB_AUTH_RATE_LIMIT", 20),
        )

    def with_overrides(self, **kw) -> Settings:
        return replace(self, **kw)
