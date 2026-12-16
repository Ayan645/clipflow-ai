from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from clipflow.api.deps import get_ctx
from clipflow.api.schemas import RuntimeSettingsUpdateRequest, SecretSetRequest
from clipflow.container import AppContainer
from clipflow.core.browser_graphics import inspect_graphics_environment
from clipflow.core.hardware import detect_hardware
from clipflow.core.maintenance import cleanup_stale_staging_files, enforce_cache_quota
from clipflow.core.secrets import SUPPORTED_SECRET_KEYS

router = APIRouter(prefix="/api/system", tags=["system"])


def _dir_size_mb(path: Path) -> float:
    if not path.exists():
        return 0.0
    total = sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    return round(total / (1024 * 1024), 2)


@router.get("/health")
def health():
    return {"status": "ok", "service": "clipflow-ai"}


@router.get("/status")
def system_status(ctx: AppContainer = Depends(get_ctx)):
    caps = detect_hardware(ctx.settings.hardware_profile)
    jobs = ctx.queue.list_jobs(limit=200)
    queue_counts = {
        "queued": sum(1 for j in jobs if j.status == "queued"),
        "running": sum(1 for j in jobs if j.status == "running"),
        "completed": sum(1 for j in jobs if j.status == "completed"),
        "dead_letter": sum(1 for j in jobs if j.status == "dead_letter"),
    }
    disk_mb = {
        "sources_mb": _dir_size_mb(ctx.settings.sources_dir),
        "audio_cache_mb": _dir_size_mb(ctx.settings.audio_cache_dir),
        "transcript_cache_mb": _dir_size_mb(ctx.settings.transcript_cache_dir),
        "scene_cache_mb": _dir_size_mb(ctx.settings.scene_cache_dir),
        "models_cache_mb": _dir_size_mb(ctx.settings.models_dir),
        "renders_mb": _dir_size_mb(ctx.settings.renders_dir),
        "exports_mb": _dir_size_mb(ctx.settings.exports_dir),
    }
    return {
        "settings": {
            "creator_country": ctx.settings.effective_creator_country(),
            "audience_country": ctx.settings.audience_country,
            "user_country": ctx.settings.effective_creator_country(),
            "hardware_profile": ctx.settings.hardware_profile,
            "whisper_model": ctx.settings.whisper_model,
            "fallback_whisper_model": ctx.settings.fallback_whisper_model,
            "transcription_language": ctx.settings.transcription_language,
            "allow_paid_gemini": bool(ctx.settings.allow_paid_gemini),
            "gemini_model": ctx.settings.gemini_model,
            "daily_api_spend_limit_usd": ctx.settings.daily_api_spend_limit_usd,
            "max_gemini_calls_per_source": ctx.settings.max_gemini_calls_per_source,
            "today_api_spend_usd": round(ctx.moments.get_today_api_spend_usd(), 6),
            "max_concurrent_jobs": ctx.queue.max_workers,
            "cache_max_gb": ctx.settings.cache_max_gb,
        },
        "hardware": caps.to_dict(),
        "graphics": inspect_graphics_environment(),
        "queue": queue_counts,
        "disk_mb": disk_mb,
        "secrets": ctx.secrets.list_status(),
    }


@router.put("/settings")
def update_runtime_settings(req: RuntimeSettingsUpdateRequest, ctx: AppContainer = Depends(get_ctx)):
    if req.creator_country is not None:
        code = req.creator_country.upper().strip()
        ctx.settings.creator_country = code
        ctx.settings.user_country = code
    elif req.user_country is not None:
        code = req.user_country.upper().strip()
        ctx.settings.user_country = code
        ctx.settings.creator_country = code
    if req.audience_country is not None:
        ctx.settings.audience_country = req.audience_country.upper().strip()
    if req.hardware_profile is not None:
        ctx.settings.hardware_profile = req.hardware_profile
    if req.whisper_model is not None:
        ctx.settings.whisper_model = req.whisper_model.strip()
    if req.transcription_language is not None:
        ctx.settings.transcription_language = req.transcription_language.lower().strip()
    if req.allow_paid_gemini is not None:
        ctx.settings.allow_paid_gemini = bool(req.allow_paid_gemini)
    if req.gemini_model is not None:
        ctx.settings.gemini_model = req.gemini_model.strip()
    if req.daily_api_spend_limit_usd is not None:
        ctx.settings.daily_api_spend_limit_usd = float(req.daily_api_spend_limit_usd)
    if req.max_gemini_calls_per_source is not None:
        ctx.settings.max_gemini_calls_per_source = int(req.max_gemini_calls_per_source)
    if req.cache_max_gb is not None:
        ctx.settings.cache_max_gb = float(req.cache_max_gb)
    return {
        "creator_country": ctx.settings.effective_creator_country(),
        "audience_country": ctx.settings.audience_country,
        "user_country": ctx.settings.effective_creator_country(),
        "hardware_profile": ctx.settings.hardware_profile,
        "whisper_model": ctx.settings.whisper_model,
        "transcription_language": ctx.settings.transcription_language,
        "allow_paid_gemini": bool(ctx.settings.allow_paid_gemini),
        "gemini_model": ctx.settings.gemini_model,
        "daily_api_spend_limit_usd": ctx.settings.daily_api_spend_limit_usd,
        "max_gemini_calls_per_source": ctx.settings.max_gemini_calls_per_source,
        "cache_max_gb": ctx.settings.cache_max_gb,
    }


