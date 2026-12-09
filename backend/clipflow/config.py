from __future__ import annotations

from pathlib import Path
from typing import Literal
from pydantic import Field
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
    user_country: str = "US"

    whisper_model: str = "mlx-community/whisper-small.en-mlx"
    fallback_whisper_model: str = "small.en"
    authenticated_feed_url: str = ""
    gemini_model: str = "gemini-2.5-flash"

    max_concurrent_jobs: int = 1
    cache_max_gb: float = 6.0
    log_level: str = "INFO"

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
