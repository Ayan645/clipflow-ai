from __future__ import annotations

from pathlib import Path
from typing import Literal
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_base_dir() -> Path:
    # clipflow-ai/backend/clipflow/config.py -> clipflow-ai/
    return Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Runtime settings for ClipFlow AI (never store secrets here)."""

    model_config = SettingsConfigDict(
        env_prefix="CLIPFLOW_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = "127.0.0.1"
    port: int = 8742
    base_dir: Path = Field(default_factory=_default_base_dir)
    data_dir: Path | None = None

    hardware_profile: Literal["auto", "apple_silicon", "nvidia", "cpu"] = "auto"

    # Creator domicile defaults to India ("IN"); audience geography is configured separately.
    creator_country: str = "IN"
    audience_country: str = "GLOBAL"
    # Optional backward-compatibility alias (CLIPFLOW_USER_COUNTRY or legacy tests)
    user_country: str | None = None

    # Multilingual Whisper defaults support Hindi, Hinglish, and English out of the box.
    whisper_model: str = "mlx-community/whisper-small-mlx"
    english_whisper_model: str = "mlx-community/whisper-small.en-mlx"
    fallback_whisper_model: str = "small"
    fallback_english_whisper_model: str = "small.en"
    transcription_language: str = "auto"

    authenticated_feed_url: str = ""
    local_sentence_model: str | None = None  # Optional local MiniLM directory, offline inference only
    allow_paid_gemini: bool = False
    gemini_model: str = "gemini-2.5-flash"
    daily_api_spend_limit_usd: float = 2.0
    max_gemini_calls_per_source: int = 8

    max_concurrent_jobs: int = 1
    cache_max_gb: float = 6.0
    log_level: str = "INFO"

    @model_validator(mode="after")
    def _sync_country_fields(self) -> "Settings":
        if self.user_country:
            self.creator_country = self.user_country.upper().strip()
        else:
            self.creator_country = (self.creator_country or "IN").upper().strip()
            self.user_country = self.creator_country
        self.audience_country = (self.audience_country or "GLOBAL").upper().strip()
        return self

    def effective_creator_country(self) -> str:
        if self.user_country and self.user_country.upper().strip() != self.creator_country:
            return self.user_country.upper().strip()
        return (self.creator_country or "IN").upper().strip()

    def resolved_data_dir(self) -> Path:
        root = self.data_dir if self.data_dir is not None else (self.base_dir / "data")
        return root.resolve()

    @property
    def db_path(self) -> Path:
        return self.resolved_data_dir() / "clipflow.db"

    @property
    def sources_dir(self) -> Path:
        return self.resolved_data_dir() / "sources"

    @property
    def cache_dir(self) -> Path:
        return self.resolved_data_dir() / "cache"

    @property
    def audio_cache_dir(self) -> Path:
        return self.cache_dir / "audio"

    @property
    def transcript_cache_dir(self) -> Path:
        return self.cache_dir / "transcripts"

    @property
    def scene_cache_dir(self) -> Path:
        return self.cache_dir / "scenes"

    @property
    def models_dir(self) -> Path:
        return self.cache_dir / "models"

    @property
    def renders_dir(self) -> Path:
        return self.resolved_data_dir() / "renders"

    @property
    def thumbnails_dir(self) -> Path:
        return self.resolved_data_dir() / "thumbnails"

    @property
    def exports_dir(self) -> Path:
        return self.resolved_data_dir() / "exports"

    @property
    def logs_dir(self) -> Path:
        return self.resolved_data_dir() / "logs"

    @property
    def vault_file(self) -> Path:
        return self.resolved_data_dir() / "vault.enc"

    @property
    def vault_key_file(self) -> Path:
        return self.resolved_data_dir() / ".vault.key"

    def ensure_directories(self) -> None:
        for d in (
            self.resolved_data_dir(),
            self.sources_dir,
            self.cache_dir,
            self.audio_cache_dir,
            self.transcript_cache_dir,
            self.scene_cache_dir,
            self.models_dir,
            self.renders_dir,
            self.thumbnails_dir,
            self.exports_dir,
            self.logs_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)


def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_directories()
    return settings
