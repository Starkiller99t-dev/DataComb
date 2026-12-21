"""Database wiring.

Three handles, deliberately separated:

* ``engine``          – app database (users, datasets, changes, raw tables). Read/write.
* ``analysis_engine`` – where *cleaned* tables are materialised. Read/write, used only by the app.
* ``ro_engine``       – what the analyst executes on. Read-only, and it can only see the
                        analysis tables (separate SQLite file, or a separate Postgres schema
                        granted to a SELECT-only role; see infrastructure/init_readonly.sql).
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from backend.config import Settings
from backend.models.orm import Base


@dataclass
class AppContext:
    settings: Settings
    engine: Engine
    analysis_engine: Engine
    ro_engine: Engine
    session_factory: sessionmaker[Session]

    def session(self) -> Session:
        return self.session_factory()


def _sqlite_engine(url: str, *, read_only: bool = False) -> Engine:
    engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 30}, future=True)

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn, _):  # pragma: no cover - trivial
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        if read_only:
            cur.execute("PRAGMA query_only=ON")
        cur.close()

    return engine


def build_context(settings: Settings) -> AppContext:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)

    if settings.is_sqlite:
        engine = _sqlite_engine(settings.database_url)
        analysis_path = settings.analysis_sqlite_path.resolve()
        analysis_engine = _sqlite_engine(f"sqlite:///{analysis_path}")
        # Touch the file so a mode=ro connection can open it.
        with analysis_engine.begin() as conn:
            conn.execute(text("SELECT 1"))
        ro_engine = _sqlite_engine(f"sqlite:///file:{analysis_path}?mode=ro&uri=true", read_only=True)
    else:
        engine = create_engine(settings.database_url, pool_pre_ping=True, future=True)
        analysis_engine = engine
        ro_url = settings.readonly_database_url
        if not ro_url:
            raise RuntimeError("TDB_READONLY_DATABASE_URL is required with PostgreSQL (see SECURITY.md)")
        ro_engine = create_engine(
            ro_url,
            pool_pre_ping=True,
            pool_size=2,  # per process; the role allows 20 connections (init_readonly.sql)
            max_overflow=2,
            future=True,
            connect_args={"options": "-c default_transaction_read_only=on"},
        )
        with engine.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{settings.analysis_schema}"'))

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    return AppContext(settings, engine, analysis_engine, ro_engine, factory)
