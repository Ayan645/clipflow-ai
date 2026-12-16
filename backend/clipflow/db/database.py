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

    @staticmethod
    def _ensure_columns(session: Session, table: str, specs: list[tuple[str, str]]) -> None:
        existing = {row.name for row in session.execute(text(f"PRAGMA table_info({table})")).all()}
        for col_name, col_ddl in specs:
            if col_name not in existing:
                session.execute(text(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_ddl}"))

    def init_db(self) -> None:
        from clipflow.db import models  # noqa: F401
        Base.metadata.create_all(bind=self.engine)
        with self.session(immediate=True) as session:
            self._ensure_columns(
                session,
                "distribution_jobs",
                [("public_video_url", "TEXT")],
            )
            self._ensure_columns(
                session,
                "campaigns",
                [
                    ("creator_allowed_countries_json", "TEXT DEFAULT '[\"GLOBAL\"]' NOT NULL"),
                    ("creator_restricted_countries_json", "TEXT DEFAULT '[]' NOT NULL"),
                    ("audience_allowed_countries_json", "TEXT DEFAULT '[\"GLOBAL\"]' NOT NULL"),
                    ("audience_restricted_countries_json", "TEXT DEFAULT '[]' NOT NULL"),
                    ("unverified_fields_json", "TEXT DEFAULT '[]' NOT NULL"),
                    ("marketplace_name", "VARCHAR(64) DEFAULT 'manual' NOT NULL"),
                    ("advertised_cpm_usd", "FLOAT"),
                    ("fixed_pay_usd", "FLOAT DEFAULT 0.0 NOT NULL"),
                    ("social_account_requirements", "TEXT DEFAULT '' NOT NULL"),
                    ("approved_source_urls_json", "TEXT DEFAULT '[]' NOT NULL"),
                    ("payout_approval_requirements", "TEXT DEFAULT '' NOT NULL"),
                    ("approval_probability", "FLOAT DEFAULT 1.0 NOT NULL"),
                    ("production_difficulty", "VARCHAR(16) DEFAULT 'medium' NOT NULL"),
                    ("content_category", "VARCHAR(32) DEFAULT 'podcast' NOT NULL"),
                    ("submission_deadline", "DATETIME"),
                    ("last_verified_at", "DATETIME"),
                ],
            )
            self._ensure_columns(
                session,
                "sources",
                [
                    ("color_space", "VARCHAR(64) DEFAULT '' NOT NULL"),
                    ("color_transfer", "VARCHAR(64) DEFAULT '' NOT NULL"),
                    ("color_primaries", "VARCHAR(64) DEFAULT '' NOT NULL"),
                    ("pix_fmt", "VARCHAR(64) DEFAULT '' NOT NULL"),
                    ("is_hdr", "BOOLEAN DEFAULT 0 NOT NULL"),
                    ("language_hint", "VARCHAR(32)"),
                    ("container_language_hint", "VARCHAR(32)"),
                    ("transcription_reliability", "VARCHAR(32) DEFAULT 'unknown' NOT NULL"),
                    ("transcription_diagnostics_json", "TEXT DEFAULT '{}' NOT NULL"),
                ],
            )
            self._ensure_columns(
                session,
                "moment_candidates",
                [
                    ("suggested_description", "TEXT DEFAULT '' NOT NULL"),
                ],
            )
            self._ensure_columns(
                session,
                "editing_templates",
                [
                    ("preset_category", "VARCHAR(32) DEFAULT 'podcast' NOT NULL"),
                    ("punch_in_zoom", "BOOLEAN DEFAULT 1 NOT NULL"),
                    ("split_screen_enabled", "BOOLEAN DEFAULT 1 NOT NULL"),
                    ("font_family", "VARCHAR(64) DEFAULT 'Inter' NOT NULL"),
                    ("secondary_font_family", "VARCHAR(64) DEFAULT 'Playfair Display' NOT NULL"),
                    ("font_weight", "INTEGER DEFAULT 600 NOT NULL"),
                    ("letter_spacing", "FLOAT DEFAULT 0.0 NOT NULL"),
                    ("line_spacing", "FLOAT DEFAULT 1.22 NOT NULL"),
                    ("subtitle_animation", "VARCHAR(32) DEFAULT 'fade_rise' NOT NULL"),
                    ("caption_auto_contrast", "BOOLEAN DEFAULT 1 NOT NULL"),
                    ("effects_json", "TEXT DEFAULT '{}' NOT NULL"),
                    ("hook_style_default", "VARCHAR(32) DEFAULT 'animated_headline' NOT NULL"),
                    ("hook_duration_default_sec", "FLOAT DEFAULT 2.6 NOT NULL"),
                ],
            )
            self._ensure_columns(
                session,
                "clips",
                [
                    ("platform_target", "VARCHAR(32) DEFAULT 'universal_vertical' NOT NULL"),
                    ("compliance_attestations_json", "TEXT DEFAULT '{}' NOT NULL"),
                    ("render_quality", "VARCHAR(16) DEFAULT 'final' NOT NULL"),
                    ("broll_path", "TEXT"),
                    ("broll_start_sec", "FLOAT"),
                    ("broll_end_sec", "FLOAT"),
                    ("hook_text", "TEXT"),
                    ("hook_style", "VARCHAR(32) DEFAULT 'animated_headline' NOT NULL"),
                    ("hook_duration_sec", "FLOAT DEFAULT 2.6 NOT NULL"),
                    ("style_overrides_json", "TEXT DEFAULT '{}' NOT NULL"),
                    ("processing_time_sec", "FLOAT DEFAULT 0.0 NOT NULL"),
                    ("social_account_label", "VARCHAR(128) DEFAULT 'primary_account' NOT NULL"),
                    ("rejection_reason", "TEXT"),
                ],
            )
            self._ensure_columns(
                session,
                "campaign_submissions",
                [("rejection_reason", "TEXT")],
            )
            self._ensure_columns(
                session,
                "performance_metrics",
                [
                    ("avg_watch_duration_sec", "FLOAT DEFAULT 0.0 NOT NULL"),
                    ("social_account_label", "VARCHAR(128) DEFAULT 'primary_account' NOT NULL"),
                ],
            )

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