@router.put("/secrets/{key}")
def set_secret(key: str, req: SecretSetRequest, ctx: AppContainer = Depends(get_ctx)):
    if key not in SUPPORTED_SECRET_KEYS:
        raise HTTPException(status_code=400, detail=f"Unsupported secret key '{key}'.")
    try:
        ctx.secrets.set_secret(key, req.value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"key": key, "configured": True, "masked_preview": ctx.secrets.mask_secret(req.value)}


@router.delete("/secrets/{key}", status_code=204)
def delete_secret(key: str, ctx: AppContainer = Depends(get_ctx)):
    if key not in SUPPORTED_SECRET_KEYS:
        raise HTTPException(status_code=400, detail=f"Unsupported secret key '{key}'.")
    ctx.secrets.delete_secret(key)


@router.post("/cache/cleanup")
def cleanup_caches(
    clear_audio: bool = True,
    clear_scenes: bool = True,
    clear_exports: bool = False,
    ctx: AppContainer = Depends(get_ctx),
):
    freed_bytes = 0
    targets: list[Path] = []
    if clear_audio:
        targets.append(ctx.settings.audio_cache_dir)
    if clear_scenes:
        targets.append(ctx.settings.scene_cache_dir)
    if clear_exports:
        targets.append(ctx.settings.exports_dir)

    for folder in targets:
        if not folder.exists():
            continue
        for item in folder.rglob("*"):
            if item.is_file():
                freed_bytes += item.stat().st_size
                item.unlink(missing_ok=True)
    return {"freed_mb": round(freed_bytes / (1024 * 1024), 2)}


@router.post("/cache/enforce-quota")
def run_cache_quota_enforcement(ctx: AppContainer = Depends(get_ctx)):
    temp_res = cleanup_stale_staging_files(ctx.settings)
    quota_res = enforce_cache_quota(ctx.settings)
    return {"temp_cleanup": temp_res, "quota": quota_res}


@router.get("/logs")
def get_logs(limit: int = 120, level: str | None = None, ctx: AppContainer = Depends(get_ctx)) -> dict[str, Any]:
    entries = ctx.log_ring.tail(limit=limit, level=level) if ctx.log_ring else []
    return {"entries": entries}


@router.get("/fonts/{filename}")
def get_editorial_font(filename: str, ctx: AppContainer = Depends(get_ctx)):
    fonts_dir = (ctx.settings.base_dir / "assets" / "fonts").resolve()
    target = (fonts_dir / Path(filename).name).resolve()
    if fonts_dir not in target.parents or not target.exists() or target.suffix.lower() not in {".ttf", ".otf"}:
        raise HTTPException(status_code=404, detail="Font file not found")
    return FileResponse(path=str(target), media_type="font/ttf")


_SAMPLE_PREVIEW_FILES = {
    "before_legacy_karaoke": "before_legacy_karaoke.mp4",
    "before": "before_legacy_karaoke.mp4",
    "studio_podcast": "after_studio_podcast.mp4",
    "modern_podcast": "after_modern_podcast.mp4",
    "cinematic_editorial": "after_cinematic_editorial.mp4",
    "documentary": "after_documentary.mp4",
    "luxury_editorial": "after_luxury_editorial.mp4",
    "vintage_film": "after_vintage_film.mp4",
    "streamer_reaction": "after_streamer_reaction.mp4",
    "gaming": "after_gaming_facecam_split.mp4",
    "gaming_facecam_split": "after_gaming_facecam_split.mp4",
    "kinetic_typography": "after_kinetic_typography.mp4",
    "emotional_storytelling": "after_emotional_storytelling.mp4",
    "business_executive": "after_business_executive.mp4",
    "minimalist": "after_minimalist.mp4",
}


@router.get("/sample-preview/{preset_key}")
def get_sample_preview(preset_key: str, ctx: AppContainer = Depends(get_ctx)):
    clean_key = preset_key.lower().strip().replace(" ", "_").replace("-", "_")
    filename = _SAMPLE_PREVIEW_FILES.get(clean_key)
    if not filename:
        raise HTTPException(status_code=404, detail=f"Sample preview '{preset_key}' not found")
    for root in (ctx.settings.base_dir / "samples", Path(__file__).resolve().parents[3] / "samples"):
        samples_dir = root.resolve()
        candidate = (samples_dir / filename).resolve()
        if samples_dir in candidate.parents and candidate.exists():
            return FileResponse(path=str(candidate), media_type="video/mp4")
    if clean_key == "minimalist":
        for root in (ctx.settings.base_dir / "samples", Path(__file__).resolve().parents[3] / "samples"):
            fallback = (root / "after_documentary.mp4").resolve()
            if fallback.exists():
                return FileResponse(path=str(fallback), media_type="video/mp4")
    raise HTTPException(status_code=404, detail="Sample video file not found on disk")
