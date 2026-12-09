from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    pass


def create_sqlite_engine(db_path: Path) -> Engine:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False, "timeout": 15.0},
        pool_pre_ping=True,
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_conn, _connection_record) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA synchronous=NORMAL;")
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.execute("PRAGMA busy_timeout=10000;")
        cursor.execute("PRAGMA temp_store=MEMORY;")
        cursor.close()

    return engine


class DatabaseManager:
    """Thread-safe SQLite session manager for FastAPI routes and background worker."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.engine = create_sqlite_engine(db_path)
        self.SessionLocal = sessionmaker(
            bind=self.engine,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
        )

    def init_db(self) -> None:
        # Import models so Base.metadata registers all tables
        from clipflow.db import models  # noqa: F401
        Base.metadata.create_all(bind=self.engine)
        # Existing workstations predate scheduled Reels' hosted asset URL.
        with self.session(immediate=True) as session:
            columns = session.execute(text("PRAGMA table_info(distribution_jobs)")).all()
            if "public_video_url" not in {row.name for row in columns}:
                session.execute(text("ALTER TABLE distribution_jobs ADD COLUMN public_video_url TEXT"))

    @contextmanager
    def session(self, *, immediate: bool = False) -> Iterator[Session]:
        db = self.SessionLocal()
        try:
            if immediate:
                db.execute(text("BEGIN IMMEDIATE"))
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def dispose(self) -> None:
        self.engine.dispose()
